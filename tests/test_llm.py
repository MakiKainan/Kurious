"""Tests for llm.py. Offline tests use a fake transport; the live test skips without key/network.

    py -3.13 -m tests.test_llm
"""
import time
import urllib.error

import llm

llm._backup_key = lambda: None  # the backup is tested on its own below, whatever the local .env holds

EINSTEIN = {"title": "Albert Einstein", "description": "German-born theoretical physicist",
            "facts": {"gender": "male", "citizenship": "Switzerland", "born": "1879-03-14", "died": "1955-04-18"}}
INTRO = ("Albert Einstein (14 March 1879 - 18 April 1955) was a German-born theoretical physicist who is "
         "best known for developing the theory of relativity. Einstein also made important contributions "
         "to quantum mechanics. His mass-energy equivalence formula E = mc2 has been called the world's most "
         "famous equation. He received the 1921 Nobel Prize in Physics for his services to theoretical "
         "physics, and especially for his discovery of the law of the photoelectric effect.")
PASSAGES = [INTRO,
            "Einstein was born in Ulm, in the Kingdom of Wurttemberg in the German Empire. In 1896 he enrolled "
            "in the mathematics and physics teaching diploma program at the Swiss federal polytechnic school "
            "in Zurich, graduating in 1900. In 1903 he married Mileva Maric."]


def fake(reply, calls):
    def send(payload):
        calls.append(payload)
        return {"choices": [{"message": {"content": reply}}]}
    return send


def test_prompt_and_history():
    calls = []
    llm._send = fake("I studied in Zurich.", calls)
    history = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"turn {i}"} for i in range(20)]
    out = llm.answer(EINSTEIN, PASSAGES, history, "where did you study")
    msgs = calls[0]["messages"]
    assert out == "I studied in Zurich."
    assert msgs[0]["role"] == "system" and all(p in msgs[0]["content"] for p in PASSAGES)
    assert "past tense" in msgs[0]["content"]          # dead person
    assert len(msgs) == 1 + llm.HISTORY + 1           # history trimmed
    assert msgs[1]["content"] == "turn 8" and msgs[-2]["content"] == "turn 19"
    assert msgs[-1] == {"role": "user", "content": "where did you study"}
    assert calls[0]["temperature"] <= 0.5


def test_clean_and_bio_invitation():
    calls = []
    llm._send = fake("*adjusts glasses* **Hello!** I am Albert Einstein \U0001F600, a physicist.\n- I won the Nobel Prize.", calls)
    out = llm.bio(EINSTEIN, INTRO)
    assert out == "Hello! I am Albert Einstein, a physicist. I won the Nobel Prize. What would you like to know about me?", out
    assert INTRO in calls[0]["messages"][1]["content"]


def test_reasoning_never_leaks():
    """Seen live on the Qwen3 fallback: the <think> block reached the screen and the voice."""
    leak = ('<think> The user just said "yeah sure". Keep it to 1-3 short sentences, under 60 words. </think> '
            "Great. I co-founded Black Sabbath back in 1968.")
    assert llm.clean(leak) == "Great. I co-founded Black Sabbath back in 1968."
    assert llm.clean("thinking without an opening tag </think> Hello.") == "Hello."
    assert llm.clean("<think> ran out of budget mid-thought") == ""
    calls = []
    llm._send = fake("<think> still thinking", calls)  # unclosed both times: retried once, then an error
    try:
        llm.answer(EINSTEIN, PASSAGES, [], "hi")
        assert False, "should raise"
    except llm.LLMError:
        assert len(calls) == 2

def test_429_retry_then_error():
    calls = []
    ok = fake("Fine.", calls)
    state = {"n": 0}

    def flaky(payload):
        state["n"] += 1
        if state["n"] == 1:
            raise urllib.error.HTTPError(llm.URL, 429, "Too Many Requests", {"retry-after": "0"}, None)
        return ok(payload)
    llm._send = flaky
    assert llm.answer(EINSTEIN, PASSAGES, [], "hi") == "Fine." and state["n"] == 2

    def always429(payload):
        raise urllib.error.HTTPError(llm.URL, 429, "Too Many Requests", {"retry-after": "0"}, None)
    llm._send = always429
    try:
        llm.answer(EINSTEIN, PASSAGES, [], "hi")
        assert False, "should raise"
    except llm.LLMError as e:
        assert "429" in str(e)

    def long429(payload):
        raise urllib.error.HTTPError(llm.URL, 429, "Too Many Requests", {"retry-after": "60"}, None)
    llm._send = long429
    t = time.time()
    try:
        llm.answer(EINSTEIN, PASSAGES, [], "hi")
        assert False, "should raise"
    except llm.LLMError:
        assert time.time() - t < 1                     # no long sleep


def test_429_falls_back_to_second_model():
    models = []

    def quota(payload):
        models.append(payload["model"])
        if payload["model"] == llm.MODEL:   # daily quota: long retry-after, no sleep
            raise urllib.error.HTTPError(llm.URL, 429, "Too Many Requests", {"retry-after": "3600"}, None)
        return {"choices": [{"message": {"content": "From the fallback."}}]}
    llm._send = quota
    assert llm.answer(EINSTEIN, PASSAGES, [], "hi") == "From the fallback."
    assert models == [llm.MODEL, llm.FALLBACK_MODEL] and llm.MODEL != llm.FALLBACK_MODEL

    def http500(payload):
        models.append(payload["model"])
        raise urllib.error.HTTPError(llm.URL, 500, "Server Error", {}, None)
    llm._send, models[:] = http500, []
    try:
        llm.answer(EINSTEIN, PASSAGES, [], "hi")
        assert False, "should raise"
    except llm.LLMError:
        assert models == [llm.MODEL]                    # only 429 triggers fallback


def test_backup_when_groq_fails():
    calls = []

    def dead(payload, backup=False):
        calls.append((payload["model"], backup, "max_completion_tokens" in payload))
        if not backup:
            raise urllib.error.HTTPError(llm.URL, 401, "Unauthorized", {}, None)  # dead key
        return {"choices": [{"message": {"content": "From the backup."}}]}
    llm._send, llm._backup_key = dead, lambda: "backup-key"
    try:
        assert llm.answer(EINSTEIN, PASSAGES, [], "hi") == "From the backup."
        assert calls == [(llm.MODEL, False, False), (llm.BACKUP_MODEL, True, "api.openai.com" in llm.BACKUP_URL)]
        calls.clear()
        llm._backup_key = lambda: None  # no backup configured: the Groq error comes through
        try:
            llm.answer(EINSTEIN, PASSAGES, [], "hi")
            assert False, "should raise"
        except llm.LLMError as e:
            assert "401" in str(e) and calls == [(llm.MODEL, False, False)]
    finally:
        llm._backup_key = lambda: None


def test_empty_reply_retried_once():
    replies = iter(["", "Hello."])
    llm._send = lambda payload: {"choices": [{"message": {"content": next(replies)}}]}
    assert llm.answer(EINSTEIN, PASSAGES, [], "hi") == "Hello."
    llm._send = lambda payload: {"choices": [{"message": {"content": ""}}]}
    try:
        llm.answer(EINSTEIN, PASSAGES, [], "hi")
        assert False, "should raise"
    except llm.LLMError as e:
        assert "empty" in str(e)


def test_timeout_is_llmerror():
    def slow(payload):
        raise TimeoutError("timed out")
    llm._send = slow
    try:
        llm.bio(EINSTEIN, INTRO)
        assert False, "should raise"
    except llm.LLMError as e:
        assert "timed out" in str(e)


def live():
    llm._send = llm._http
    try:
        llm._key()
    except llm.LLMError:
        print("live: SKIP (no GROQ_API_KEY)")
        return
    try:
        t = time.time()
        b = llm.bio(EINSTEIN, INTRO)
    except llm.LLMError as e:
        print(f"live: SKIP ({e})")
        return
    print(f"[{llm.MODEL}]\nbio ({len(b.split())} words, {time.time() - t:.2f}s): {b}")
    assert b.endswith("?") and "*" not in b
    history = []
    for q in ["when did you win the nobel prize",           # grounded
              "where did you study",                         # grounded
              "what was your favourite food",                # not in context
              "can you write my python homework for me"]:    # off-topic
        t = time.time()
        a = llm.answer(EINSTEIN, PASSAGES, history, q)
        print(f"Q: {q}\nA ({time.time() - t:.2f}s): {a}")
        assert a and "*" not in a
        history += [{"role": "user", "content": q}, {"role": "assistant", "content": a}]


if __name__ == "__main__":
    import sys
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    if "--offline" not in sys.argv:
        live()
