"""Session logic (push-to-talk, always-listening, modes, voice commands) with a scripted fake recognizer."""
import asyncio
import json

import asr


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


class FakeWiki:
    @staticmethod
    def candidates(words):
        return [{"title": "Napoleon", "pageid": 1}], {"requests": 0, "cached": 1}


def fake_rerank(words, results):
    return [dict(results[0], parts={"rel": 0.5, "cov": 1.0, "int": 0.8})], 0


asr.KaldiRecognizer = FakeRec
asr.wiki = FakeWiki
asr.rerank.rerank = fake_rerank
asr.log_csv = lambda *a: None


def make():
    out = []

    async def send(m):
        out.append(m)

    return asr.Session(send, model=None), out


def types(out):
    return [m["type"] for m in out]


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
    s.rec.leftover = "napoleon war russia"
    await s.command({"type": "ptt", "down": False})
    await settle()
    queries = [m["words"] for m in out if m["type"] == "query"]
    assert queries == [["napoleon"], ["napoleon", "war"], ["napoleon", "war", "russia"]], queries
    assert out[0]["type"] == "listening"  # new utterance = new query
    assert [m["text"] for m in out if m["type"] == "partial"] == ["napoleon", "napoleon war", "napoleon war rus"]
    assert "stopped" in types(out) and "article" in types(out)
    assert out[-1]["type"] == "stopped"  # article for the final query, then reveal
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
    assert types(out).count("listening") == 1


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
    FakeRec.script = [("p", "shark"), ("f", "shark ocean"), ("p", "film")]
    for _ in range(3):
        await s.audio(b"\0\0")
    await settle()
    assert s.words == [] and out[-1] == {"type": "partial", "text": "film"}  # next utterance = fresh query
    assert types(out).count("listening") == 2
    assert "stopped" in types(out)


async def test_voice_command_and_question_mode():
    s, out = make()
    FakeRec.script = [("p", "number"), ("f", "number two")]
    await s.command({"type": "auto_listen", "on": True})
    for _ in range(2):
        await s.audio(b"\0\0")
    await settle()
    assert s.mode == "question"
    assert {"type": "mode", "mode": "question", "command": "pick", "index": 1} in out
    assert "article" not in types(out)  # search for the word "number" was dropped
    out.clear()
    FakeRec.script = [("p", "where was he"), ("f", "where was he born")]
    for _ in range(2):
        await s.audio(b"\0\0")
    assert out[-1] == {"type": "question", "text": "where was he born"}
    assert "query" not in types(out)  # questions are not searched word by word
    await s.command({"type": "back"})
    assert s.mode == "keyword"


async def test_stop_reveals_even_when_idle():
    s, out = make()
    await s.command({"type": "stop"})
    s.close()
    assert make()[0].rec is s.rec and s.rec.calls == 0  # pooled recognizer reused, reset
    assert out == [{"type": "paused", "paused": True}, {"type": "stopped"}]


def test_parse_command():
    assert asr.parse_command("number two") == ("pick", 1)
    assert asr.parse_command("the first one") == ("pick", 0)
    assert asr.parse_command("pick five") == ("pick", 4)
    assert asr.parse_command("go back") == ("back", None)
    assert asr.parse_command("new search") == ("new_search", None)
    assert asr.parse_command("number nine") is None
    assert asr.parse_command("first world war") is None
    assert asr.parse_command("napoleon war russia") is None


if __name__ == "__main__":
    test_parse_command()
    for t in (test_push_to_talk_keywords, test_pause_inside_hold_keeps_one_query,
              test_ignored_when_not_listening_or_speaking, test_always_listening_silence_ends_utterance,
              test_voice_command_and_question_mode, test_stop_reveals_even_when_idle):
        asyncio.run(t())
        print("ok", t.__name__)
    print("All session tests passed.")
