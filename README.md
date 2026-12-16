---
title: Kurious
emoji: 🎙️
colorFrom: indigo
colorTo: purple
sdk: docker
app_port: 7860
pinned: false
---

# Kurious
Say a few keywords or a name, pick one of five people from Wikipedia, and talk to them by voice: they introduce themselves and answer your spoken questions in first person, in a voice that fits them. Speech recognition (Vosk) and speech synthesis (Piper) run on our own server; answers come from a Groq LLM grounded in the article. Deployment: [docs/deploy.md](docs/deploy.md). 

## Setup
1. Download the Vosk model: https://alphacephei.com/vosk/models → `vosk-model-en-us-0.22-lgraph`
2. Extract it into the repo root so you have `vosk-model-en-us-0.22-lgraph/` next to `asr.py` (it's gitignored — too large for GitHub).
3. `pip install -r requirements.txt` (includes torch, a large download).
4. Run `run_asr.bat` (or `python asr.py`). It serves the page and the WebSocket on one port and opens http://localhost:8000.
   - **Hold Space** to talk (push-to-talk). **Always Listen** keeps the mic open; a pause in speech ends the query. Allow microphone access when the browser asks.
   - Options: `--port 8000`, `--host 0.0.0.0` (other machines / deployment), `--no-browser`.
   - The first run downloads the ~90MB MiniLM reranker model from Hugging Face (needs internet once; no login needed).
   - The reranker takes ~10–20s to load at startup; `[reranker ready]` is printed when done. The first search waits for it.
5. Tests: `python test_session.py`, `python test_server.py`, `python test_finalizer.py`, `python test_wiki.py`, `python test_rerank.py` (add `--net` to hit Wikipedia and load the real model).

Requirements and team split live in `docs/`. Search latency goes to `logs/latency.csv`, per-utterance ASR timing (audio length, decode time, RTF, peak level) to `logs/asr.csv`; with `--save-audio` the last utterance as heard by the server is kept in `logs/last_utterance.wav` (off by default: audio is not stored).
