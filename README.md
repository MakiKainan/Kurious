# Kurious

**Talk to people from history, by voice.** Say a few keywords or a name, pick one of five people found on Wikipedia, and the person introduces themselves and answers your spoken questions in first person, in a voice that fits them.

**Live:** https://kurious.britod.my.id · BINUS COMP6822001 Speech Recognition, final project.

Speech recognition (Vosk) and speech synthesis (Piper) run on our own server; only the bio and answers come from an LLM (Groq), grounded in the person's Wikipedia article.

## How to use it

| Step | Say | What happens |
|---|---|---|
| 1 · Find | *"indonesia independence **search**"* | Words appear live under the globe; the word **search** (or the **Stop & Search** button) runs the search. **clear** starts the sentence over. |
| 2 · Choose | *"number one"* … *"number five"* | Pick one of the five people (or click a face). While the five are shown, only commands are recognised, so a misheard word can't start a new search. |
| 3 · Meet | — | A 10–20 second first-person bio, spoken in a voice chosen from the person's gender and origin. |
| 4 · Ask | *"where were you born"* | The answer comes from the article, spoken back. Your question appears live under the globe. If the answer mentions a page the person's article links to (a place, an event), a Wikipedia card for it appears under the answer. |

Anytime: **goodbye** (back to the five), **new search** (start over), **stop** (stop listening). Hold **Space** to talk, or switch on **Always Listen**. A guide bar at the top always shows what you can say at the current step.

## Pipeline

```
Browser mic ─16 kHz PCM over one WebSocket─► Vosk ASR ─► word finalizer ─► Wikipedia person search ─► MiniLM rerank ─► top 5
                                                                                                                  │ pick
Browser playback ◄── WAV per sentence ── Piper TTS ◄── Groq LLM (bio / answer) ◄── article passages + Wikidata ◄─┘
```

| Stage | Model | Runs on |
|---|---|---|
| Speech recognition | `vosk-model-en-us-0.22-lgraph` | Our server |
| Rerank | `sentence-transformers/all-MiniLM-L6-v2` | Our server |
| Bio and answers | `openai/gpt-oss-120b` (fallback `qwen/qwen3.8-27b`) | Groq API |
| Speech synthesis | Piper, 8 medium voices | Our server |

Sizes, storage paths, ports, environment variables and every server setting: **[docs/installation.md](docs/installation.md)**.

## Run it locally (Windows)

Python 3.13.

```powershell
py -3.13 -m pip install -r requirements.txt
py -3.13 tts.py --download        # Piper voices (483 MB)
```

1. Download `vosk-model-en-us-0.22-lgraph` from https://alphacephei.com/vosk/models and extract it next to `asr.py`.
2. `copy .env.example .env` and put your Groq key in it (free key at console.groq.com). `.env` is gitignored.
3. `py -3.13 asr.py` (or `run_asr.bat`) and open http://localhost:8000. Allow the microphone.

Options: `--port 8000`, `--host 0.0.0.0`, `--no-browser`, `--save-audio` (keeps the last utterance in `logs/` to check the mic; off by default).

## Deploy

Docker on a home server, published through Cloudflare Tunnel:

```bash
git clone https://github.com/britoddd/kurious-person.git ~/kurious && cd ~/kurious
cp .env.example .env && chmod 600 .env && nano .env   # GROQ_API_KEY, optional OPENAI_API_KEY
mkdir -p logs && sudo chown 1000:1000 logs
sudo docker compose up -d --build
```

Then route a hostname in the tunnel to `localhost:7861`. A cron job on the server pulls `main` and rebuilds within 5 minutes of each push. Full steps, the auto-update setup and troubleshooting: [docs/installation.md](docs/installation.md).

## Tests

```powershell
py -3.13 -m tests.test_session; py -3.13 -m tests.test_server; py -3.13 -m tests.test_finalizer   # offline
py -3.13 -m tests.test_wiki; py -3.13 -m tests.test_rerank                                         # offline; --net for live
py -3.13 -m tests.test_people; py -3.13 -m tests.test_tts; py -3.13 -m tests.test_llm --offline
```

Run them from the repo root (the `-m` form keeps the app modules importable).

```text
Kurious/
├── asr.py, server.py, people.py, rerank.py, wiki*.py, llm.py, tts.py   the app
├── web/        the page (globe, panels, mic worklet, icon)
├── tests/      offline and live tests
├── docs/       installation, requirements, file map
├── Dockerfile, compose.yaml, requirements.txt
└── .env.example  copy to .env
```

## Documentation

| Doc | Content |
|---|---|
| [docs/installation.md](docs/installation.md) | Install, deploy, models, ports, domain, settings, operations, conflicts, troubleshooting |
| [docs/FILES.md](docs/FILES.md) | What each file does |
| [docs/requirements.md](docs/requirements.md) | Requirements (FR/NFR) and what changed while building |
| [docs/team_split.md](docs/team_split.md) | Team roles and the WebSocket protocol |
| [docs/rabbit_hole_plan.md](docs/rabbit_hole_plan.md) | The original concept, kept for history |

Logs for the report: `logs/asr.csv` (per utterance: text, audio length, decode time, real-time factor, peak level) and `logs/latency.csv` (per search). Audio is not stored unless `--save-audio` is on.
