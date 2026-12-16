# Deploying Kurious on a home server with Cloudflare Tunnel

The server runs two containers from [compose.yaml](../compose.yaml): `kurious` (the app, built from the repo's `Dockerfile`, with the Vosk model, MiniLM and the Piper voices baked into the image) and `tunnel` (Cloudflare's `cloudflared`). The tunnel makes an outbound connection to Cloudflare, so no router port is opened, and visitors get an HTTPS address, which browsers require for the microphone.

Hugging Face Docker Spaces are no longer an option on a free account: Docker Spaces now need a PRO subscription even on the free CPU hardware.

## 0. What you need

- A Linux machine (x86-64; ARM is untested) with Docker Engine and the compose plugin (`docker compose version` works).
- At least 2 vCPU, 4 GB RAM (the app uses about 1.8 GB once warm) and 10 GB free disk (the image is 3.7 GB).
- A Cloudflare account with a domain on it, for a fixed address like `https://kurious.example.com`. No domain? See step 7.
- The Groq API key.

## 1. Copy the code to the server

On the laptop, from the repo root (only committed files go in; `.env` stays behind):

```bash
git archive --format=tar.gz -o kurious.tgz feat/pipeline
scp kurious.tgz <user>@<server>:~
```

On the server:

```bash
mkdir -p ~/kurious && tar xzf ~/kurious.tgz -C ~/kurious && cd ~/kurious
```

## 2. Create the tunnel (Cloudflare dashboard, once)

1. Cloudflare dashboard → **Zero Trust** → **Networks → Tunnels** → **Create a tunnel** → type **Cloudflared** → name it `kurious`.
2. On the install step, pick **Docker** and copy only the token: the long string after `--token`. You don't need to run the command shown; compose does that.
3. **Public hostname**: subdomain `kurious`, your domain, service type **HTTP**, URL **`kurious:7860`**. That is the compose service name, not `localhost`: inside the tunnel container, `localhost` is the tunnel itself.

## 3. Secrets and the log folder (on the server)

```bash
cat > .env <<'EOF'
GROQ_API_KEY=<your Groq key>
TUNNEL_TOKEN=<the tunnel token>
EOF
chmod 600 .env
mkdir -p logs && sudo chown 1000:1000 logs   # the app runs as uid 1000 and writes its CSV logs here
```

`.env` is read by `docker compose` on the server only; it is gitignored and never part of the image. Each container gets only its own secret.

## 4. Build and start

```bash
docker compose up -d --build        # first build: about 10–15 minutes
docker compose logs -f kurious      # wait for [vosk ready] and [frontend ready]; Ctrl+C to stop following
```

Check on the server: `curl -I http://127.0.0.1:7860/` answers `302`. Then open `https://kurious.<your-domain>` on any device.

Both containers restart by themselves after a crash or a reboot (`restart: unless-stopped`), as long as Docker starts at boot (`sudo systemctl enable docker`).

## 5. Update to new code

Repeat step 1 (extract over the old folder; `.env` and `logs/` stay), then:

```bash
docker compose up -d --build
```

## 6. Keep strangers off the Groq quota (recommended)

The free Groq key allows 100 requests a day per model, and anyone with the URL can use them. In Zero Trust → **Access → Applications** → **Add an application** → **Self-hosted**, add the same hostname, and allow the team's emails with the **One-time PIN** login. Visitors then confirm their email once before the page loads.

## 7. No domain: quick tunnel

Replace the tunnel's `command` in `compose.yaml` with:

```yaml
    command: tunnel --no-autoupdate --url http://kurious:7860
```

and set `TUNNEL_TOKEN=unused` in `.env`. After `docker compose up -d`, find the address with `docker compose logs tunnel | grep trycloudflare`. It changes every time the tunnel restarts, and it has no Access protection.

## Troubleshooting

| Symptom | Cause |
|---|---|
| 502 / Bad gateway on the URL | The public hostname's service is not `http://kurious:7860`, or the app is still starting (`docker compose logs kurious`). |
| The page shows "demo mode" | The WebSocket did not connect: check `docker compose logs kurious`, then click "demo mode" to retry. |
| The browser never asks for the mic | Use the `https://` address; plain `http://` to the server's LAN IP is not a secure origin. |
| `PermissionError` on `logs/` | Run the `chown` in step 3. |
| Answers fail with a rate-limit error | Groq daily quota used up; it resets the next day (the fallback model has its own quota). |

## Run it without the tunnel

On any machine with Docker: `docker build -t kurious .` then `docker run --rm -p 7860:7860 -e GROQ_API_KEY=<key> kurious`, and open http://localhost:7860 (localhost counts as secure, so the mic works). Without Docker: `py -3.13 asr.py`, see the README.
