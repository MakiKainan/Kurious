# Deploying Kurious to a Hugging Face Space

The free CPU Space (2 vCPU, 16 GB RAM) builds the repo's `Dockerfile`. The image already holds the Vosk model, the MiniLM reranker and the Piper voices, so nothing is downloaded at runtime. The only secret is `GROQ_API_KEY`.

## 1. Create the Space (once)

1. Sign in at https://huggingface.co (or create a free account).
2. **New Space** (https://huggingface.co/new-space): pick a name, licence optional, **SDK: Docker**, template **Blank**, hardware **CPU basic (free)**, visibility Public or Private.
3. Space page → **Settings → Variables and secrets → New secret**: name `GROQ_API_KEY`, value = the team's Groq key. Secrets reach the container as environment variables and are never shown to visitors (NFR-6). Do not put the key in the repo or the Dockerfile.

## 2. README front matter

A Space reads its config from YAML at the very top of `README.md`. Add this block as the first lines (keep the rest of the README below it):

```yaml
---
title: Kurious
emoji: 🎙️
colorFrom: indigo
colorTo: purple
sdk: docker
app_port: 7860
pinned: false
---
```

`app_port: 7860` must match the port in the Dockerfile's `CMD`.

## 3. Push the code

Create an access token with **write** role at https://huggingface.co/settings/tokens. Git asks for a username (your HF username) and a password (paste the token).

```bash
git remote add space https://huggingface.co/spaces/<hf-user>/<space-name>
git push space feat/pipeline:main      # the Space builds from its main branch
```

Later deploys are the same `git push space <branch>:main`. Add `--force` only the first time if the Space was created with its own initial commit you don't need.

The Space repo rejects files over 10 MB unless they go through Git LFS. The Vosk model, zip, `cache.db` and `logs/` are gitignored, so nothing large should be pushed; if the push is refused, check `git ls-files` for a big file.

## 4. Build and logs

- The Space page shows **Building**, then **Running**. The first build takes about **10–15 minutes** (pip install of torch and friends, then ~130 MB Vosk model, ~90 MB MiniLM, Piper voices). Rebuilds after a code-only change are faster because the dependency and model layers are cached, but HF does not always keep the cache.
- **Logs** button at the top of the Space page (tabs **Build** and **Container**). The container log shows `[vosk ready]` and `[reranker ready]` when the app can take requests.
- Build fails? The Build tab shows the failing `RUN` step.

## 5. Using it

- Open `https://<hf-user>-<space-name>.hf.space` (or the Space page, which embeds it). Spaces serve HTTPS, which browsers require for microphone access. The page switches its WebSocket to `wss://` on HTTPS by itself.
- **Cold start:** a free Space sleeps after a period without visitors (about 48 h). The next visit wakes it; loading takes about a minute (container start, Vosk and MiniLM loading). Open the Space a few minutes before a demo.
- Files written at runtime (`logs/`, `cache.db`) live in the container and are lost on every restart or rebuild. Download what you need for the report from a local run, or before redeploying.

## 6. Run the same image locally

Needs Docker Desktop.

```bash
docker build -t kurious .
docker run --rm -p 7860:7860 -e GROQ_API_KEY=<your key> kurious
```

Then open http://localhost:7860 (localhost counts as secure, so the mic works over plain HTTP). Or `--env-file .env` instead of `-e`.
