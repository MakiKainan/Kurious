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

The Space repo rejects binary files that are not stored with Git LFS/Xet, and our history has one (`superfront end/.thumbnail`, an editor preview the app never loads). So push a one-commit snapshot of the current branch without it instead of the history. Run this from the repo root with a clean working tree (it works in Git Bash and PowerShell):

```bash
git remote add space https://huggingface.co/spaces/<hf-user>/<space-name>   # once
git rm -q --cached "superfront end/.thumbnail"
git push --force space "$(git commit-tree $(git write-tree) -m 'Deploy Kurious'):refs/heads/main"
git reset -q
```

`git rm --cached` only takes the file out of the index, `commit-tree` builds a commit with no parents from it, and `git reset` puts the index back; your branch and files are not changed. `--force` replaces whatever is on the Space (its initial commit, or the previous deploy). Repeat the same four lines (minus `remote add`) to redeploy.

The Vosk model, zip, `.env`, `cache.db` and `logs/` are gitignored, so they are never pushed; the models are downloaded during the build.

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
