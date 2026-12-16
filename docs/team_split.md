# Kurious — Team Split (7 people)

Based on `docs/requirements.md` (FR/NFR numbers refer to it).

**Principle:** split by component, behind fixed interfaces. Everyone builds against the contracts in §2 with stubs, so nobody waits on anyone else. Each builder also owns the **experiment and the report section for their own component**. The report and evaluation are ~70% of the grade (brief §18), so they can't be left to one person at the end.

---

## 1. Roles

| # | Role | Builds | Evaluates / writes in report |
|---|---|---|---|
| P1 | **Lead / integration & deploy** (project lead, repo owner) | `server.py` on one port; per-connection sessions (FR-28, FR-29); the WebSocket protocol (§2); wiring the pipeline together; `Dockerfile` + `compose.yaml` on the home server behind Cloudflare Tunnel; Groq key in the server's `.env` (NFR-6); reviews and merges PRs | System architecture diagram, data flow, deployment (report ch. 3–4) |
| P2 | **ASR (speech in)** | Browser mic capture (AudioWorklet → 16 kHz PCM → WS, FR-1); per-session Vosk + `WordFinalizer` (FR-2); keyword/question modes, push-to-talk and always-listening (FR-3, FR-4); mute during TTS and barge-in (FR-5); voice commands (FR-6) | **WER experiments** with `jiwer` (baseline + accent/noise), ASR latency and RTF, error analysis incl. names; **Speech Recognition Fundamentals** (Vosk/Kaldi: MFCC → acoustic model → lexicon/LM → WFST decoding, partial results) (report ch. 2, ch. 5) |
| P3 | **Retrieval (Wikipedia)** | Person-only search (FR-7); name match (FR-8); rerank top 5 (FR-9); no-match handling (FR-10); full article + Wikidata facts (FR-11); article chunk retrieval for Q&A (FR-19) | ~50-query test set with expected person → **Precision@1, Precision@5, MRR**; justify rerank weights; search latency vs. the `wiki_lazy.py` baseline |
| P4 | **LLM (bio + conversation)** | Groq client; bio prompt, 10–20 s (FR-17); grounded first-person Q&A (FR-18 to FR-21); chat history; off-topic/unsafe redirect (FR-22); per-session rate limit (NFR-6) | ~30 questions over 5 people → **answer correctness and grounding** (hallucination rate); LLM latency |
| P5 | **TTS (voices)** | Piper wrapper; operator voice (FR-13); character-voice rules from Wikidata (FR-14); sentence-by-sentence streaming (FR-16); audio frames over WS | Piper RTF and time to first audio (NFR-3); voice-rule table; "does the voice fit?" item in the questionnaire |
| P6 | **Frontend** | Globe kept for home and keywords (FR-23); top-5 tiles (FR-24); person + chat panel (FR-25); listening/thinking/speaking states and latency display (FR-26); audio playback; voice label (FR-15); browser testing (FR-27) | Screenshots and interface section (brief §16); usability fixes from user testing |
| P7 | **Research, user testing & report lead** | End-to-end latency report from `logs/` (NFR-8); keeps the shared **AI Usage Log** | Problem statement and target user (§1 of requirements); **user testing with ≥ 5 real students** (tasks, observation, questionnaire, analysis); **combined evaluation** linking feedback to WER, latency and retrieval results; assembles the final report + AI declaration |

**Code is written with AI assistance.** A role means **ownership**:
- prompting the code
- checking it actually works (tests, live runs, measurements)
- logging it in the AI Usage Log
- being able to explain it

The brief allows AI-written code, but grades verification and understanding (brief §21.3–21.5). Per-person roles also give every member a clear part to present.

**Everyone:**
- Owns the tests for their own module.
- Adds their own AI-tool use to the AI Usage Log as they go (brief §21.2).
- Can explain their part in the demo (brief §21.3).

**Lighter roles:** P3 (retrieval) is the smallest build, because most of it already exists in `wiki.py` / `rerank.py`. If someone falls behind, P3 takes over that person's evaluation work.

---

## 2. Contracts (agree on these first, then freeze)

### Python interfaces

```python
# P3 — wiki.py / rerank.py
find_people(words: list[str]) -> list[dict]               # person candidates
top_people(words, candidates, k=5) -> list[dict]          # {pageid, title, description, thumbnail, score}
article_text(pageid: int) -> str
facts(pageid: int) -> dict                                # {gender, citizenship, born, died}
chunks(question: str, text: str, k=4) -> list[str]

# P4 — llm.py
bio(person: dict, intro: str) -> str
answer(person: dict, context: list[str], history: list[dict], question: str) -> str

# P5 — tts.py
voice_for(facts: dict, pageid: int) -> str                # voice id
speak(text: str, voice: str) -> Iterator[bytes]           # PCM/WAV per sentence
OPERATOR_VOICE: str
```

### WebSocket protocol (P1 owns it; P2 and P6 use it)

| Direction | Message |
|---|---|
| browser → server | binary frame = int16 16 kHz mono PCM |
| browser → server | `{"type":"ptt","down":true\|false}`, `{"type":"auto_listen","on":bool}`, `{"type":"stop"}`, `{"type":"pick","index":0-4}`, `{"type":"back"}`, `{"type":"new_search"}`, `{"type":"playback_done"}` |
| server → browser (ASR) | `{"type":"listening"}` (new query), `{"type":"paused","paused"}` (always-listening off), `{"type":"stopped"}` (utterance ended, reveal), `{"type":"partial","text"}`, `{"type":"query","words"}`, `{"type":"mode","mode","command","index"}` |
| server → browser (people) | `{"type":"people","items":[{pageid,title,description,thumbnail,url,extract}, …≤5]}` (empty = nobody found) |
| server → browser (person) | `{"type":"person","person":{…card, facts:{gender,citizenship,born,died}},"voice":"label"}`, then `{"type":"chat","role":"user\|person\|operator","text"}` for the bio, questions, answers and operator hints |
| server → browser (card) | `{"type":"link","text":"<the answer>","link":{title,description,extract,thumbnail,url}}` after an answer that mentions a page the person's article links to; shown under that answer |
| server → browser (status) | `{"type":"state","value":"idle\|listening\|thinking\|speaking"}`, `{"type":"latency","stage":"search\|llm\|tts","ms"}`, `{"type":"error","message"}` |
| server → browser (speech) | `{"type":"audio_start","voice"}`, then binary frames (each one complete WAV = one sentence), then `{"type":"audio_end"}`. The browser sends `playback_done` when playback ends or is cut by push-to-talk |

Any change to a contract goes through P1 and gets announced to the whole team.

---

## 3. Order of work

| Phase | What | Who |
|---|---|---|
| 0. Contracts | Agree on §2; P1 merges stub modules (fake data) so every part runs end to end | all, led by P1 |
| 1. Build in parallel | Each role replaces its stub with the real thing, with tests | P1–P6 |
| 1. (same time) | Recruit the ≥ 5 test users, draft tasks + questionnaire, prepare the WER recording script, start the AI log | P7, P2 |
| 2. Integrate & deploy | Connect everything, deploy to the home server (see `docs/installation.md`), fix latency (NFR-1 to NFR-4) | P1 + all |
| 3. Experiments | WER, Precision@k/MRR, answer quality, latency/RTF on the deployed and local builds | P2, P3, P4, P5, P7 |
| 4. User testing | ≥ 5 real users; P6 fixes urgent usability problems | P7, P6 |
| 5. Report | Each owner writes their section; P7 merges and writes discussion + conclusion | all, led by P7 |

**Critical path:** P1 (sessions + protocol) → P2 (audio streaming) → P6 (UI). Protect these.

P4 and P5 can start immediately and test from the command line without the UI.

---

## 4. Git workflow

- One branch per role (`feat/asr`, `feat/retrieval`, …). Open a PR into `main`, and P1 reviews it.
- Never commit `.env`, model folders or the brief `.docx`; these are already in `.gitignore`.
- Groq key: each dev uses their own free key in a local `.env`. The deployed key lives only in the server's `.env` (chmod 600).
