"""P4 — LLM client: first-person bio and grounded Q&A via Groq (OpenAI-compatible).

bio(person, intro) -> str
answer(person, context, history, question) -> str
Both raise LLMError on any failure (no key, timeout, HTTP error, rate limit).
"""
import json
import os
import re
import time
import urllib.error
import urllib.request

URL = os.environ.get("GROQ_URL", "https://api.groq.com/openai/v1/chat/completions")
MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")
FALLBACK_MODEL = os.environ.get("GROQ_FALLBACK_MODEL", "qwen/qwen3.8-27b")  # own quota on Groq; "" disables
TIMEOUT = 15          # seconds per request
HISTORY = 12          # messages kept = last 6 Q&A turns (FR-20)
MAX_RETRY_WAIT = 10   # seconds; a longer retry-after on 429 fails immediately


class LLMError(Exception):
    pass


class RateLimited(LLMError):
    pass


def _key():
    key = os.environ.get("GROQ_API_KEY")
    if key:
        return key
    env = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if os.path.exists(env):
        for line in open(env, encoding="utf-8"):
            name, _, value = line.strip().partition("=")
            if name.strip() == "GROQ_API_KEY" and value.strip():
                return value.strip().strip("'\"")
    raise LLMError("GROQ_API_KEY is not set")


def _http(payload):
    req = urllib.request.Request(URL, data=json.dumps(payload).encode(), headers={
        "Authorization": "Bearer " + _key(),
        "Content-Type": "application/json",
        "User-Agent": "Kurious/1.0 (university project)",  # Groq's edge rejects Python's default UA
    })
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return json.load(r)


_send = _http  # tests swap this for a fake transport


def _extra(model):
    # Reasoning models: keep thinking short and out of the reply, or latency explodes.
    if "gpt-oss" in model:
        return {"reasoning_effort": "low", "include_reasoning": False}
    if "qwen3" in model:
        return {"reasoning_effort": "none"}
    return {}


def _chat(messages, max_tokens):
    """MODEL first; if it stays rate limited (429, incl. daily quota) try FALLBACK_MODEL once."""
    try:
        return _call(MODEL, messages, max_tokens)
    except RateLimited:
        if not FALLBACK_MODEL or FALLBACK_MODEL == MODEL:
            raise
        return _call(FALLBACK_MODEL, messages, max_tokens)


def _call(model, messages, max_tokens):
    payload = {"model": model, "messages": messages, "temperature": 0.3,
               "max_tokens": max_tokens, **_extra(model)}
    for attempt in (0, 1):
        try:
            data = _send(payload)
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt == 0:
                try:
                    wait = float(e.headers.get("retry-after") or 1)
                except ValueError:
                    wait = 1
                if wait <= MAX_RETRY_WAIT:
                    time.sleep(wait)
                    continue
                raise RateLimited(f"rate limited, retry in {wait:.0f}s") from e
            if e.code == 429:
                raise RateLimited("LLM HTTP 429 (rate limited)") from e
            raise LLMError(f"LLM HTTP {e.code}") from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise LLMError(f"LLM unreachable or timed out: {e}") from e
        try:
            text = clean(data["choices"][0]["message"]["content"] or "")
        except (KeyError, IndexError, TypeError) as e:
            raise LLMError("unexpected LLM response") from e
        if text:
            return text
        # ~1 in 8 gpt-oss calls spends the whole budget reasoning and returns "": retry once
    raise LLMError("empty LLM response")


_EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿️‍]")


def clean(text):
    """Plain spoken text for TTS: no markdown, emojis or *stage directions*."""
    text = text.replace("**", "").replace("__", "")
    text = re.sub(r"\*[^*\n]{1,60}\*", "", text)      # *smiles*
    text = re.sub(r"^\s*(#+|[-*•]|\d+\.)\s+", "", text, flags=re.M)  # headings, list markers
    text = re.sub(r"[*`#_]", "", text)
    text = _EMOJI.sub("", text)
    text = text.translate({0x2010: "-", 0x2011: "-", 0x2019: "'", 0x00A0: " ", 0x202F: " "})  # gpt-oss likes these
    return re.sub(r"\s+([,.!?;:])", r"\1", re.sub(r"\s+", " ", text)).strip()


def _persona(person):
    facts = person.get("facts") or {}
    who = person["title"] + (f", {person['description']}" if person.get("description") else "")
    life = []
    if facts.get("born"):
        life.append(f"You were born {facts['born']}.")
    if facts.get("died"):
        life.append(f"You died {facts['died']}, so speak about your life in the past tense "
                    "(\"I was born...\", \"I worked...\").")
    return (f"You are {who}. You speak as yourself, in the first person, to a curious visitor "
            "in a spoken voice conversation. " + " ".join(life))


_STYLE = ("Plain spoken text only: no markdown, lists, emojis, asterisks or stage directions. "
          "Write symbols and formulas as spoken words (\"E equals m c squared\"). "
          "Never say you are an AI or a language model.")


def bio(person, intro):
    """First-person self-introduction, ~30-50 words (10-20 s of speech), ending with an invitation."""
    system = (_persona(person) + "\n"
              "Introduce yourself, starting with your name, in 2-3 sentences, 30 to 45 words in total: who you are, your era, "
              "and what you are best known for. Use only facts from the introduction text given. "
              "End with a short question inviting the listener to ask about your life. " + _STYLE)
    text = _chat([{"role": "system", "content": system},
                  {"role": "user", "content": "Introduction text from your Wikipedia article:\n" + intro}],
                 max_tokens=800)
    if not text.endswith("?"):
        text += " What would you like to know about me?"
    return text


def answer(person, context, history, question):
    """Short first-person answer grounded only in the given article passages."""
    passages = "\n\n".join(f"[{i}] {p}" for i, p in enumerate(context, 1)) or "(no passages)"
    system = (_persona(person) + "\n"
              "Rules:\n"
              "- Answer ONLY with facts found in the ARTICLE PASSAGES below. Never add names, dates, "
              "numbers or events that are not in them.\n"
              "- If the passages do not contain the answer, say so in character (for example that "
              "your article does not cover it) and offer something related you can talk about. Do not guess.\n"
              "- If the question is off-topic, inappropriate or unsafe (not about your life, work or era), "
              "decline briefly and politely in character and steer back to your life.\n"
              "- The question comes from speech recognition and may contain misheard words or names. "
              "Interpret it charitably as the closest sensible question about you.\n"
              "- Reply in 1 to 3 short spoken sentences, at most 60 words. " + _STYLE + "\n\n"
              "ARTICLE PASSAGES:\n" + passages)
    msgs = [{"role": "system", "content": system}]
    msgs += [{"role": m["role"], "content": m["content"]} for m in history[-HISTORY:]
             if m.get("role") in ("user", "assistant")]
    msgs.append({"role": "user", "content": question})
    return _chat(msgs, max_tokens=800)
