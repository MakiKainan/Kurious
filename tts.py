"""TTS (P5): Piper voices, character-voice rules (FR-13..FR-16).

    py -3.13 tts.py --download    # fetch the voices into piper-voices/
"""
import io
import json
import os
import re
import sys
import threading
import urllib.request
import wave
from pathlib import Path
from typing import Iterator

VOICE_DIR = Path(__file__).parent / "piper-voices"
HF = "https://huggingface.co/rhasspy/piper-voices/resolve/main"

OPERATOR_VOICE = "en_US-lessac-medium"  # FR-13 names lessac-high; medium is ~50 MB smaller and still clear

# Character-voice rule table (FR-14), estimated fit, never imitation:
#   gender  | citizenship                        | voices (pick = pageid % len)
#   male    | UK/Ireland, Commonwealth, Europe   | en_GB-alan, en_GB-northern_english_male
#   male    | anything else / unknown            | en_US-ryan, en_US-joe
#   female  | UK/Ireland, Commonwealth, Europe   | en_GB-cori
#   female  | anything else / unknown            | en_US-amy, en_US-kristin
#   unknown | any                                | OPERATOR_VOICE (en_US-lessac, neutral)
# Canada counts as US-accented on purpose. All voices are medium quality.
GROUPS = {
    ("male", "GB"): ["en_GB-alan-medium", "en_GB-northern_english_male-medium"],
    ("male", "US"): ["en_US-ryan-medium", "en_US-joe-medium"],
    ("female", "GB"): ["en_GB-cori-medium"],
    ("female", "US"): ["en_US-amy-medium", "en_US-kristin-medium"],
}
VOICES = [OPERATOR_VOICE] + [v for g in GROUPS.values() for v in g]

# ponytail: substring match on the Wikidata country label, covers modern + common historical names
# ("Kingdom of Prussia", "Russian Empire"); add entries when a misfit shows up in testing.
GB_ORIGINS = (
    "united kingdom", "britain", "british", "england", "scotland", "wales", "ireland",
    "australia", "new zealand", "india", "pakistan", "bangladesh", "sri lanka", "south africa",
    "nigeria", "kenya", "ghana", "uganda", "zimbabwe", "jamaica", "singapore", "malaysia",
    "german", "prussia", "bavaria", "france", "french", "ital", "spain", "portugal", "netherlands",
    "dutch", "belgium", "luxembourg", "switzerland", "austria", "hungary", "czech", "slovak",
    "poland", "polish", "sweden", "norway", "denmark", "finland", "iceland", "greece", "russia",
    "soviet", "ukraine", "belarus", "lithuania", "latvia", "estonia", "romania", "bulgaria",
    "serbia", "croatia", "slovenia", "bosnia", "yugoslavia", "albania", "malta", "cyprus",
)


def voice_for(facts: dict, pageid: int) -> str:
    gender = (facts.get("gender") or "").lower()
    if gender not in ("male", "female"):
        return OPERATOR_VOICE
    country = (facts.get("citizenship") or "").lower()
    region = "GB" if any(o in country for o in GB_ORIGINS) else "US"
    group = GROUPS[(gender, region)]
    return group[pageid % len(group)]


def voice_label(voice: str) -> str:
    if voice == OPERATOR_VOICE:
        return "Neutral narrator (lessac)"
    for (gender, region), group in GROUPS.items():
        if voice in group:
            return f"{'British' if region == 'GB' else 'American'} {gender} ({voice.split('-')[1]})"
    return voice


def download_voices() -> None:
    VOICE_DIR.mkdir(exist_ok=True)
    for v in VOICES:
        lang, name, quality = v.split("-")
        for ext in (".onnx", ".onnx.json"):
            dest = VOICE_DIR / (v + ext)
            if dest.exists():
                continue
            url = f"{HF}/{lang.split('_')[0]}/{lang}/{name}/{quality}/{v}{ext}"
            print("downloading", url, flush=True)
            tmp = dest.with_suffix(dest.suffix + ".part")
            urllib.request.urlretrieve(url, tmp)
            tmp.replace(dest)  # rename only when complete, so a cut download is retried


def clean(text: str) -> str:
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)  # markdown link -> its text
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[*_#`~|<>\[\]{}\\^]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def sentences(text: str) -> list[str]:
    # ponytail: splits after . ! ? before a capital/digit/quote; "Dr. Who" splits in two, which just
    # adds a pause. Use an abbreviation list if it sounds wrong.
    return [s for s in re.split(r"(?<=[.!?])\s+(?=[\"'A-Z0-9])", clean(text)) if s]


THREADS = int(os.environ.get("TTS_THREADS", "2"))  # keep <= the CPUs the container gets
_voices: dict = {}
_lock = threading.Lock()


def _load(voice: str):
    with _lock:  # one load per voice; onnxruntime sessions are safe to run from several threads
        if voice not in _voices:
            import onnxruntime
            from piper_tts import PiperConfig, PiperVoice
            path = VOICE_DIR / f"{voice}.onnx"
            if not path.exists():
                raise FileNotFoundError(f"{path} missing: run `python tts.py --download`")
            # PiperVoice.load() lets onnxruntime start one thread per *host* core. In a 2-vCPU container
            # that oversubscribes and was 10-100x slower in tests, so cap threads (knob: TTS_THREADS).
            opts = onnxruntime.SessionOptions()
            opts.intra_op_num_threads = THREADS
            opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
            _voices[voice] = PiperVoice(
                config=PiperConfig.from_dict(json.loads(Path(f"{path}.json").read_text("utf-8"))),
                session=onnxruntime.InferenceSession(str(path), opts, providers=["CPUExecutionProvider"]),
            )
        return _voices[voice]


def speak(text: str, voice: str) -> Iterator[bytes]:
    """Yield one complete WAV file (16-bit mono) per sentence (FR-16)."""
    pv = _load(voice)
    for s in sentences(text):
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(pv.config.sample_rate)
            for chunk in pv.synthesize(s):
                w.writeframes(chunk.audio_int16_bytes)
        yield buf.getvalue()


if __name__ == "__main__":
    if "--download" in sys.argv:
        download_voices()
    else:
        print(__doc__)
