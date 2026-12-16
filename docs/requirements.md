# Kurious — Requirements (Person-Learning Realignment)

**Status:** v3, implemented (branch `main` of github.com/britoddd/kurious-person). Where the build differs from this text, §0 wins.

## 0. As built: changes from v3

| Area | v3 said | As built, and why |
|---|---|---|
| Keyword search (FR-3) | Each finalized word triggers a search | Words collect live on screen; the spoken word **search** (or the **Stop & Search** button) runs the search, **clear** drops the words so far. Live search fired on stray speech in Always Listen. |
| Choosing (FR-6) | Voice commands on the normal recognizer | While the five are shown, Vosk decodes with a **command-only grammar** (number one…five, back, goodbye, new search, stop), so a misheard number can't start a search. |
| Commands | back, new search | Added **goodbye** (= back), **restart / start over** (= new search), **stop / stop listening**. |
| Noise | — | A leading "the" (breath and mic noise) is dropped; an utterance of only "the" is ignored. |
| Guidance | Operator voice | Plus an always-visible **voice guide bar** with the commands for the current step. |
| Operator voice (FR-13) | `en_US-lessac-high` | `en_US-lessac-medium`: ~50 MB smaller, still clear. |
| Character voice (FR-14) | British for UK/Commonwealth, multi-speaker models, slower rate for older eras | 8 single-speaker medium voices; British also for **European** citizens; the page id picks between the 2 voices of a group; no rate change. |
| Hosting (§5, NFR-4/5/6) | Hugging Face Space, free CPU | **Home server (Debian) + Docker Compose + Cloudflare Tunnel** at `https://kurious.britod.my.id`. Hugging Face Docker Spaces now need a paid PRO account. Key in the server's `.env`. See `docs/installation.md`. |
| NFR-9 | `python app.py` | `python asr.py` |

Measured against the NFRs (laptop, recorded speech): NFR-1 words appear 0.65–1.07 s after they end (**missed**: Vosk lgraph partials lag); NFR-2 ~1.5 s new, 0.1–0.2 s cached; NFR-3 bio 1.4 s, answer 0.8–1.1 s; NFR-4 three users at once: bio 1.4–1.5 s, answer 0.8 s (met).
**Date:** 2026-12-16
**Source brief:** `Form Submit Final Project COMP6822001.docx` (repo root). Section numbers like "brief §3" refer to it.
**Replaces the concept in:** `docs/rabbit_hole_plan.md`. That plan stays for history and for the evaluation items that still apply.

---

## 1. Goal

Kurious is a voice learning platform about **people**, for anyone to use in their free time.
1. The user says a few keywords ("painting sunflowers") or a name ("Albert Einstein").
2. The system shows the **top 5 people** from Wikipedia who match, and the user picks one.
3. A short bio is read aloud.
4. The user then **talks with the system** about that person. Answers are spoken in a voice estimated to fit the person, and are grounded only in their Wikipedia article.

It is **deployed on the internet** on free services, so anyone can use it from a browser.

### Target user (brief §4–5)
- **Platform audience:** anyone curious who wants to learn about notable people casually, by listening and talking instead of reading.
- **Report / user-testing group:** this must be concrete and reachable, because the brief rejects generic groups. **Chosen:** university students (e.g. BINUS) who use free time, such as commuting or breaks, for casual self-learning and prefer audio to reading long articles.
  - **Problem:** Wikipedia biographies are long and text-heavy. Finding the right person from a vague memory ("that painter with the sunflowers") takes several searches.
  - **Solution:** voice keywords → the right person → a short spoken bio → spoken Q&A, hands-free.
  - **Usage scenario:** at home or on a break, laptop or phone, a few minutes per session.

---

## 2. User Flow

1. **Home page:** user opens the website (HTTPS) and allows mic access. The **operator voice** greets them and explains what to do.
2. **Keywords:** the user speaks keywords or a name. Partial and final words appear live as globe tiles.
3. **Choose a person:** the **top 5 people** appear on the globe (portrait, name, one-line description). The operator voice says "I found 5 people, pick one". The user picks by clicking, or by voice ("number two" or the person's name).
4. **Bio:** a 10–20 s spoken bio, in the **person's estimated voice**, with the text on screen.
5. **Questions:** the user asks by voice (push-to-talk or always-listening). Answers come in the person's voice and appear in a chat transcript.
6. **Next:** the user can go back to the top 5, start a new search, or keep asking.

---

## 3. Functional Requirements

### 3.1 Speech input (ASR)
- **FR-1** The browser captures the mic (`getUserMedia` + AudioWorklet), converts it to 16 kHz mono int16 PCM, and streams it to the server over the WebSocket.
- **FR-2** The server runs Vosk (`vosk-model-en-us-0.22-lgraph`) per connection, reusing `WordFinalizer` from `asr.py`. It emits `partial` and finalized `query` events as today.
- **FR-3** There are two modes:
  - **Keyword mode:** live, each finalized word triggers a search, as today.
  - **Question mode:** the whole utterance is collected and sent as one question.
  - **Both modes show partial transcription on screen while the user is still speaking** (brief §3). The question is sent only when the utterance ends.
- **FR-4** Turn-taking supports both:
  - **Push-to-talk** (default): hold the button or Space to speak, release to send.
  - **Always listening** (toggle): Vosk's end-of-utterance `Result()` ends the question.
- **FR-5** The mic is muted while TTS is speaking, so the system never transcribes its own voice. Pressing push-to-talk interrupts playback (barge-in).
- **FR-6** Voice commands during the session: "number one" to "number five" or a person's name (pick), "back" (top-5 list), "new search".

### 3.2 Person retrieval (Wikipedia)
- **FR-7** Only person articles are returned.
  - The search adds `hastemplate:"Birth date|Birth date and age|Death date and age"` to the query.
  - Results are then filtered with the existing `is_person` category check (`wiki_common.add_flags`), which removes team or event pages that slip through.
  - *Measured 2026-12-16:* a plain search returned only 1–4 people per ~60 candidates and missed obvious answers ("football portugal" had no Cristiano Ronaldo). With the template filter, results were mostly people (Steve Jobs and Steve Wozniak for "apple computer", Sukarno and Mohammad Hatta for "indonesia independence").
- **FR-8** A spoken full name works too. An exact or near title match is always included in the top 5.
- **FR-9** The reranker (`rerank.py`) is retuned for people:
  - Drop the "obviousness" penalty.
  - Weight fame (pageviews) more.
  - Keep the obscure-person filter.
  - Return the **top 5**. Weights get justified with the Precision@5 / MRR evaluation (§7).
- **FR-10** If no person matches, the operator voice says so and asks for different keywords. No fallback to non-person articles.
- **FR-11** When a person is picked, the server fetches:
  - the **full article plain text**, as context for Q&A
  - their **Wikidata facts** for voice estimation: sex or gender (P21), country of citizenship (P27), date of birth (P569), date of death (P570)

  Both are cached in sqlite like current searches.

### 3.3 Voices (TTS)
- **FR-12** All TTS uses **Piper** (local neural TTS) running on the server. Audio is sent to the browser over the WebSocket and played there.
- **FR-13 Operator voice:** one clear, neutral English voice for everything outside the person dialogue: home page, instructions, the top-5 list, errors. Default: `en_US-lessac-high`, chosen for clarity.
- **FR-14 Character voice (estimation, not imitation):** each person gets a Piper English voice picked by rules.
  - **Gender:** male or female voice (from P21, or pronouns in the article as a fallback).
  - **Accent region:** British voice for UK/Ireland and Commonwealth citizenship, US voice otherwise. Uses the GB and US English voice sets.
  - **Age feel:** a slightly slower speaking rate (Piper `length_scale`) for people who died old or are from earlier eras. Multi-speaker models (e.g. VCTK / LibriTTS) give several voices per gender and region.
  - **Consistency:** the same person always gets the same voice. The speaker is chosen by hashing the page id.
  - Never clone or imitate a real person's recorded voice.
- **FR-15** The UI shows a small label in the person view: "Synthetic voice chosen to fit, not the real person's voice. Content from Wikipedia."
- **FR-16** Long text is synthesized sentence by sentence, so playback starts after the first sentence.

### 3.4 Bio
- **FR-17** The bio is **10–20 s of speech (~25–50 words)**: who they are, their era, and what they are best known for. The LLM generates it from the article intro. If the LLM is unavailable, the first 1–2 sentences of the intro are read.

### 3.5 Conversation (Q&A)
- **FR-18** Questions are answered by an LLM via the **Groq free-tier API**. The lecturer has confirmed an LLM API is allowed; only the ASR must be local. The endpoint is OpenAI-compatible, so the provider can change by config.
- **FR-19** Grounding: the prompt contains the person's article text, or the most relevant chunks if it is too long (picked with the MiniLM model we already load). The LLM must answer only from it and otherwise say the article doesn't cover it.
- **FR-20** Multi-turn: the last ~6 Q&A turns are kept per session, so follow-ups like "where did he study?" or "and after that?" work.
- **FR-21** The person answers in **first person**, for living and historical people alike ("I painted *Sunflowers* in 1888"). The first-person framing never adds facts beyond the article (FR-19), and the FR-15 label is always visible.
  - Answers are short and spoken-style (2–4 sentences), spoken in the character voice, and shown in the chat transcript with a link to the Wikipedia article.
- **FR-22** Off-topic or unsafe questions get a polite redirect back to the person.

### 3.6 Frontend (keep the globe)
- **FR-23** Keep the 3D globe (`superfront end/Kurious.dc.html`) for the home and keyword phases.
- **FR-24** The top 5 people are shown as numbered globe tiles or cards (portrait, name, description), selectable by click or voice.
- **FR-25** After a pick, a person panel with a chat view slides in:
  - portrait, name, description
  - bio text
  - chat transcript (user bubbles show the live partial ASR text, which becomes final; system bubbles show the answers)
  - mic button with push-to-talk / always-listening toggle
  - "back to top 5" and "new search" buttons
  - the voice label (FR-15)
- **FR-26** Visible states: listening, thinking (searching / LLM), speaking. Latency is shown per turn (brief §10 sample UI).
- **FR-27** Works in current Chrome, Edge and Firefox on desktop. Mobile is best-effort.

### 3.7 Sessions
- **FR-28** Every WebSocket connection is its own session: its own Vosk recognizer, finalizer, query, top 5, chosen person, chat history and TTS queue. No global state, and nothing is broadcast between users. (Today `asr.py` keeps global state and `server.broadcast` sends to every client, so this has to change.)
- **FR-29** Sessions are in memory only and dropped on disconnect. There are no accounts and no stored audio.

---

## 4. Non-Functional Requirements

| ID | Requirement | Target |
|---|---|---|
| NFR-1 | Partial words appear after speech | ≤ 500 ms |
| NFR-2 | Last keyword → top 5 shown | ≤ 3 s (cold Wikipedia), ≤ 1 s cached |
| NFR-3 | End of question → first TTS audio | ≤ 3 s |
| NFR-4 | Concurrent users on one free Space | ≥ 3 without missing NFR-1 to NFR-3 |
| NFR-5 | Cost | Free-tier only. Nothing billed. |
| NFR-6 | Security | Groq key only in Space secrets, never sent to the browser. Per-session LLM rate limit, so one visitor can't drain the free quota. |
| NFR-7 | Privacy | Audio is processed in memory and not stored. Logs hold text and timings only. |
| NFR-8 | Measurability | Every stage is timestamped into `logs/` (ASR, search, rerank, LLM, TTS) for the report. |
| NFR-9 | Local run | `python app.py` runs the same app fully on a laptop (for the demo and for experiments). |

---

## 5. Architecture & Deployment

```
Browser (HTTPS)
  mic → AudioWorklet (16 kHz PCM) ──WS──┐
  globe + top 5 + person chat ◄──WS─────┤
  audio playback ◄── TTS audio ─────────┤
                                        │  one port (7860)
Home server, Docker container (2 vCPU / 4 GB is enough; uses ~1.8 GB)  ← v3: Hugging Face Space
  HTTP static files + WebSocket
  per session: Vosk → finalizer → wiki (person filter) → rerank (top 5)
               → bio/answer (Groq API) → Piper TTS (operator or character voice)
  shared: Vosk model, MiniLM model, Piper voices, sqlite cache
        │
        ├── Wikipedia Action API + Wikidata (free)
        └── Groq API (free tier, key in the server's .env)
```

- **Hosting (as built):** our Debian home server with Docker Compose, published through Cloudflare Tunnel, which gives HTTPS (browsers need it for mic access) and WebSockets without opening a router port. (v3 planned a free Hugging Face Space; Docker Spaces now need PRO.)
- **ASR stays self-hosted:** Vosk runs inside our own server process, not as an external speech API (brief §11). NFR-9 lets the demo run entirely on a laptop as well.
- **Single port:** the HTTP server (8000) and WebSocket server (8765) are merged into one server on one port, so one tunnel route (or one Space port) is enough.
- **Models in the image:** the Vosk lgraph model, MiniLM and the chosen Piper voices are downloaded at Docker build time, so there is no download at runtime.
- **Cache:** sqlite `cache.db` stays. It is wiped when the container is rebuilt, which is acceptable because it is only a cache.

---

## 6. Changes to the Current Code

| File | Change |
|---|---|
| `asr.py` | Keep `WordFinalizer`. Replace the `sounddevice` mic loop and global state with a per-session class fed by WebSocket audio. Keyboard/`msvcrt` controls go away. |
| `server.py` | One port: static files and WebSocket together. Per-connection sessions instead of `broadcast`. |
| `wiki.py` | Person template filter, full-article text fetch, Wikidata facts fetch. |
| `wiki_lazy.py` | **Kept** as the latency baseline for the report. Update it only if needed to keep the comparison fair. |
| `rerank.py` | Person weights, no obviousness penalty, top 5, plus chunk retrieval for Q&A grounding. |
| New: LLM client | Groq calls for bio + Q&A, history, grounding prompt. |
| New: TTS | Piper wrapper: operator voice, character-voice rules (FR-14), sentence-by-sentence synthesis. |
| `superfront end/` | Mic capture, push-to-talk / always-listening, top-5 selection, person chat panel, audio playback. |
| New: `Dockerfile`, `compose.yaml` | Image build with the models inside; compose runs it on the server. |
| `requirements.txt` | Add `piper-tts` and an OpenAI-compatible client (or plain `requests`). Remove `sounddevice`. |
| Tests | Session isolation, person filter, voice rules, grounding prompt, TTS chunking. |

---

## 7. Evaluation Impact (brief §12–14, §18)

- **WER:** baseline clean speech, plus at least one condition (accent, noise). Utterances include keywords, **person names** and **free-form questions**. Names are a known Vosk lgraph weakness and get their own error-analysis category.
- **Latency:** NFR-1 to NFR-3, plus RTF for Vosk and Piper.
- **Retrieval:** about 50 keyword queries with a known expected person. Report **Precision@1, Precision@5 and MRR**, since the user picks from the top 5.
- **Answer quality:** about 30 questions over 5 people. Rate whether each answer is correct and grounded (catches hallucination).
- **Voice fit:** in user testing, ask "does the voice fit the person?" on a 1–5 scale.
- **User testing:** at least 5 users from the §1 test group complete the tasks (find a person from a vague clue, listen to the bio, ask 3 questions), then fill in a questionnaire. Results are linked to WER and latency in the discussion (brief §9).

---

## 8. Out of Scope (for now)

User accounts, saved history, languages other than English, mobile app, voice cloning of real people, people not on English Wikipedia, image/video content beyond the portrait.

---

## 9. Decisions Log

| # | Question | Decision |
|---|---|---|
| 1 | LLM API allowed? | Yes, the lecturer confirmed. Only the ASR must be local. |
| 2 | Target user | Platform for anyone; report test group per §1 (see open Q-A). |
| 3 | Bio length | 10–20 s (~25–50 words). |
| 4 | Ambiguous picks | Always show the top 5, and the user chooses. |
| 5 | `wiki_lazy.py` | Keep. |
| 6 | Voices | Operator voice for home and system prompts. Estimated character voice for the person dialogue. |
| 7 | Speaking a name directly | Supported (FR-8). |
| 8 | Report test group | University students who use free time for casual self-learning (§1). |
| 9 | Dialogue perspective | First person for everyone (FR-21). |
| 10 | Brief `.docx` | Kept out of git (`*.docx` in `.gitignore`). |
