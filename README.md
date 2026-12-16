# Kurious
Speech recognition project that queries 3-6 words from user then gets calculated to output wikipedia articles based on the words inputted. 

## Setup
1. Download the Vosk model: https://alphacephei.com/vosk/models → `vosk-model-en-us-0.22-lgraph`
2. Extract it into the repo root so you have `vosk-model-en-us-0.22-lgraph/` next to `asr.py` (it's gitignored — too large for GitHub).
3. `pip install -r requirements.txt` (includes torch, a large download).
4. Run `run_asr.bat` (or `python asr.py`). It serves the page and the WebSocket on one port and opens http://localhost:8000.
   - **Hold Space** to talk (push-to-talk). **Always Listen** keeps the mic open; a pause in speech ends the query. Allow microphone access when the browser asks.
   - Options: `--port 8000`, `--host 0.0.0.0` (other machines / deployment), `--no-browser`, `--backend lazy` (slow baseline Wikipedia client).
   - The first run downloads the ~90MB MiniLM reranker model from Hugging Face (needs internet once; no login needed).
   - The reranker takes ~10–20s to load at startup; `[reranker ready]` is printed when done. The first search waits for it.
5. Tests: `python test_session.py`, `python test_server.py`, `python test_finalizer.py`, `python test_wiki.py`, `python test_rerank.py` (add `--net` to hit Wikipedia and load the real model).

Requirements and team split live in `docs/`. Search latency goes to `logs/latency.csv`, per-utterance ASR timing (audio length, decode time, RTF, peak level) to `logs/asr.csv`; the last utterance as heard by the server is saved to `logs/last_utterance.wav`.
