# What Each File Does

## The app
| File | What it does |
|---|---|
| `asr.py` | The app. One session per browser tab: receives the mic audio, runs Vosk (push-to-talk or always-listening), collects keywords until "search", handles voice commands (number one…five, goodbye, new search, stop, clear), and drives the flow: people → bio → questions, with speech out. Also the entry point (`python asr.py`). |
| `server.py` | Serves the page and the WebSocket (`/ws`) on one port. |
| `people.py` | Finds people on Wikipedia for the keywords, ranks the top 5, reads an article and its Wikidata facts (gender, citizenship, birth, death), and picks the article passages for a question. |
| `rerank.py` | MiniLM embeddings and the scoring used to rank candidates. |
| `wiki.py` | Fast Wikipedia client with a 24 h cache (`cache.db`). |
| `wiki_lazy.py` | A slow, simple Wikipedia client. Only used to compare speed in the report. |
| `wiki_common.py` | Helpers both Wikipedia clients share (User-Agent, "is this a person?"). |
| `llm.py` | Groq calls for the first-person bio and the answers, with a fallback model on rate limits. Reads `GROQ_API_KEY`. |
| `tts.py` | Piper speech synthesis: the operator voice, picking a character voice from the person's facts, one WAV per sentence. `python tts.py --download` fetches the voices. |
| `run_asr.bat` | Double-click to start the app on Windows. |

## The page (`web/`)
| File | What it does |
|---|---|
| `Kurious.dc.html` | The page: 3D globe, live words, the five people, the conversation panel, the voice guide bar, buttons. |
| `support.js` | Runtime for the page template. |
| `mic-worklet.js` | Runs in the browser: turns the microphone into 16 kHz audio chunks for the server. |
| `favicon.svg` | The site icon. |

## Tests (`tests/`, run from the repo root: `py -3.13 -m tests.test_session`)
| File | What it checks |
|---|---|
| `test_session.py` | Push-to-talk, always-listening, trigger and clear words, the Stop & Search button, voice commands and the guardrail, pick → bio → question, barge-in, noise "the". |
| `test_server.py` | Page and WebSocket on one port, one session per tab, nothing leaks between tabs. |
| `test_finalizer.py` | Words are only used once the recognizer is sure of them. |
| `test_wiki.py`, `test_rerank.py` | Wikipedia results and ranking (offline; `--net` for live). |
| `test_people.py` | Live person search mini test (20 queries). |
| `test_llm.py` | Bio and answers stay grounded (`--offline` skips Groq). |
| `test_tts.py` | Voice choice and synthesis speed. |

## Setup and deployment
| File | What it's for |
|---|---|
| `.env.example` | Template for `.env`: copy it and fill in the keys. |
| `requirements.txt` | Python packages. |
| `Dockerfile` | Builds the image with the Vosk model, MiniLM and the Piper voices inside. |
| `compose.yaml` | Runs the image on the server: port, `.env` key, log folder. |
| `.dockerignore`, `.gitignore` | What stays out of the image and out of git (models, `.env`, logs, cache). |
| `README.md` | Overview and quick start. |
| `docs/installation.md` | Install, deploy, models, ports, domain and every setting. |

## Not in git (created locally)
| Path | What's inside |
|---|---|
| `.env` | Copy of `.env.example`: `GROQ_API_KEY`, optional `OPENAI_API_KEY`, `KURIOUS_PORT` on the server. Never commit it. |
| `vosk-model-en-us-0.22-lgraph/` | Speech recognition model (205 MB). |
| `piper-voices/` | The 8 Piper voices (483 MB). |
| `cache.db` | Wikipedia answers for 24 h. Safe to delete; it rebuilds itself. |
| `logs/` | `asr.csv` (per utterance: text, audio length, decode time, real-time factor, peak level in dBFS; speech normally peaks around −20 to −6, below about −40 means the wrong or a muted mic), `latency.csv` (per search), and `last_utterance.wav` only with `--save-audio`. Files like `latency_20260928_101102.csv` are from before a log format change. |
