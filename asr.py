"""Speech pipeline, one Session per browser connection:
browser mic PCM (16 kHz int16) -> Vosk -> word finalizer -> query -> Wikipedia -> reranker.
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
import urllib.parse
import wave
import webbrowser
from array import array

from vosk import KaldiRecognizer, Model, SetLogLevel

import rerank
import server

MODEL_PATH = "vosk-model-en-us-0.22-lgraph"
SAMPLE_RATE = 16000

STOPWORDS = {
    "a", "an", "the", "of", "in", "on", "at", "to", "for", "and", "or",
    "is", "are", "was", "were", "be", "been", "it", "this", "that",
    "um", "uh", "with", "as", "by", "from", "i", "you", "we", "so",
}

LATENCY_LOG = os.path.join("logs", "latency.csv")
LATENCY_HEADER = ["timestamp", "backend", "n_words", "query", "wait_ms", "search_ms", "rerank_ms", "total_ms",
                  "requests", "cached", "n_results", "n_filtered", "top_title", "superseded"]
ASR_LOG = os.path.join("logs", "asr.csv")
ASR_HEADER = ["timestamp", "session", "mode", "trigger", "n_words", "text", "audio_s", "decode_s", "rtf", "peak_dbfs"]
LAST_WAV = os.path.join("logs", "last_utterance.wav")  # what the server heard, for checking the mic

wiki = None        # set in main(): wiki (full) or wiki_lazy
BACKEND = "full"

_ORDINALS = {"one": 0, "two": 1, "three": 2, "four": 3, "five": 4,
             "first": 0, "second": 1, "third": 2, "fourth": 3, "fifth": 4}


def parse_command(text):
    """Whole-utterance voice commands (FR-6). Returns (name, index) or None."""
    t = " ".join(text.lower().split())
    m = re.fullmatch(r"(?:number|pick|choose) (\w+)|(?:the )?(first|second|third|fourth|fifth)(?: one)?", t)
    if m and (m.group(1) or m.group(2)) in _ORDINALS:
        return "pick", _ORDINALS[m.group(1) or m.group(2)]
    if t in ("back", "go back"):
        return "back", None
    if t in ("new search", "start over"):
        return "new_search", None
    return None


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


def wiki_url(title):
    return "https://en.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"))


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
        self.mode = "keyword"      # keyword | question
        self.ptt = False
        self.auto = False          # push-to-talk is the default (FR-4)
        self.speaking = False      # TTS playing; set by the TTS step, cleared by playback_done/barge-in
        self.ended = True          # no utterance in progress
        self.segments = []         # final Vosk segments of the current utterance
        self.last_text = ""        # last partial sent
        self.finalizer = WordFinalizer()
        self.words = []            # keyword query so far
        self.gen = 0               # bumps whenever older search results become stale
        self.pending = None
        self.searching = False
        self.audio_s = self.decode_s = 0.0
        self.pcm, self.peak = bytearray(), 0  # current utterance audio, for the level check

    @property
    def listening(self):
        return (self.ptt or self.auto) and not self.speaking

    async def start(self):
        print(f"[session {self.id}] connected")
        await self.send({"type": "listening"})
        await self.send({"type": "paused", "paused": not self.auto})

    def close(self):
        self.gen += 1
        give_back(self.rec)
        print(f"[session {self.id}] disconnected")

    # ── audio ────────────────────────────────────────────────
    async def audio(self, pcm):
        if not self.listening:
            return
        t = time.perf_counter()
        done = await asyncio.to_thread(self.rec.AcceptWaveform, pcm)
        self.decode_s += time.perf_counter() - t
        self.audio_s += len(pcm) / 2 / SAMPLE_RATE
        self.peak = max(self.peak, max(map(abs, array("h", pcm)), default=0))
        if len(self.pcm) < SAMPLE_RATE * 2 * 30:  # keep up to 30 s
            self.pcm += pcm
        if done:
            await self._segment(json.loads(self.rec.Result()).get("text", ""))
            if not self.ptt:  # always-listening: silence ends the utterance
                await self._end("silence")
            return
        partial = json.loads(self.rec.PartialResult()).get("partial", "")
        if not partial:
            return
        if self.ended:
            await self._begin()
        text = " ".join(self.segments + [partial])
        if text == self.last_text:  # Vosk repeats the same partial every chunk while the speaker pauses
            return
        self.last_text = text
        await self.send({"type": "partial", "text": text})
        if self.mode == "keyword":
            await self._emit(self.finalizer.partial(partial))

    async def _begin(self):
        self.ended = False
        self.segments = []
        self.last_text = ""
        self.finalizer = WordFinalizer()
        if self.mode == "keyword":
            self.words = []
            self.gen += 1
            await self.send({"type": "listening"})

    async def _segment(self, text):
        if not text:
            return
        if self.ended:
            await self._begin()
        self.segments.append(text)
        if self.mode == "keyword":
            await self._emit(self.finalizer.final(text))

    async def _end(self, trigger):
        text = " ".join(self.segments)
        audio_s, decode_s, pcm, peak = self.audio_s, self.decode_s, self.pcm, self.peak
        self.audio_s = self.decode_s = 0.0
        self.pcm, self.peak = bytearray(), 0
        if self.ended:
            return
        self.ended = True
        rtf = decode_s / audio_s if audio_s else 0.0
        dbfs = 20 * math.log10(peak / 32768) if peak else -99.0
        print(f"[session {self.id}] FINAL ({self.mode}): {text}   (audio {audio_s:.1f}s, RTF {rtf:.2f}, peak {dbfs:.0f} dBFS)")
        os.makedirs("logs", exist_ok=True)
        with wave.open(LAST_WAV, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(SAMPLE_RATE); w.writeframes(pcm)
        log_csv(ASR_LOG, ASR_HEADER, [time.strftime("%Y-%m-%d %H:%M:%S"), self.id, self.mode, trigger,
                                      len(text.split()), text, f"{audio_s:.2f}", f"{decode_s:.3f}", f"{rtf:.3f}", f"{dbfs:.1f}"])
        cmd = parse_command(text)
        if cmd:
            self.gen += 1  # the command words were searched live; drop those results
            await self.run_command(*cmd)
        elif self.mode == "question":
            await self.send({"type": "question", "text": text})  # answered by the LLM step (P4)
        else:
            await self.send({"type": "stopped"})

    async def _flush(self, trigger):
        text = json.loads(await asyncio.to_thread(self.rec.FinalResult)).get("text", "")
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
        elif kind == "pick":
            await self.run_command("pick", int(cmd.get("index", 0)))
        elif kind in ("back", "new_search"):
            await self.run_command(kind, None)

    async def run_command(self, name, index):
        """Mode switches only for now; the top-5 list (P3) and person/bio (P4) hook in here."""
        if name == "pick":
            self.mode = "question"
        else:
            self.mode = "keyword"
            if name == "new_search":
                self.words = []
                self.gen += 1
                await self.send({"type": "listening"})
        print(f"[session {self.id}] command: {name}{'' if index is None else f' {index + 1}'} -> {self.mode} mode")
        await self.send({"type": "mode", "mode": self.mode, "command": name, "index": index})

    # ── search ───────────────────────────────────────────────
    async def _emit(self, words):
        added = [w for w in words if w not in STOPWORDS]
        if not added:
            return
        self.words.extend(added)
        await self.send({"type": "query", "words": list(self.words), "new": added[-1]})
        self.gen += 1
        self.pending = (self.gen, list(self.words), time.perf_counter())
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
            results, stats = await asyncio.to_thread(wiki.candidates, words)
            t1 = time.perf_counter()
            ranked, dropped = await asyncio.to_thread(rerank.rerank, words, results)
        except Exception as e:
            print(f"[session {self.id}] search failed: {e}", file=sys.stderr)
            return
        t2 = time.perf_counter()
        wait_ms, search_ms = (t_start - t0) * 1000, (t1 - t_start) * 1000
        rerank_ms, total_ms = (t2 - t1) * 1000, (t2 - t0) * 1000
        superseded = gen != self.gen
        top = ranked[0]["title"] if ranked else ""
        log_csv(LATENCY_LOG, LATENCY_HEADER, [
            time.strftime("%Y-%m-%d %H:%M:%S"), BACKEND, len(words), " ".join(words),
            f"{wait_ms:.0f}", f"{search_ms:.0f}", f"{rerank_ms:.0f}", f"{total_ms:.0f}", stats["requests"],
            stats["cached"], len(results), dropped, top, superseded])
        if superseded:
            return
        if not ranked:
            print(f"[session {self.id}] article: (no results)")
            return
        c = ranked[0]
        p = c["parts"]
        print(f"[session {self.id}] article: {top}  {wiki_url(top)}  ({total_ms:.0f}ms, {dropped} noise dropped)")
        await self.send({
            "type": "article",
            "title": c["title"],
            "url": wiki_url(c["title"]),
            "description": c.get("description", ""),
            "extract": c.get("extract", ""),
            "thumbnail": c.get("thumbnail") or "",
            "parts": {k: round(float(p[k]), 2) for k in ("rel", "cov", "int")},
            "also": [x["title"] for x in ranked[1:3]],
        })
        if self.ended and self.mode == "keyword":
            await self.send({"type": "stopped"})


def main():
    global wiki, BACKEND
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", choices=["full", "lazy"], default="full")
    ap.add_argument("--host", default="localhost", help="0.0.0.0 to accept other machines (deployment)")
    ap.add_argument("--port", type=int, default=8000, help="one port for the web page and the WebSocket")
    ap.add_argument("--no-browser", action="store_true", help="Do not automatically launch the browser")
    args = ap.parse_args()
    BACKEND = args.backend
    if BACKEND == "lazy":
        import wiki_lazy as wiki
    else:
        import wiki
    sys.stdout.reconfigure(errors="replace")

    def load_reranker():
        rerank.load_model()
        print("[reranker ready]")

    threading.Thread(target=load_reranker, daemon=True).start()  # ~11s, overlaps the Vosk load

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
