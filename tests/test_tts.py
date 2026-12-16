"""py -3.13 -m tests.test_tts"""
import io
import wave

import tts

M_UK = {"gender": "male", "citizenship": "United Kingdom", "born": 1809, "died": 1882}
F_US = {"gender": "female", "citizenship": "United States", "born": 1926, "died": 1962}

# rules: gender x region, deterministic per pageid, unknown gender -> neutral
assert tts.voice_for(M_UK, 1).startswith("en_GB-")
assert tts.voice_for(F_US, 1).startswith("en_US-")
assert tts.voice_for(M_UK, 1) in tts.GROUPS[("male", "GB")]
assert tts.voice_for(F_US, 1) in tts.GROUPS[("female", "US")]
assert tts.voice_for({**M_UK, "citizenship": "Germany"}, 1) in tts.GROUPS[("male", "GB")]
assert tts.voice_for({**M_UK, "citizenship": "Kingdom of Prussia"}, 1) in tts.GROUPS[("male", "GB")]
assert tts.voice_for({**M_UK, "citizenship": "Indonesia"}, 1) in tts.GROUPS[("male", "US")]
assert tts.voice_for({**M_UK, "citizenship": None}, 1) in tts.GROUPS[("male", "US")]
assert tts.voice_for(M_UK, 1) == tts.voice_for(M_UK, 1)
assert tts.voice_for(M_UK, 1) != tts.voice_for(M_UK, 2)  # 2 voices in this group
assert tts.voice_for({"gender": None}, 7) == tts.OPERATOR_VOICE
assert tts.voice_for({}, 7) == tts.OPERATOR_VOICE
assert set(tts.VOICES) == {tts.OPERATOR_VOICE, *(v for g in tts.GROUPS.values() for v in g)}
assert tts.voice_label("en_GB-alan-medium") == "British male (alan)"
assert tts.voice_label("en_US-amy-medium") == "American female (amy)"

# splitting + cleaning
assert tts.sentences("I was born in 1809. I wrote *On the Origin of Species*! Why? 1859.") == [
    "I was born in 1809.", "I wrote On the Origin of Species!", "Why?", "1859."]
assert tts.sentences("See [my page](https://x.org) at https://y.org now.") == ["See my page at now."]
assert tts.sentences("pi is 3.14 exactly") == ["pi is 3.14 exactly"]
assert tts.sentences("  ** ") == []

# real synthesis (skips if voices are not downloaded)
if (tts.VOICE_DIR / f"{tts.OPERATOR_VOICE}.onnx").exists():
    wavs = list(tts.speak("Hello there. I am a test.", tts.OPERATOR_VOICE))
    assert len(wavs) == 2
    for b in wavs:
        assert b[:4] == b"RIFF" and b[8:12] == b"WAVE"
        with wave.open(io.BytesIO(b)) as w:
            assert w.getnchannels() == 1 and w.getsampwidth() == 2 and w.getnframes() > 1000
    print("ok (with synthesis)")
else:
    print("ok (synthesis skipped: run `python tts.py --download`)")
