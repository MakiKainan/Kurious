# Kurious — Installation and Settings Reference

One place to look up what runs where, on which port, with which model and setting. Read §1 before changing anything on the server, and §9 when something clashes with another service.

- **Live site:** https://kurious.britod.my.id
- **Repository:** https://github.com/britoddd/kurious-person (branch `main`; a fork of `MakiKainan/Kurious`)
- **Server:** home server, Debian (x86-64), Docker Engine + compose plugin, Docker commands run with `sudo`

---

## 1. Settings at a glance

| What | Value | Where it is set |
|---|---|---|
| Public address | `https://kurious.britod.my.id` (HTTPS, port 443) | Cloudflare dashboard: tunnel public hostname |
| Tunnel route | `kurious.britod.my.id` → `HTTP` `localhost:7861` | Zero Trust → Networks → Tunnels → our tunnel → Public Hostname |
| Route order | The kurious route must be **above** the `*.britod.my.id` wildcard route | Same page; drag to reorder |
| Host port (server) | `127.0.0.1:7861` (loopback only) | `KURIOUS_PORT=7861` in the server's `.env`, read by `compose.yaml` |
| Container port | `7860` | `Dockerfile` `CMD` (`--port 7860`) and the right side of the `ports:` line in `compose.yaml` |
| Local development port | `8000` on `localhost` | `python asr.py --port 8000` (default) |
| App folder on the server | `~/kurious` (a git checkout of the repo) | Where `docker compose` is run; holds `.env` and `logs/` |
| Compose project / container | project `kurious`, container `kurious-kurious-1`, network `kurious_default` | Named after the app folder |
| Secrets | `GROQ_API_KEY`, optional backup `OPENAI_API_KEY` | Server: `~/kurious/.env` (chmod 600). Laptop: `.env` in the repo root. Both gitignored |
| Logs | `logs/asr.csv`, `logs/latency.csv` | Server: `~/kurious/logs/` (mounted into the container) |

**Ports already used by other services on the server:** `7860`. That is why the host port is `7861`. Check before picking a port: `sudo ss -ltnp | grep :<port>` prints nothing if it is free.

---

## 2. What runs where

```
Browser (laptop or phone)
  │  HTTPS page + secure WebSocket (wss://kurious.britod.my.id/ws)
  ▼
Cloudflare edge ──► cloudflared on the server (outbound tunnel, no open router port)
                      │  http://localhost:7861
                      ▼
Docker container "kurious" (one Python process, port 7860 inside)
  ├─ static page + WebSocket server (server.py, asr.py)
  ├─ Vosk speech recognition                    ── local model
  ├─ person search (Wikipedia + Wikidata APIs)  ── internet
  ├─ MiniLM reranker                            ── local model
  ├─ Groq LLM for bio and answers               ── internet API
  └─ Piper speech synthesis                     ── local voices
```

Mic audio, recognition and speech synthesis never leave the server. Only text goes out: the keywords to Wikipedia and the question plus article passages to Groq.

---

## 3. Models

| Stage | Model | Size | Runs on | Stored at (laptop) | Stored at (container) | How it gets there | Change it in |
|---|---|---|---|---|---|---|---|
| Speech recognition | `vosk-model-en-us-0.22-lgraph` (Kaldi) | 205 MB | Server CPU | `vosk-model-en-us-0.22-lgraph/` in the repo root | `/home/user/app/vosk-model-en-us-0.22-lgraph` | Downloaded from alphacephei.com (manually on the laptop, by the `Dockerfile` in the image) | `MODEL_PATH` in `asr.py`, and the URL in the `Dockerfile` |
| Rerank the people found | `sentence-transformers/all-MiniLM-L6-v2` | 22 M params, 90 MB | Server CPU | `%USERPROFILE%\.cache\huggingface` | `/home/user/.cache/huggingface` | Downloaded from Hugging Face on first load (baked into the image at build) | `MODEL_NAME` in `rerank.py` |
| Bio and answers | `openai/gpt-oss-120b` | ~120 B, mixture of experts | Groq cloud | — | — | API call | `GROQ_MODEL` env var |
| Fallback when rate-limited (HTTP 429) | `qwen/qwen3.8-27b` | 27 B | Groq cloud | — | — | API call | `GROQ_FALLBACK_MODEL` env var (`""` turns the fallback off) |
| Backup when Groq fails (dead key, both quotas gone, outage) | `gpt-4.1-mini` (only if `OPENAI_API_KEY` is set) | — | OpenAI cloud | — | — | API call | `OPENAI_MODEL`, `OPENAI_URL` env vars |
| Speech synthesis | Piper, 8 medium voices | 483 MB | Server CPU | `piper-voices/` in the repo root | `/home/user/app/piper-voices` | `python tts.py --download` (run by the `Dockerfile`) | `OPERATOR_VOICE` and `GROUPS` in `tts.py` |

**Piper voices.** Operator (home page, prompts): `en_US-lessac-medium`. Character voices, picked from Wikidata gender and citizenship: male UK/Commonwealth/Europe → `en_GB-alan-medium`, `en_GB-northern_english_male-medium`; other male → `en_US-ryan-medium`, `en_US-joe-medium`; female UK/Commonwealth/Europe → `en_GB-cori-medium`; other female → `en_US-amy-medium`, `en_US-kristin-medium`; unknown gender → the operator voice.

**Swapping the Vosk model:** the command-only mode used while five people are shown builds a grammar at runtime. That works with `lgraph` and small models, not with the big `vosk-model-en-us-0.22`. A big model would also need several GB more RAM.

---

## 4. External services

| Service | Used for | Address | Key / limit |
|---|---|---|---|
| OpenAI (optional backup) | Bio and answers when Groq fails | `https://api.openai.com/v1/chat/completions` (`OPENAI_URL`) | `OPENAI_API_KEY`; paid per token |
| Groq | Bio and answers | `https://api.groq.com/openai/v1/chat/completions` (`GROQ_URL`) | `GROQ_API_KEY`. Free tier has a daily request limit per model (check console.groq.com → Settings → Limits). The app allows 10 LLM calls per minute per browser session (`LLM_PER_MINUTE` in `asr.py`) |
| Wikipedia API | Person search, article text | `https://en.wikipedia.org/w/api.php` | No key. Sends `USER_AGENT` from `wiki_common.py` |
| Wikidata API | Gender, citizenship, birth and death | `https://www.wikidata.org/w/api.php` | No key |
| Hugging Face | MiniLM and Piper voice downloads | `huggingface.co` | Build time only |
| alphacephei.com | Vosk model download | `alphacephei.com/vosk/models` | Build time only |
| jsDelivr, Google Fonts | three.js globe, fonts (loaded by the browser) | `cdn.jsdelivr.net`, `fonts.googleapis.com` | — |

The container needs outbound HTTPS. Nothing needs to reach the server from outside except through the tunnel.

---

## 5. Configuration

### Environment variables

| Variable | Default | Used by | Notes |
|---|---|---|---|
| `GROQ_API_KEY` | — (required) | `llm.py` | Env var, or `.env` next to `llm.py` (laptop; the `GROQ_*` URL/model and `OPENAI_*` lines are read from there too). Never printed, never sent to the browser |
| `GROQ_MODEL` | `openai/gpt-oss-120b` | `llm.py` | |
| `GROQ_FALLBACK_MODEL` | `qwen/qwen3.8-27b` | `llm.py` | Has its own quota on Groq; `""` disables |
| `GROQ_URL` | Groq chat completions URL | `llm.py` | Any OpenAI-compatible endpoint |
| `OPENAI_API_KEY` | — (off) | `llm.py` | Backup LLM, used only after Groq fails on both models. Optional |
| `OPENAI_MODEL` | `gpt-4.1-mini` | `llm.py` | Use a non-reasoning chat model |
| `OPENAI_URL` | `https://api.openai.com/v1/chat/completions` | `llm.py` | Any OpenAI-compatible endpoint; a second Groq key works too (Groq URL + `openai/gpt-oss-120b`) |
| `TORCH_THREADS` | `4` (image: `2`) | `rerank.py` | CPU threads for MiniLM |
| `TTS_THREADS` | `2` (image: `2`) | `tts.py` | CPU threads for Piper. Must not exceed the CPUs the container gets, or Piper slows down 10–100× |
| `KURIOUS_PORT` | `7860` | `compose.yaml` only | Host port on the server (ours: `7861`) |
| `HF_HOME` | image: `/home/user/.cache/huggingface` | sentence-transformers | Where MiniLM is cached |

Compose passes `GROQ_API_KEY` and the three `OPENAI_*` variables into the container. To set another variable on the server, add it under `environment:` in `compose.yaml` (e.g. `GROQ_MODEL: ${GROQ_MODEL:-openai/gpt-oss-120b}`) and put the value in `.env`.

### Command-line options (`asr.py`)

| Option | Default | Meaning |
|---|---|---|
| `--host` | `localhost` | `0.0.0.0` to accept other machines (the container uses it) |
| `--port` | `8000` | One port for the page and the WebSocket (`/ws`) |
| `--no-browser` | off | Don't open the browser at start |
| `--save-audio` | off | Keep the last utterance as `logs/last_utterance.wav`, to check the mic. Off by default: audio is not stored |

### Files the app writes

| File | Content | Kept? |
|---|---|---|
| `logs/asr.csv` | One row per utterance: text heard, audio length, decode time, real-time factor, peak level (dBFS) | Server: yes (`./logs` is mounted) |
| `logs/latency.csv` | One row per search: query, wait and search time, top person | Server: yes |
| `logs/last_utterance.wav` | Only with `--save-audio` | Server: yes |
| `cache.db` | Wikipedia answers, 24 h | Server: inside the container, lost on rebuild (it is only a cache) |

A log file whose header changed is renamed to `<name>_<timestamp>.csv` instead of being mixed.

### Server resources

Measured with the app warm (all models and voices loaded): **1.8 GB RAM**; five extra connections add about 13 MB. Plan for **2 vCPU, 4 GB RAM, 10 GB disk** (the image is 3.7 GB). No GPU. On the laptop, 3 users at once got their bio audio in 1.4–1.5 s and answers in 0.8 s, the same as one user.

---

## 6. Local installation (Windows laptop, development)

Needs Python 3.13 (`py -3.13`).

```powershell
git clone https://github.com/britoddd/kurious-person.git
cd kurious-person
py -3.13 -m pip install -r requirements.txt        # includes torch (CPU build on Windows), a large download
```

1. **Vosk model:** download `vosk-model-en-us-0.22-lgraph.zip` from https://alphacephei.com/vosk/models and extract it so `vosk-model-en-us-0.22-lgraph\` sits next to `asr.py`.
2. **Piper voices:** `py -3.13 tts.py --download` (483 MB into `piper-voices\`).
3. **Keys:** `copy .env.example .env`, then set `GROQ_API_KEY` (and optionally `OPENAI_API_KEY`). Leave `KURIOUS_PORT` as is; only Docker reads it.
4. **Run:** `py -3.13 asr.py` (or double-click `run_asr.bat`). It opens http://localhost:8000. The first start downloads MiniLM (~90 MB) and then prints `[reranker ready]`, `[search warm]`, `[voices ready: 8]`.

`localhost` counts as a secure origin, so the browser allows the mic over plain HTTP. If the server always hears "the", the browser is using the wrong microphone: pick the right one from the mic icon in the address bar.

**Tests** (in `tests/`, run from the repo root): `py -3.13 -m tests.test_session`, `tests.test_server`, `tests.test_finalizer` (offline); `tests.test_wiki`, `tests.test_rerank` (offline, `--net` for live), `tests.test_people` (live), `tests.test_tts`, `tests.test_llm --offline` (or without the flag to call Groq).

---

## 7. Server installation (first time)

On the Debian server. Docker must be installed from Docker's own apt repository (https://docs.docker.com/engine/install/debian/), which includes the compose plugin: `sudo docker compose version` must work.

```bash
git clone https://github.com/britoddd/kurious-person.git ~/kurious
cd ~/kurious
cp .env.example .env && chmod 600 .env && nano .env   # set GROQ_API_KEY (optional OPENAI_API_KEY); KURIOUS_PORT=7861 already
mkdir -p logs && sudo chown 1000:1000 logs        # the app runs as uid 1000 and writes its logs here
sudo docker compose up -d --build                  # first build: 10–15 minutes
sudo docker compose logs -f kurious                # wait for [search warm] and [voices ready: 8]
curl -I http://127.0.0.1:7861/                     # expect: 302, location: /Kurious.dc.html
```

The container restarts by itself after a crash or reboot (`restart: unless-stopped`) as long as Docker starts at boot (`sudo systemctl enable docker`).

### The tunnel route

Our cloudflared tunnel is managed in the Cloudflare dashboard (its service runs with `--token`; check with `systemctl cat cloudflared | grep ExecStart`).

1. Zero Trust → **Networks → Tunnels** → our tunnel → **Configure** → **Public Hostname** → **Add a public hostname**: subdomain `kurious`, domain `britod.my.id`, path empty, service type **HTTP**, URL **`localhost:7861`**. Save; the DNS record (`kurious` CNAME → `<tunnel-id>.cfargotunnel.com`, proxied) is created by the dashboard.
2. **Drag the kurious route above the `*.britod.my.id` wildcard route.** Routes match top to bottom; below the wildcard, the site shows another app.
3. Check: `curl -sI https://kurious.britod.my.id | grep -iE "^HTTP|^location"` → `HTTP/2 302` and `location: /Kurious.dc.html`.

If the tunnel is ever moved to a config file (`/etc/cloudflared/config.yml`), the same rule goes **above** the catch-all:

```yaml
  - hostname: kurious.britod.my.id
    service: http://localhost:7861
  - service: http_status:404
```

then `sudo cloudflared tunnel --config /etc/cloudflared/config.yml ingress validate` and `sudo systemctl restart cloudflared`. If cloudflared runs in a container instead, `localhost` is that container: run `sudo docker network connect kurious_default <cloudflared-container>` and use `http://kurious:7860`.

**Recommended:** protect the Groq quota with Cloudflare Access: Zero Trust → Access → Applications → Add → Self-hosted, hostname `kurious.britod.my.id`, allow the team's emails with One-time PIN.

---

## 8. Day-to-day operations (server, in `~/kurious`)

| Task | Command |
|---|---|
| Update to the latest `main` | Automatic within 5 min of a push (see *Automatic updates* below). By hand: `git pull && sudo docker compose up -d --build` (code-only rebuild: 1–2 min) |
| Roll back | Preferred: `git revert <commit>` on the laptop and push; the auto-update deploys it. On the server only: comment out the cron line first (otherwise it moves back to `main` within 5 min), then `git checkout <commit> && sudo docker compose up -d --build`; back to latest: `git checkout main && git pull` and re-enable the cron line |
| Status | `sudo docker compose ps` (expect `127.0.0.1:7861->7860/tcp`) |
| Follow the log | `sudo docker compose logs -f kurious` |
| Restart / stop / start | `sudo docker compose restart` · `sudo docker compose down` · `sudo docker compose up -d` |
| Resource use | `sudo docker stats kurious-kurious-1` |
| Read the logs | `tail -20 logs/asr.csv` · `tail -20 logs/latency.csv` |
| LLM keys and quota left | `sudo docker compose exec kurious python llm.py --check` (laptop: `py -3.13 llm.py --check`). One tiny request per model; keys are never printed |
| Check the mic audio the server hears | Add `command: ["python", "asr.py", "--host", "0.0.0.0", "--port", "7860", "--no-browser", "--save-audio"]` under the service, `sudo docker compose up -d`, then listen to `logs/last_utterance.wav`. Remove it afterwards |
| Scripted demo (no microphone, no LLM quota) | Add `?demo` to the page URL, e.g. `https://kurious.britod.my.id/Kurious.dc.html?demo`. It replays three sessions of the real flow (search, the five, "number one", bio, one question), silently. The page also falls back to it by itself when the server cannot be reached. Click **demo mode** at the top right to connect to the server instead |
| Find the app folder of a running container | `sudo docker inspect kurious-kurious-1 --format '{{ index .Config.Labels "com.docker.compose.project.working_dir" }}'` |

Compose commands only see the containers of the folder they are run in. From another folder, `docker compose` says the service is not running even when the site works; use plain `sudo docker ps` / `sudo docker logs <name>` or `cd` to the app folder.

### Automatic updates

A root cron job checks GitHub every 5 minutes. When `main` has new commits, it pulls them, rebuilds, checks that the site answers, and posts the result on the commit on GitHub. Otherwise it does nothing. The server pulls rather than GitHub pushing to the server, so no SSH port has to be open. Only `main` deploys: pushing to `feat/pipeline` alone changes nothing on the server.

Prerequisite: `~/kurious` is a git checkout of `britoddd/kurious-person` on `main` with no edited tracked files (`git remote -v && git status -sb`). If the repository is ever made private, the server needs a read-only GitHub deploy key for `git fetch`.

1. **Optional: a token for the deploy status on GitHub.** Without it, everything else still works and the result is only in the log.
   - On GitHub: Settings → Developer settings → Personal access tokens → **Fine-grained tokens** → Generate new token. Repository access: **Only select repositories** → `kurious-person`. Permissions → Repository → **Commit statuses: Read and write**, nothing else. Expiration: e.g. 90 days.
   - On the server, store it in a file only root can read. Typing it into nano keeps it out of the shell history:

     ```bash
     sudo install -m 600 /dev/null /etc/kurious-github-auth
     sudo nano /etc/kurious-github-auth     # one line: Authorization: Bearer github_pat_...   (Ctrl+O, Enter, Ctrl+X)
     sudo ls -l /etc/kurious-github-auth    # -rw------- 1 root root
     sudo curl -s -o /dev/null -w "%{http_code}\n" -H @/etc/kurious-github-auth https://api.github.com/repos/britoddd/kurious-person   # 200
     ```

     A `401` means the line is malformed: check the spaces in `Authorization: Bearer <token>`. curl reads the header from the file (`-H @file`), so the token never shows up in `ps`.

2. **Create the script.** Paste the whole block, as your normal user (not in `sudo -i`): the `sed` line fills in your `$HOME`. Pasting only writes the file; nothing is pulled or built yet.

   ```bash
   sudo tee /usr/local/bin/kurious-update >/dev/null <<'EOF'
   #!/bin/sh
   # Pull main from GitHub; rebuild and restart Kurious only when something new landed; report the result on the commit.
   DIR=/home/YOU/kurious
   REPO=britoddd/kurious-person
   PORT=7861
   AUTH=/etc/kurious-github-auth
   PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
   set -e
   cd "$DIR"
   OWNER=$(stat -c %U .)
   g() { runuser -u "$OWNER" -- git "$@"; }
   status() {  # pending|success|failure + description; skipped without the token, never stops the deploy
     [ -r "$AUTH" ] || return 0
     curl -fsS -o /dev/null -X POST -H @"$AUTH" -H "Accept: application/vnd.github+json" \
       "https://api.github.com/repos/$REPO/statuses/$SHA" \
       -d "{\"state\":\"$1\",\"context\":\"deploy/home-server\",\"description\":\"$2\"}" || true
   }
   g fetch -q origin main
   SHA=$(g rev-parse origin/main)
   [ "$(g rev-parse HEAD)" = "$SHA" ] && exit 0
   echo "$(date '+%F %T') updating to $(g log -1 --format='%h %s' "$SHA")"
   status pending "Deploying to the home server"
   trap 'status failure "Deploy failed: see /var/log/kurious-update.log"' EXIT
   g merge -q --ff-only "$SHA"
   docker compose up -d --build
   i=0; until curl -fsI -o /dev/null "http://127.0.0.1:$PORT/"; do  # up to 2 min for the app to answer
     i=$((i+1)); [ "$i" -lt 30 ] || exit 1; sleep 4
   done
   trap - EXIT
   status success "Live on the home server"
   docker image prune -f >/dev/null
   EOF
   sudo sed -i "s|^DIR=.*|DIR=$HOME/kurious|" /usr/local/bin/kurious-update
   sudo chmod 755 /usr/local/bin/kurious-update
   sudo grep '^DIR=' /usr/local/bin/kurious-update                    # DIR=/home/<you>/kurious
   sudo sh -n /usr/local/bin/kurious-update && echo "syntax ok"
   ```

   If `KURIOUS_PORT` in `.env` is not 7861, change `PORT=` to match.

3. **Run it once by hand:** `sudo /usr/local/bin/kurious-update; echo "exit $?"`. Already up to date → no output and `exit 0`.

4. **Schedule it** with `sudo crontab -e` and add:

   ```
   */5 * * * * flock -n /run/kurious-update.lock /usr/local/bin/kurious-update >> /var/log/kurious-update.log 2>&1
   ```

   Replacing the script later (step 2 again) needs no change here: cron runs whatever is in the file.

The status on GitHub:

- It appears as `deploy/home-server` next to the commit (repository page, commit list, pull requests): 🟡 pending while it builds, ✓ once the site answers on `PORT`, ✗ when the merge, build or start failed.
- It only appears for a commit the script deploys. A commit that was already live before the token was set up shows nothing until the next push to `main`. To test without a real change: `git commit --allow-empty -m "Test deploy status" && git push`.
- ✓ means the code merged, the image built and the page answers. It does not prove that the models loaded or that a search works: check `sudo docker compose logs kurious` for `[voices ready: 8]`.
- A failed deploy is retried every 5 minutes and posts ✗ again each time until it is fixed.
- Test the token by hand (puts a ✓ on the commit the server runs):

  ```bash
  SHA=$(git -C ~/kurious rev-parse HEAD)
  sudo curl -sS -X POST -H @/etc/kurious-github-auth -H "Accept: application/vnd.github+json" \
    "https://api.github.com/repos/britoddd/kurious-person/statuses/$SHA" \
    -d '{"state":"success","context":"deploy/home-server","description":"Manual test"}' | head -c 300; echo
  ```

  A `403` ("Resource not accessible by personal access token") means the token lacks **Commit statuses: Read and write**; a `404` means it is not scoped to `kurious-person`.
- The token expired or was revoked: create a new one and redo step 1. Turn the status off: `sudo rm /etc/kurious-github-auth`. Deploys keep working either way.

How it behaves:

- Git runs as the owner of `~/kurious`, so the repository files never become root-owned. Docker runs as root.
- `--ff-only` refuses to merge if tracked files were edited on the server. The site keeps running the old version, and the reason is written to the log. Fix it with `git status`, then `git checkout -- <file>` or `git stash`.
- `flock` skips a run while the previous build is still going.
- `docker image prune` deletes the old image that each rebuild leaves behind, so the disk does not fill up.
- Check what happened: `sudo tail /var/log/kurious-update.log`.
- Turn it off: delete or comment out the line in `sudo crontab -e`.

### Common changes

| Change | Do this |
|---|---|
| Host port | Pick a free port, set `KURIOUS_PORT=<port>` in `.env`, `sudo docker compose up -d`, then change the tunnel route's URL to `localhost:<port>` |
| Domain / subdomain | Edit the public hostname in the tunnel (it updates DNS), keep it above the wildcard; nothing changes in the app |
| LLM model | Add the variable to `compose.yaml` (§5), set it in `.env`, `sudo docker compose up -d` |
| CPU threads | `TORCH_THREADS` / `TTS_THREADS`: add to `compose.yaml` like the LLM model; keep `TTS_THREADS` ≤ the server's free cores |
| Voices or Vosk model | Edit `tts.py` / `asr.py` and the `Dockerfile` (§3), commit, push, `git pull && sudo docker compose up -d --build` |
| Trigger words (`search`, `clear`) | `TRIGGER, RESET` in `asr.py`; also the voice guide text in `web/Kurious.dc.html` |
| Always Listen: when an utterance ends | Real silence ends it after 0.5–2 s (Vosk endpoint rules in `vosk-model-en-us-0.22-lgraph/conf/model.conf`). Noise never counts as silence, so `END_AFTER_S = 4.0` in `asr.py` ends it 4 s after the last new word. Push-to-talk always ends on key release. |

---

## 9. Conflicts with other services: checklist

| Risk | Check | Fix |
|---|---|---|
| Port already taken (7860 is) | `sudo ss -ltnp \| grep :<port>` | Use another `KURIOUS_PORT`; update the tunnel route |
| Wildcard route catches the hostname | `curl -sI https://kurious.britod.my.id` shows `200` and another app's page | Move the kurious route above `*.britod.my.id` |
| Another app reachable on the same host port from the LAN | Ours binds `127.0.0.1` only | Keep the `127.0.0.1:` prefix in `compose.yaml` |
| Two compose projects with the same folder name | Container names `<folder>-<service>-1` collide | Keep the app in its own folder (`~/kurious`) |
| RAM pressure (container killed, `Exited (137)`) | `free -h`, `sudo dmesg -T \| grep -i oom` | Free RAM or add swap; the app needs ~1.8 GB |
| CPU contention (slow speech, slow answers) | `sudo docker stats` | Lower other services' load, or `TTS_THREADS`/`TORCH_THREADS` |
| Log folder owned by root | `PermissionError` in the log | `sudo chown 1000:1000 logs` |

---

## 10. Troubleshooting

| Symptom | Cause |
|---|---|
| 502 / Bad gateway | Route URL is not `localhost:7861` (HTTP, not HTTPS), or the app is still starting |
| Another site's page | Wildcard route above ours (§9) |
| 404 from the tunnel | Rule below the catch-all, or the hostname doesn't match |
| DNS error | No `kurious` CNAME to this tunnel's id |
| Page shows "demo mode" | The WebSocket did not connect: check the container log, then click "demo mode" to retry |
| "Search failed: …" message | The container can't reach Wikipedia (DNS, firewall, outbound HTTPS); the message says why |
| The mic is never requested | Not on HTTPS (or localhost) |
| Nothing is recognised, or only "the" in `logs/asr.csv` | Wrong or muted microphone in the browser; `peak_dbfs` in `logs/asr.csv` below about −40 |
| Answers fail with a rate-limit error | Groq daily quota used up on both models and no backup key; resets gradually over the day. Check with `python llm.py --check` |
| Container keeps restarting | `sudo docker compose logs --tail 40 kurious` shows the traceback |

## 11. Without the tunnel

Any machine with Docker: `docker build -t kurious .` then `docker run --rm -p 7860:7860 -e GROQ_API_KEY=<key> kurious`, open http://localhost:7860.

Hugging Face Docker Spaces were the first plan; they now need a paid PRO account, so the app moved to the home server. The `Dockerfile` still works there unchanged.
