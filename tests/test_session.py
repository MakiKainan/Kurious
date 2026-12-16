"""Session logic (push-to-talk, always-listening, modes, voice commands, pick -> bio -> Q&A -> speech)
with a scripted fake recognizer and fake people/llm/tts modules."""
import asyncio
import json
import sys
import time
import types as _types

CARDS = [{"pageid": i, "title": t, "description": "", "thumbnail": None, "url": "", "extract": t + " intro"}
         for i, t in enumerate(["Napoleon", "Josephine", "Wellington"], 1)]
calls = []
people = _types.SimpleNamespace(
    find_people=lambda words: CARDS, top_people=lambda words, cands, k=5: cands[:k],
    article_text=lambda pageid: "full article", facts=lambda pageid: {"gender": "male"},
    chunks=lambda q, text, k=4: ["passage about " + q], links=lambda pageid: {},
    related=lambda pageid, text: {"title": "Corsica", "description": "Island", "extract": "", "thumbnail": None, "url": "u"} if "Corsica" in text else None)
llm = _types.SimpleNamespace(
    bio=lambda person, intro: calls.append(("bio", person["title"], intro)) or "I am " + person["title"] + ".",
    answer=lambda person, ctx, hist, q: calls.append(("answer", ctx, list(hist), q)) or "In Corsica.")
tts = _types.SimpleNamespace(OPERATOR_VOICE="op", voice_for=lambda facts, pageid: "v%d" % pageid,
                             voice_label=lambda v: "label " + v,
                             speak=lambda text, voice: iter([b"WAV1", b"WAV2"]))
sys.modules.update(people=people, llm=llm, tts=tts)

import asr  # noqa: E402


class FakeRec:
    """Each AcceptWaveform pops one scripted step: ('p', partial text) or ('f', final segment text)."""
    script = []

    def __init__(self, *a):
        self.calls, self.cur, self.leftover = 0, None, ""

    def Reset(self):  # recognizers are pooled across sessions
        self.__init__()

    def AcceptWaveform(self, data):
        self.calls += 1
        self.cur = FakeRec.script.pop(0)
        return self.cur[0] == "f"

    def PartialResult(self):
        return json.dumps({"partial": self.cur[1]})

    def Result(self):
        return json.dumps({"text": self.cur[1]})

    def FinalResult(self):
        text, self.leftover = self.leftover, ""
        return json.dumps({"text": text})


asr.KaldiRecognizer = FakeRec
asr.log_csv = lambda *a: None
asr.LAST_WAV = "logs/test_last_utterance.wav"


def make():
    out = []

    async def send(m):
        out.append(m)

    return asr.Session(send, model=None), out


def types(out):
    return ["bytes" if isinstance(m, bytes) else m["type"] for m in out]


async def settle():
    for _ in range(20):
        await asyncio.sleep(0.01)


async def test_push_to_talk_keywords():
    s, out = make()
    await s.start()
    out.clear()
    FakeRec.script = [("p", "napoleon"), ("p", "napoleon war"), ("p", "napoleon war rus")]
    await s.command({"type": "ptt", "down": True})
    for _ in range(3):
        await s.audio(b"\0\0" * 1600)
    assert "people" not in types(out)  # no search until the trigger word
    s.rec.leftover = "napoleon war russia search"
    await s.command({"type": "ptt", "down": False})
    await settle()
    queries = [m["words"] for m in out if isinstance(m, dict) and m["type"] == "query"]
    assert queries == [["napoleon"], ["napoleon", "war"], ["napoleon", "war", "russia"]], queries
    assert s.query == ["napoleon", "war", "russia"] and types(out).count("people") == 1
    assert out[0] == {"type": "state", "value": "listening"} and "listening" not in types(out)  # nothing to clear yet
    assert [m["text"] for m in out if isinstance(m, dict) and m["type"] == "partial"] == ["napoleon", "napoleon war", "napoleon war rus"]
    t = types(out)
    assert {"type": "people", "items": CARDS} in out and s.people == CARDS
    assert t.index("stopped") > t.index("people")  # people for the final query, then reveal
    hint = [m for m in out if isinstance(m, dict) and m["type"] == "chat"][-1]
    assert hint["role"] == "operator" and "one to three" in hint["text"]  # operator says what to do next
    assert [x for x in t if x != "latency"][-4:] == ["audio_start", "bytes", "bytes", "audio_end"] and s.speaking, t
    assert s.audio_s == 0 and s.ended


async def test_pause_inside_hold_keeps_one_query():
    s, out = make()
    FakeRec.script = [("p", "volcano"), ("f", "volcano"), ("p", "iceland")]
    await s.command({"type": "ptt", "down": True})
    for _ in range(3):
        await s.audio(b"\0\0")
    assert not s.ended  # a Vosk segment end while holding does not end the utterance
    assert out[-1] == {"type": "partial", "text": "volcano iceland"}
    s.rec.leftover = "iceland"
    await s.command({"type": "ptt", "down": False})
    await settle()
    assert s.words == ["volcano", "iceland"]


async def test_ignored_when_not_listening_or_speaking():
    s, out = make()
    await s.audio(b"\0\0")  # ptt up, auto off
    s.auto, s.speaking = True, True  # TTS playing: mic muted (FR-5)
    await s.audio(b"\0\0")
    assert s.rec.calls == 0 and out == []
    await s.command({"type": "ptt", "down": True})  # barge-in
    assert s.listening and not s.speaking


async def test_always_listening_silence_ends_utterance():
    s, out = make()
    await s.command({"type": "auto_listen", "on": True})
    assert out[-1] == {"type": "paused", "paused": False}
    FakeRec.script = [("p", "shark"), ("f", "shark ocean search"), ("p", "film")]
    for _ in range(2):
        await s.audio(b"\0\0")
    await settle()
    assert "stopped" in types(out) and s.ended  # silence ended it; revealed once the search finished
    await s.command({"type": "playback_done"})  # operator hint played
    assert s.choosing and s.active_rec is s.cmd_rec  # five shown: commands only from now on
    await s.audio(b"\0\0")
    assert out[-1] == {"type": "partial", "text": "film"} and s.query == ["shark", "ocean"]  # not a new query
    assert "listening" not in types(out) and types(out).count("query") == 2, types(out)


async def test_always_listening_ends_4s_after_last_word():
    """Background noise: Vosk never hears silence, so the utterance ends END_AFTER_S after the last new word."""
    s, out = make()
    await s.command({"type": "auto_listen", "on": True})
    half = b"\0\0" * 8000  # 0.5 s of audio
    FakeRec.script = [("p", "albert"), ("p", "albert einstein")] + [("p", "albert einstein the")] * 7 + [("p", "albert einstein the")]
    for _ in range(9):  # last new word, then 3.5 s of noise: still listening
        await s.audio(half)
    assert not s.ended
    s.rec.leftover = "albert einstein the"
    await s.audio(half)  # 4.0 s
    await settle()
    assert s.ended and s.words == ["albert", "einstein"] and "stopped" in types(out), types(out)
    s2, _ = make()  # push-to-talk is never cut: it ends on release
    await s2.command({"type": "ptt", "down": True})
    FakeRec.script = [("p", "albert")] * 12
    for _ in range(12):
        await s2.audio(half)
    assert not s2.ended


async def test_noise_during_search_keeps_it():
    """Always Listen: a stray word heard while the search runs must not cancel it or clear the query."""
    real = people.find_people
    people.find_people = lambda words: time.sleep(0.2) or CARDS
    try:
        s, out = make()
        await s.command({"type": "auto_listen", "on": True})
        FakeRec.script = [("p", "napoleon"), ("f", "napoleon search"), ("p", "and")]
        await s.audio(b"\0\0")
        await s.audio(b"\0\0")  # "search": the search starts
        await asyncio.sleep(0.05)
        await s.audio(b"\0\0")  # noise "and" while it runs
        for _ in range(5):
            await settle()
        t = types(out)
        assert "people" in t and "listening" not in t, t
    finally:
        people.find_people = real


async def test_guardrail_while_choosing():
    """With the five shown, non-command speech never searches; only a command or "new search" acts."""
    s, out = make()
    s.people, s.choosing = CARDS, True
    FakeRec.script = [("p", "[unk]"), ("p", "[unk] napoleon")]  # what the command grammar returns for other speech
    await s.command({"type": "ptt", "down": True})
    for _ in range(2):
        await s.audio(b"\0\0")
    s.cmd_rec.leftover = "[unk]"
    await s.command({"type": "ptt", "down": False})
    await settle()
    t = types(out)
    assert "query" not in t and "listening" not in t and "people" not in t and s.people == CARDS
    assert {"type": "partial", "text": "napoleon"} in out  # [unk] is not shown
    hint = next(m for m in out if isinstance(m, dict) and m["type"] == "chat")
    assert hint == {"type": "chat", "role": "operator", "text": "Say a number from one to three, or say new search."}
    assert s.choosing and s.mode == "keyword" and s.rec.calls == 0  # the full recognizer never ran
    await s.command({"type": "playback_done"})
    out.clear()
    FakeRec.script = [("p", "new"), ("f", "new search")]
    await s.command({"type": "auto_listen", "on": True})
    for _ in range(2):
        await s.audio(b"\0\0")
    await settle()
    assert not s.choosing and s.people == [] and {"type": "listening"} in out
    out.clear()
    FakeRec.script = [("p", "volcano"), ("p", "volcano iceland"), ("f", "volcano iceland search")]
    for _ in range(3):
        await s.audio(b"\0\0")
    await settle()
    assert [m["words"] for m in out if isinstance(m, dict) and m["type"] == "query"] == [["volcano"], ["volcano", "iceland"]]
    assert s.query == ["volcano", "iceland"] and "people" in types(out) and s.choosing


async def test_stop_and_goodbye_commands():
    s, out = make()
    s.people, s.choosing, s.auto = CARDS, True, True
    FakeRec.script = [("p", "stop"), ("f", "stop listening")]
    for _ in range(2):
        await s.audio(b"\0\0")
    await settle()
    assert not s.auto and {"type": "paused", "paused": True} in out and s.choosing
    s.mode, s.choosing, s.person = "question", False, {"card": CARDS[0], "text": "", "voice": "v1"}
    await s.command({"type": "playback_done"})
    FakeRec.script = [("p", "goodbye")]
    await s.command({"type": "ptt", "down": True})
    await s.audio(b"\0\0")
    s.rec.leftover = "goodbye"
    await s.command({"type": "ptt", "down": False})
    await settle()
    assert s.mode == "keyword" and s.person is None and s.choosing  # back to the five


async def test_clear_and_forgotten_trigger():
    s, out = make()
    FakeRec.script = [("p", "napoleon war clear einstein")]
    await s.command({"type": "ptt", "down": True})
    await s.audio(b"\0\0")
    assert {"type": "partial", "text": "einstein"} in out and s.words == []  # heard before "clear" is gone; "einstein" not stable yet
    s.rec.leftover = "napoleon war clear einstein"
    await s.command({"type": "ptt", "down": False})
    await settle()
    assert s.words == ["einstein"] and s.query is None and "people" not in types(out)
    hint = [m for m in out if isinstance(m, dict) and m["type"] == "chat"][-1]
    assert hint["role"] == "operator" and "Say search" in hint["text"] and "audio_start" not in types(out)  # text only
    out.clear()
    FakeRec.script = [("p", "search")]  # the trigger alone, in the next utterance, runs the kept words
    await s.command({"type": "ptt", "down": True})
    await s.audio(b"\0\0")
    s.rec.leftover = "search"
    await s.command({"type": "ptt", "down": False})
    await settle()
    assert s.query == ["einstein"] and "people" in types(out) and "listening" not in types(out)


async def test_clear_in_dialogue():
    """Talk step: words before "clear" are dropped; "clear" as the last word wipes the screen and asks nothing."""
    s, out = make()
    s.mode, s.choosing, s.person = "question", False, {"card": CARDS[0], "text": "", "voice": "v1"}
    calls.clear()
    FakeRec.script = [("p", "where were you"), ("p", "where were you clear")]
    await s.command({"type": "ptt", "down": True})
    await s.audio(b"\0\0")
    await s.audio(b"\0\0")
    s.rec.leftover = "where were you clear"
    await s.command({"type": "ptt", "down": False})
    await settle()
    parts = [m["text"] for m in out if isinstance(m, dict) and m["type"] == "partial"]
    assert parts == ["where were you", ""], parts
    assert "chat" not in types(out) and not calls and out[-1] == {"type": "state", "value": "idle"}, out
    out.clear()
    FakeRec.script = [("p", "where were you clear when did you die")]
    await s.command({"type": "ptt", "down": True})
    await s.audio(b"\0\0")
    s.rec.leftover = "where were you clear when did you die"
    await s.command({"type": "ptt", "down": False})
    await settle()
    assert {"type": "chat", "role": "user", "text": "when did you die"} in out, out


async def test_voice_command_pick_bio_and_question():
    s, out = make()
    s.people, s.choosing = CARDS, True  # shown by an earlier search
    calls.clear()
    FakeRec.script = [("p", "number two"), ("f", "number two")]
    await s.command({"type": "auto_listen", "on": True})
    for _ in range(2):
        await s.audio(b"\0\0")
    await settle()
    assert s.mode == "question"
    assert {"type": "mode", "mode": "question", "command": "pick", "index": 1} in out
    assert "query" not in types(out) and "listening" not in types(out)  # the list stays, nothing searched
    person = next(m for m in out if isinstance(m, dict) and m["type"] == "person")
    assert person["person"]["title"] == "Josephine" and person["voice"] == "label v2"
    assert calls[0] == ("bio", "Josephine", "Josephine intro")
    assert {"type": "chat", "role": "person", "text": "I am Josephine."} in out
    assert types(out)[-3:] == ["bytes", "bytes", "audio_end"] and s.speaking  # mic muted until played
    await s.command({"type": "playback_done"})
    out.clear()
    FakeRec.script = [("p", "where was she"), ("f", "where was she born")]
    for _ in range(2):
        await s.audio(b"\0\0")
    await settle()
    assert out[0]["type"] == "state" and {"type": "chat", "role": "user", "text": "where was she born"} in out
    assert "query" not in types(out)  # questions are not searched word by word
    _, ctx, hist, q = calls[-1]
    assert ctx == ["passage about where was she born"] and hist == [{"role": "assistant", "content": "I am Josephine."}]
    assert {"type": "chat", "role": "person", "text": "In Corsica."} in out and len(s.history) == 3
    link = next(m for m in out if isinstance(m, dict) and m["type"] == "link")  # the card, tied to its answer
    assert link["text"] == "In Corsica." and link["link"]["title"] == "Corsica"
    await s.command({"type": "back"})
    assert s.mode == "keyword" and s.person is None and out[-2] == {"type": "people", "items": CARDS}
    assert s.choosing  # back to the five: still guarded


async def test_pick_out_of_range_and_rate_limit():
    s, out = make()
    s.people = CARDS[:1]
    await s.command({"type": "pick", "index": 3})
    await settle()
    assert s.mode == "keyword" and "no number four" in next(m["text"] for m in out if m["type"] == "chat")
    s.llm_calls.extend([time.monotonic()] * asr.LLM_PER_MINUTE)
    assert not s._llm_allowed()


async def test_bio_falls_back_to_intro():
    s, out = make()
    s.people = [dict(CARDS[0], extract="Napoleon was an emperor. He was born in Corsica. He died in 1821.")]

    def boom(person, intro):
        raise RuntimeError("quota")
    asr.llm.bio = boom
    try:
        await s.command({"type": "pick", "index": 0})
        await settle()
    finally:
        asr.llm.bio = llm.bio
    assert {"type": "chat", "role": "person", "text": "Napoleon was an emperor. He was born in Corsica."} in out


async def test_noise_the_is_ignored():
    s, out = make()
    s.mode, s.person = "question", {"card": CARDS[0], "text": "", "voice": "v1"}
    calls.clear()
    FakeRec.script = [("p", "the"), ("f", "the")]  # noise: nothing starts, nothing is asked
    await s.command({"type": "auto_listen", "on": True})
    for _ in range(2):
        await s.audio(b"\0\0")
    await settle()
    assert s.ended and calls == [] and "partial" not in types(out) and "chat" not in types(out)
    FakeRec.script = [("p", "the where"), ("f", "the where were you born")]
    for _ in range(2):
        await s.audio(b"\0\0")
    await settle()
    assert {"type": "partial", "text": "where"} in out
    assert {"type": "chat", "role": "user", "text": "where were you born"} in out and calls[-1][-1] == "where were you born"


async def test_barge_in_stops_speech():
    s, out = make()

    def slow(text, voice):
        for i in range(50):
            time.sleep(0.01)
            yield b"WAV"
    asr.tts.speak = slow
    try:
        s._spawn(s._say("long answer", "v1"))
        await asyncio.sleep(0.05)
        await s.command({"type": "ptt", "down": True})
        await settle()
    finally:
        asr.tts.speak = tts.speak
    assert 0 < types(out).count("bytes") < 50 and out[-1] == {"type": "audio_end"} and not s.speaking


async def test_search_button_and_search_error():
    s, out = make()
    FakeRec.script = [("p", "napoleon war")]
    await s.command({"type": "ptt", "down": True})
    await s.audio(b"\0\0")
    s.rec.leftover = "napoleon war"
    await s.command({"type": "stop"})  # the Stop & Search button: no spoken "search" needed
    await settle()
    assert s.query == ["napoleon", "war"] and "people" in types(out) and s.choosing
    st = [m for m in out if isinstance(m, dict) and m["type"] in ("state", "people")]
    assert st.index({"type": "state", "value": "searching"}) < [m["type"] for m in st].index("people")  # loading line first
    assert not any(m.get("type") == "chat" and "Say search" in m["text"] for m in out if isinstance(m, dict))
    s, out = make()
    real, people.find_people = people.find_people, lambda words: 1 / 0
    try:
        s.words = ["napoleon"]
        await s._launch()
        await settle()
    finally:
        people.find_people = real
    err = next(m for m in out if m["type"] == "error")
    assert "Search failed" in err["message"] and {"type": "state", "value": "idle"} in out


async def test_stop_reveals_even_when_idle():
    s, out = make()
    await s.command({"type": "stop"})
    s.close()
    assert make()[0].rec is s.rec and s.rec.calls == 0  # pooled recognizer reused, reset
    assert out == [{"type": "paused", "paused": True}, {"type": "stopped"}]


def test_after_reset():
    assert asr.after_reset("napoleon war clear einstein".split()) == ["einstein"]
    assert asr.drop_noise("the the einstein the".split()) == ["einstein", "the"] and asr.drop_noise(["the"]) == []
    assert asr.after_reset("a clear b clear".split()) == [] and asr.after_reset(["x"]) == ["x"]


def test_parse_command():
    assert asr.parse_command("number two") == ("pick", 1)
    assert asr.parse_command("the first one") == ("pick", 0)
    assert asr.parse_command("pick five") == ("pick", 4)
    assert asr.parse_command("go back") == ("back", None)
    assert asr.parse_command("new search") == ("new_search", None)
    assert asr.parse_command("number nine") is None
    assert asr.parse_command("two") == ("pick", 1)
    assert asr.parse_command("goodbye") == ("back", None) and asr.parse_command("restart") == ("new_search", None)
    assert asr.parse_command("stop listening") == ("stop", None)
    assert asr.parse_command("one [unk]") is None and asr.parse_command("[unk]") is None
    import json as _j
    for phrase in _j.loads(asr.COMMAND_GRAMMAR)[:-1]:  # every grammar phrase is a command
        assert asr.parse_command(phrase), phrase
    assert asr.parse_command("first world war") is None
    assert asr.parse_command("napoleon war russia") is None


if __name__ == "__main__":
    test_parse_command()
    test_after_reset()
    for t in (test_push_to_talk_keywords, test_pause_inside_hold_keeps_one_query,
              test_ignored_when_not_listening_or_speaking, test_always_listening_silence_ends_utterance, test_always_listening_ends_4s_after_last_word,
              test_noise_during_search_keeps_it,
              test_guardrail_while_choosing, test_stop_and_goodbye_commands,
              test_clear_and_forgotten_trigger, test_clear_in_dialogue, test_voice_command_pick_bio_and_question, test_pick_out_of_range_and_rate_limit,
              test_bio_falls_back_to_intro, test_noise_the_is_ignored, test_barge_in_stops_speech, test_stop_reveals_even_when_idle,
              test_search_button_and_search_error):
        asyncio.run(t())
        print("ok", t.__name__)
    print("All session tests passed.")
