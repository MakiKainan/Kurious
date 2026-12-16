"""Speech pipeline, one Session per browser connection:
browser mic PCM (16 kHz int16) -> Vosk -> word finalizer -> query -> Wikipedia people (top 5)
-> pick -> LLM first-person bio / answers -> Piper TTS -> WAV frames back to the browser.
"""
import argparse
import asyncio
import csv
import itertools
import json
import math
import os
import re
import sys
import threading
import time
import wave
import webbrowser
from array import array
from collections import deque

from vosk import KaldiRecognizer, Model, SetLogLevel

import llm
import people
import rerank
import server
import tts

MODEL_PATH = "vosk-model-en-us-0.22-lgraph"
SAMPLE_RATE = 16000

STOPWORDS = {
    "a", "an", "the", "of", "in", "on", "at", "to", "for", "and", "or",
    "is", "are", "was", "were", "be", "been", "it", "this", "that",
    "um", "uh", "with", "as", "by", "from", "i", "you", "we", "so",
}

LATENCY_LOG = os.path.join("logs", "latency.csv")
LATENCY_HEADER = ["timestamp", "stage", "query", "wait_ms", "ms", "total_ms", "n_results", "top", "superseded"]
ASR_LOG = os.path.join("logs", "asr.csv")
ASR_HEADER = ["timestamp", "session", "mode", "trigger", "n_words", "text", "audio_s", "decode_s", "rtf", "peak_dbfs"]
LAST_WAV = None  # --save-audio: logs/last_utterance.wav, what the server heard (off by default: NFR-7 privacy)

# Keywords are collected as they are heard; saying TRIGGER after them runs the search ("napoleon war
# russia search"), and RESET drops what was heard so far. So stray speech never starts a search.
TRIGGER, RESET = "search", "clear"
_END = ("goodbye", "end conversation")                  # leave the person, back to the five
_RESTART = ("new search", "start over", "restart")      # clear everything, back to the globe
_STOP = ("stop", "stop listening")                      # turn always-listening off
LLM_PER_MINUTE = 10   # per session (NFR-6)
# Always-listening: end the utterance this many seconds after the last new word. Real silence still ends it
# sooner (Vosk endpoint, 0.5-2 s); this catches background noise, which Vosk never hears as silence (up to 20 s).
END_AFTER_S = 4.0

_NUMBER_WORDS = ["zero", "one", "two", "three", "four", "five"]

_ORDINALS = {"one": 0, "two": 1, "three": 2, "four": 3, "five": 4,
             "first": 0, "second": 1, "third": 2, "fourth": 3, "fifth": 4}


_NUMBERS, _ORDS = _NUMBER_WORDS[1:], ["first", "second", "third", "fourth", "fifth"]
# While the five people are shown, Vosk decodes with only these phrases (a grammar); anything
# else comes out as [unk], so a misheard "number two" can't turn into a search for someone new.
COMMAND_GRAMMAR = json.dumps(
    [f"{w} {n}" for w in ("number", "pick", "choose") for n in _NUMBERS] + _NUMBERS + _ORDS
    + [f"the {o}" for o in _ORDS] + [f"the {o} one" for o in _ORDS]
    + ["back", "go back", *_END, *_RESTART, *_STOP, "[unk]"])


def command_recognizer(model):
    return KaldiRecognizer(model, SAMPLE_RATE, COMMAND_GRAMMAR)


def parse_command(text):
    """Whole-utterance voice commands (FR-6). Returns (name, index) or None."""
    t = " ".join(text.lower().split())
    m = re.fullmatch(r"(?:(?:number|pick|choose) )?(\w+)|(?:the )?(first|second|third|fourth|fifth)(?: one)?", t)
    if m and (m.group(1) or m.group(2)) in _ORDINALS:
        return "pick", _ORDINALS[m.group(1) or m.group(2)]
    if t in ("back", "go back") or t in _END:
        return "back", None
    if t in _RESTART:
        return "new_search", None
    if t in _STOP:
        return "stop", None
    return None


def drop_noise(words):
    """Vosk turns background noise into "the"; drop it at the start of an utterance ("the the einstein" -> ["einstein"])."""
    i = 0
    while i < len(words) and words[i] == "the":
        i += 1
    return words[i:]


def after_reset(words):
    """The words after the last RESET ("napoleon war clear einstein" -> ["einstein"])."""
    return words[len(words) - words[::-1].index(RESET):] if RESET in words else words


def log_csv(path, header, row):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            old_header = f.readline().strip()
        if old_header != ",".join(header):  # older format: set it aside, don't mix rows
            base, ext = os.path.splitext(path)
            os.replace(path, f"{base}_{time.strftime('%Y%m%d_%H%M%S')}{ext}")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    new = not os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(header)
        w.writerow(row)


class WordFinalizer:
    """Vosk partials only grow/append in lgraph mode, so every word but the
    last one in a partial is stable. ponytail: doesn't handle Vosk revising
    an already-emitted word (rare) — add re-diffing if that shows up."""

    def __init__(self):
        self.emitted = []

    def partial(self, text):
        words = text.split()
        stable_count = max(0, len(words) - 1)
        new = []
        while len(self.emitted) < stable_count:
            self.emitted.append(words[len(self.emitted)])
            new.append(self.emitted[-1])
        return new

    def final(self, text):
        words = text.split()
        new = []
        while len(self.emitted) < len(words):
            self.emitted.append(words[len(self.emitted)])
            new.append(self.emitted[-1])
        self.emitted = []
        return new


_ids = itertools.count(1)

# A fresh KaldiRecognizer decodes its first utterance at RTF ~1.1 (falls behind real time), then
# ~0.1 once warm (measured on vosk-model-en-us-0.22-lgraph). So recognizers are pre-warmed with
# noise at startup (first utterance RTF ~0.6) and reused across connections.
# ponytail: noise warm-up only halves the cost; warm with a bundled speech clip if the first query lags.
_pool, _pool_lock = [], threading.Lock()


def take_recognizer(model):
    with _pool_lock:
        if _pool:
            return _pool.pop()
    return KaldiRecognizer(model, SAMPLE_RATE)


def give_back(rec):
    rec.Reset()
    with _pool_lock:
        _pool.append(rec)


def warm_pool(model, n=2, seconds=5):
    import numpy as np
    noise = (np.random.default_rng(0).standard_normal(SAMPLE_RATE * seconds) * 3000).astype(np.int16).tobytes()
    for _ in range(n):
        rec = KaldiRecognizer(model, SAMPLE_RATE)
        for i in range(0, len(noise), 3200):
            rec.AcceptWaveform(noise[i:i + 3200])
        rec.FinalResult()
        give_back(rec)
    print(f"[vosk warm: {n} recognizers]")


class Session:
    """One browser connection. Audio is decoded only while listening: push-to-talk
    held, or always-listening on, and not while TTS plays (FR-4, FR-5).

    An utterance is one push-to-talk hold, or (always-listening) one Vosk segment
    ended by silence. In keyword mode each utterance is a new query whose words
    are searched live as they finalize; in question mode the whole utterance is
    sent as one question."""

    def __init__(self, send, model):
        self.id = next(_ids)
        self.send = send
        self.rec = take_recognizer(model)
        self.cmd_rec = command_recognizer(model)  # commands only, used while choosing
        self.choosing = False      # five people shown: only commands are accepted, nothing is searched
        self.mode = "keyword"      # keyword | question
        self.ptt = False
        self.auto = False          # push-to-talk is the default (FR-4)
        self.speaking = False      # TTS playing; set by the TTS step, cleared by playback_done/barge-in
        self.ended = True          # no utterance in progress
        self.segments = []         # final Vosk segments of the current utterance
        self.last_text = self.shown = ""  # last partial text, and what the page shows
        self.finalizer = WordFinalizer()
        self.words = []            # keywords heard so far, waiting for TRIGGER
        self.query = None          # keywords of the last search run
        self.gen = 0               # bumps whenever older search results become stale
        self.pending = None
        self.searching = False
        self.audio_s = self.decode_s = 0.0
        self.pcm, self.peak = bytearray(), 0  # current utterance audio, for the level check
        self.since_new = 0.0       # seconds of audio since the heard words last changed
        self.heard = ()
        self.people = []           # top 5 shown for the current query
        self.person = None         # picked person: card dict + article text + voice
        self.history = []          # chat turns with the picked person, for the LLM
        self.task = None           # running pick/answer (LLM + TTS), cancelled by a newer one
        self.link_task = None      # Wikipedia card for the last answer, fetched while it is spoken
        self.llm_calls = deque()

    @property
    def listening(self):
        return (self.ptt or self.auto) and not self.speaking

    async def start(self):
        print(f"[session {self.id}] connected")
        await self.send({"type": "listening"})
        await self.send({"type": "paused", "paused": not self.auto})

    def close(self):
        self.gen += 1
        if self.task:
            self.task.cancel()
        give_back(self.rec)
        print(f"[session {self.id}] disconnected")

    @property
    def active_rec(self):
        return self.cmd_rec if self.choosing else self.rec

    # ── audio ────────────────────────────────────────────────
    async def audio(self, pcm):
        if not self.listening:
            return
        rec = self.active_rec
        t = time.perf_counter()
        done = await asyncio.to_thread(rec.AcceptWaveform, pcm)
        self.decode_s += time.perf_counter() - t
        self.audio_s += len(pcm) / 2 / SAMPLE_RATE
        self.since_new += len(pcm) / 2 / SAMPLE_RATE
        self.peak = max(self.peak, max(map(abs, array("h", pcm)), default=0))
        if len(self.pcm) < SAMPLE_RATE * 2 * 30:  # keep up to 30 s
            self.pcm += pcm
        if done:
            await self._segment(json.loads(rec.Result()).get("text", ""))
            if not self.ptt:  # always-listening: silence ends the utterance
                await self._end("silence")
            return
        partial = json.loads(rec.PartialResult()).get("partial", "")
        if not drop_noise(" ".join(self.segments + [partial]).split()):
            return  # nothing, or only noise "the"
        if self.ended:
            await self._begin()
        text = " ".join(drop_noise(" ".join(self.segments + [partial]).split()))
        heard = tuple(w for w in text.split() if w not in ("the", "[unk]"))  # noise words don't count as new
        if heard != self.heard:
            self.heard, self.since_new = heard, 0.0
        elif not self.ptt and self.since_new >= END_AFTER_S:
            return await self._flush("pause")
        if text == self.last_text:  # Vosk repeats the same partial every chunk while the speaker pauses
            return
        self.last_text = text
        shown = " ".join(after_reset([w for w in text.split() if w != "[unk]"]))
        if shown != self.shown:  # also "" once RESET wipes what was on screen
            self.shown = shown
            await self.send({"type": "partial", "text": shown})
        if self.mode == "keyword" and not self.choosing:
            await self._emit(self.finalizer.partial(partial))

    async def _begin(self):
        self.ended = False
        self.segments = []
        self.last_text = self.shown = ""
        self.since_new, self.heard = 0.0, ()
        self.finalizer = WordFinalizer()
        await self.send({"type": "state", "value": "listening"})
        if self.mode == "keyword" and not self.choosing and self.query is not None \
                and not (self.searching or self.pending):
            # the last search found nobody: start a fresh query (otherwise words carry over until TRIGGER).
            # A search still running is left alone: noise right after "search" must not cancel it.
            self.words, self.query = [], None
            self.gen += 1
            await self.send({"type": "listening"})

    async def _segment(self, text):
        if not text or self.ended and not drop_noise(text.split()):
            return  # a segment of only noise "the" doesn't start an utterance
        if self.ended:
            await self._begin()
        self.segments.append(text)
        if self.mode == "keyword" and not self.choosing:
            await self._emit(self.finalizer.final(text))

    async def _end(self, trigger):
        text = " ".join(after_reset(drop_noise(" ".join(self.segments).split())))
        audio_s, decode_s, pcm, peak = self.audio_s, self.decode_s, self.pcm, self.peak
        self.audio_s = self.decode_s = 0.0
        self.pcm, self.peak = bytearray(), 0
        if self.ended:
            return
        self.ended = True
        rtf = decode_s / audio_s if audio_s else 0.0
        dbfs = 20 * math.log10(peak / 32768) if peak else -99.0
        print(f"[session {self.id}] FINAL ({self.mode}): {text}   (audio {audio_s:.1f}s, RTF {rtf:.2f}, peak {dbfs:.0f} dBFS)")
        if LAST_WAV:
            os.makedirs(os.path.dirname(LAST_WAV), exist_ok=True)
            with wave.open(LAST_WAV, "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(SAMPLE_RATE); w.writeframes(pcm)
        log_csv(ASR_LOG, ASR_HEADER, [time.strftime("%Y-%m-%d %H:%M:%S"), self.id, self.mode, trigger,
                                      len(text.split()), text, f"{audio_s:.2f}", f"{decode_s:.3f}", f"{rtf:.3f}", f"{dbfs:.1f}"])
        cmd = parse_command(text)
        if self.choosing:  # guardrail: only a command can act on the five; nothing is searched
            if cmd:
                await self.run_command(*cmd)
            else:
                await self.send({"type": "stopped"})
                await self.send({"type": "state", "value": "idle"})
                n = _NUMBER_WORDS[len(self.people)]
                self._spawn(self._operator(f"Say a number from one to {n}, or say new search."))
        elif cmd:
            self.words = []
            await self.run_command(*cmd)
        elif self.mode == "question":
            if text:
                await self.send({"type": "chat", "role": "user", "text": text})
                self._spawn(self._answer(text))
            else:  # nothing left to ask (e.g. ended on RESET): stop showing "listening"
                await self.send({"type": "state", "value": "idle"})
        elif self.query is None and trigger == "stop" and self.words:  # the Search button = saying TRIGGER
            await self._launch()
        elif self.query is None:  # no TRIGGER yet: keep the words, remind how to run the search
            await self.send({"type": "stopped"})
            await self.send({"type": "state", "value": "idle"})
            if self.words:
                await self._operator(f"Say {TRIGGER} (or press Stop & Search) to look up: {' '.join(self.words)}. Or say {RESET}.", speak=False)
        elif not (self.searching or self.pending):  # otherwise _search announces when it finishes
            await self._results_ready()

    async def _flush(self, trigger):
        text = json.loads(await asyncio.to_thread(self.active_rec.FinalResult)).get("text", "")
        await self._segment(text)
        await self._end(trigger)

    # ── commands from the browser ────────────────────────────
    async def command(self, cmd):
        kind = cmd.get("type")
        if kind == "ptt":
            down = bool(cmd.get("down"))
            if down and not self.ptt:
                self.ptt, self.speaking = True, False  # pressing talk interrupts TTS (barge-in)
            elif not down and self.ptt:
                self.ptt = False
                if not self.auto:
                    await self._flush("release")
        elif kind == "auto_listen":
            self.auto = bool(cmd.get("on"))
            if not self.auto and not self.ptt:
                await self._flush("auto off")
            await self.send({"type": "paused", "paused": not self.auto})
        elif kind == "stop":  # "Stop & Reveal": end listening and show the article now
            self.auto = self.ptt = False
            await self._flush("stop")
            await self.send({"type": "paused", "paused": True})
            if self.mode == "keyword":
                await self.send({"type": "stopped"})
        elif kind == "playback_done":
            self.speaking = False
            await self.send({"type": "state", "value": "idle"})
        elif kind == "pick":
            await self.run_command("pick", int(cmd.get("index", 0)))
        elif kind in ("back", "new_search"):
            await self.run_command(kind, None)

    async def run_command(self, name, index):
        if name == "stop":
            self.auto = False
            await self.send({"type": "paused", "paused": True})
            print(f"[session {self.id}] command: stop -> always-listening off")
            return self._spawn(self._operator("Okay, I stopped listening. Hold space to talk again."))
        if name == "pick":
            if not 0 <= index < len(self.people):
                return self._spawn(self._operator(f"There is no number {_NUMBER_WORDS[index + 1]}. "
                                                  f"Say a number from one to {_NUMBER_WORDS[len(self.people)]}."
                                     if self.people else "Search for someone first: say a few keywords or a name."))
            self.mode, self.choosing = "question", False
            self._spawn(self._pick(self.people[index]))
        else:
            self.mode = "keyword"
            self.choosing = bool(self.people) and name == "back"
            self.person, self.history = None, []
            if self.task:
                self.task.cancel()
            if name == "new_search":
                self.words, self.people, self.query = [], [], None
                self.gen += 1
                await self.send({"type": "listening"})
            else:  # back: show the same five again
                await self.send({"type": "people", "items": self.people})
        print(f"[session {self.id}] command: {name}{'' if index is None else f' {index + 1}'} -> {self.mode} mode")
        await self.send({"type": "mode", "mode": self.mode, "command": name, "index": index})

    # ── person: bio, answers, speech ─────────────────────────
    def _spawn(self, coro):
        """LLM + TTS take seconds; run them beside the receive loop so audio and barge-in keep flowing."""
        if self.task:
            self.task.cancel()
        self.task = asyncio.create_task(self._guard(coro))

    async def _guard(self, coro):
        try:
            await coro
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print(f"[session {self.id}] error: {e!r}", file=sys.stderr)
            await self.send({"type": "error", "message": str(e) or type(e).__name__})
            await self.send({"type": "state", "value": "idle"})

    def _llm_allowed(self):
        now = time.monotonic()
        while self.llm_calls and now - self.llm_calls[0] > 60:
            self.llm_calls.popleft()
        if len(self.llm_calls) >= LLM_PER_MINUTE:
            return False
        self.llm_calls.append(now)
        return True

    async def _timed(self, stage, fn, *args):
        t = time.perf_counter()
        out = await asyncio.to_thread(fn, *args)
        ms = (time.perf_counter() - t) * 1000
        await self.send({"type": "latency", "stage": stage, "ms": round(ms)})
        return out

    async def _pick(self, card):
        await self.send({"type": "state", "value": "thinking"})
        text, facts = await asyncio.gather(asyncio.to_thread(people.article_text, card["pageid"]),
                                           asyncio.to_thread(people.facts, card["pageid"]))
        voice = tts.voice_for(facts, card["pageid"])
        person = {**card, "facts": facts}
        self.person, self.history = {"card": person, "text": text, "voice": voice}, []
        print(f"[session {self.id}] picked: {card['title']}  voice {voice}")
        await self.send({"type": "person", "person": person, "voice": tts.voice_label(voice)})
        # embed the article's passages now (~2 s once per article), not on the first question (NFR-3)
        asyncio.get_running_loop().run_in_executor(None, people.chunks, "", text)
        asyncio.get_running_loop().run_in_executor(None, people.links, card["pageid"])  # for the answer cards
        if not self._llm_allowed():
            return await self._operator("Too many requests; wait a moment and try again.")
        intro = card.get("extract") or text[:1500]
        try:
            bio = await self._timed("llm", llm.bio, person, intro)
        except Exception as e:  # FR-17 fallback: read the intro instead of failing (e.g. free-tier quota)
            print(f"[session {self.id}] bio fallback: {e!r}", file=sys.stderr)
            bio = " ".join(re.split(r"(?<=[.!?])\s+", intro.strip())[:2])
        self.history = [{"role": "assistant", "content": bio}]
        await self.send({"type": "chat", "role": "person", "text": bio})
        await self._say(bio, voice)

    async def _answer(self, question):
        if not self.person:
            return
        if not self._llm_allowed():
            return await self._operator("Too many questions at once; wait a moment and ask again.")
        await self.send({"type": "state", "value": "thinking"})
        p = self.person
        context = await asyncio.to_thread(people.chunks, question, p["text"])
        reply = await self._timed("llm", llm.answer, p["card"], context, self.history, question)
        self.history += [{"role": "user", "content": question}, {"role": "assistant", "content": reply}]
        await self.send({"type": "chat", "role": "person", "text": reply})
        self.link_task = asyncio.create_task(self._link(p, reply))  # beside the speech, so it never delays it
        await self._say(reply, p["voice"])

    async def _link(self, p, reply):
        """Card for the Wikipedia article the answer mentions (people.related). Optional: a failure only logs."""
        try:
            link = await asyncio.to_thread(people.related, p["card"]["pageid"], reply)
        except Exception as e:
            print(f"[session {self.id}] no link card: {e!r}", file=sys.stderr)
            return
        if link and self.person is p:  # still talking to the same person
            await self.send({"type": "link", "text": reply, "link": link})

    async def _operator(self, text, speak=True):
        await self.send({"type": "chat", "role": "operator", "text": text})
        if speak:
            await self._say(text, tts.OPERATOR_VOICE)

    async def _say(self, text, voice):
        """Mutes the mic (FR-5) and streams one WAV per sentence; the browser answers playback_done.
        Pressing push-to-talk clears self.speaking, which stops the stream (barge-in)."""
        self.speaking = True
        await self.send({"type": "state", "value": "speaking"})
        await self.send({"type": "audio_start", "voice": tts.voice_label(voice)})
        it, t, first = tts.speak(text, voice), time.perf_counter(), True
        try:
            while self.speaking:
                wav = await asyncio.to_thread(next, it, None)
                if wav is None or not self.speaking:
                    break
                if first:
                    first = False
                    await self.send({"type": "latency", "stage": "tts", "ms": round((time.perf_counter() - t) * 1000)})
                await self.send(wav)
        finally:
            await self.send({"type": "audio_end"})

    async def _results_ready(self):
        """Keyword utterance over and its search done: reveal, and the operator says what to do next."""
        await self.send({"type": "stopped"})
        await self.send({"type": "state", "value": "idle"})
        if not self.query:
            return
        n = len(self.people)
        self.choosing = n > 0
        self._spawn(self._operator(
            f"I found {_NUMBER_WORDS[n]} {'person' if n == 1 else 'people'}. "
            f"Say a number from one to {_NUMBER_WORDS[n]}, or say new search."
            if n else "I couldn't find a person for that. Try other words, or say a name."))

    # ── search ───────────────────────────────────────────────
    async def _emit(self, words):
        """Stable words in order: collect keywords; RESET drops them; TRIGGER runs the search."""
        for w in words:
            if w == RESET:
                self.words = []
                self.gen += 1
                await self.send({"type": "listening"})
            elif w == TRIGGER:
                if self.words:
                    await self._launch()
            elif w not in STOPWORDS:
                self.words.append(w)
                await self.send({"type": "query", "words": list(self.words), "new": w})

    async def _launch(self):
        self.query, self.words = list(self.words), []
        print(f"[session {self.id}] search: {' '.join(self.query)}")
        self.gen += 1
        self.pending = (self.gen, self.query, time.perf_counter())
        await self.send({"type": "state", "value": "searching"})  # the page shows a loading line until people arrive
        if not self.searching:
            self.searching = True
            asyncio.create_task(self._search_loop())

    async def _search_loop(self):
        try:
            while self.pending:  # only the newest query waiting is searched
                gen, words, t0 = self.pending
                self.pending = None
                await self._search(gen, words, t0)
        finally:
            self.searching = False

    async def _search(self, gen, words, t0):
        t_start = time.perf_counter()  # t0 = word finalized; the gap is time queued behind older work
        try:
            cands = await asyncio.to_thread(people.find_people, words)
            top = await asyncio.to_thread(people.top_people, words, cands, 5)
        except Exception as e:
            print(f"[session {self.id}] search failed: {e!r}", file=sys.stderr)
            if gen == self.gen:  # tell the user instead of failing silently
                await self.send({"type": "error", "message": f"Search failed: {e!r}"[:200]})
                await self.send({"type": "state", "value": "idle"})
            return
        t2 = time.perf_counter()
        superseded = gen != self.gen
        log_csv(LATENCY_LOG, LATENCY_HEADER, [
            time.strftime("%Y-%m-%d %H:%M:%S"), "search", " ".join(words), f"{(t_start - t0) * 1000:.0f}",
            f"{(t2 - t_start) * 1000:.0f}", f"{(t2 - t0) * 1000:.0f}", len(top), top[0]["title"] if top else "",
            superseded])
        if superseded or self.mode != "keyword":
            return
        self.people = top
        print(f"[session {self.id}] people: {[p['title'] for p in top]}  ({(t2 - t0) * 1000:.0f}ms)")
        await self.send({"type": "latency", "stage": "search", "ms": round((t2 - t_start) * 1000)})
        await self.send({"type": "people", "items": top})
        if self.ended:
            await self._results_ready()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="localhost", help="0.0.0.0 to accept other machines (deployment)")
    ap.add_argument("--port", type=int, default=8000, help="one port for the web page and the WebSocket")
    ap.add_argument("--no-browser", action="store_true", help="Do not automatically launch the browser")
    ap.add_argument("--save-audio", action="store_true", help="keep the last utterance in logs/ to check the mic")
    args = ap.parse_args()
    if args.save_audio:
        global LAST_WAV
        LAST_WAV = os.path.join("logs", "last_utterance.wav")
    sys.stdout.reconfigure(errors="replace")

    def warm_up():
        """Load the reranker, then do one search and load every voice, so the first user doesn't pay
        for cold HTTP connections and voice loading (first search was 5 s cold, ~1.5 s warm)."""
        rerank.load_model()
        print("[reranker ready]")
        try:
            people.top_people(["albert", "einstein"], people.find_people(["albert", "einstein"]))
            print("[search warm]")
        except Exception as e:
            print(f"[search warm-up failed: {e!r}]", file=sys.stderr)
        for v in tts.VOICES:
            list(tts.speak("Hello.", v))
        print(f"[voices ready: {len(tts.VOICES)}]")

    threading.Thread(target=warm_up, daemon=True).start()  # ~11s, overlaps the Vosk load

    SetLogLevel(-1)
    model = Model(MODEL_PATH)
    print("[vosk ready]")
    threading.Thread(target=warm_pool, args=(model,), daemon=True).start()

    def ready(url):
        if not args.no_browser:
            webbrowser.open(url)

    asyncio.run(server.serve_forever(lambda send: Session(send, model), args.host, args.port, ready=ready))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
