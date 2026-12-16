# Deploying Kurious on a home server (Debian) behind an existing Cloudflare Tunnel

[compose.yaml](../compose.yaml) runs one container, built from the repo's `Dockerfile` with the Vosk model, MiniLM and the Piper voices baked in. It listens on `127.0.0.1:7860` of the server only. The server's existing Cloudflare Tunnel gets one more route, `kurious.<your-domain>` → `http://localhost:7860`, so visitors get HTTPS (which browsers require for the mic) and no router port is opened. WebSockets pass through the tunnel with no extra settings.

Hugging Face Docker Spaces are not an option on a free account: they now need a PRO subscription even on the free CPU hardware.

## 0. What you need

- Debian (x86-64; ARM is untested) with Docker Engine and the compose plugin: `sudo docker compose version` must work. If it doesn't, install Docker from Docker's own apt repository (https://docs.docker.com/engine/install/debian/), which includes `docker-compose-plugin`.
- At least 2 vCPU, 4 GB RAM (the app uses about 1.8 GB once warm) and 10 GB free disk (the image is 3.7 GB).
- The cloudflared tunnel already running on the server, with a domain on Cloudflare.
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
printf 'GROQ_API_KEY=<your Groq key>\n' > .env && chmod 600 .env
mkdir -p logs && sudo chown 1000:1000 logs     # the app runs as uid 1000 and writes its CSV logs here
```

Port 7860 already taken on the server? Pick a free one (`ss -ltn | grep :7861` prints nothing if 7861 is free) and add it to `.env`:

```bash
echo 'KURIOUS_PORT=7861' >> .env
```

That changes only the server side; the app inside the container stays on 7860. Wherever this guide says `7860` for `localhost` (the `curl` check and the tunnel route), use your port instead. The `http://kurious:7860` address in 3c stays 7860, because it talks to the container directly.

## 2. Build and start

```bash
sudo docker compose up -d --build        # first build: about 10–15 minutes
sudo docker compose logs -f kurious      # wait for [vosk ready] and [frontend ready]; Ctrl+C to stop following
curl -I http://127.0.0.1:7860/      # expect 302
```

The container restarts by itself after a crash or a reboot (`restart: unless-stopped`), as long as Docker starts at boot (`sudo systemctl enable docker`).

## 3. Add the route to the existing tunnel

First find out how the tunnel is managed:

```bash
systemctl cat cloudflared | grep ExecStart
```

- `... run --token ...` → **managed in the dashboard**: follow 3a.
- `... --config /etc/cloudflared/config.yml ...` (or no token) → **managed by a config file**: follow 3b.
- No such service, but a cloudflared **container** → see 3c.

### 3a. Dashboard-managed tunnel

Cloudflare dashboard → **Zero Trust** → **Networks → Tunnels** → your tunnel → **Configure** (or Edit) → **Public Hostname(s)** → **Add a public hostname**:

| Field | Value |
|---|---|
| Subdomain | `kurious` |
| Domain | your domain |
| Path | empty |
| Service type | `HTTP` |
| URL | `localhost:7860` |

Save. Cloudflare creates the DNS record and pushes the route to the running cloudflared; nothing to restart.

### 3b. Config-file tunnel

Edit the config (`/etc/cloudflared/config.yml` for the system service). Add the new rule **above** the final catch-all rule; rules are matched top to bottom:

```yaml
ingress:
  # ... your existing rules ...
  - hostname: kurious.<your-domain>
    service: http://localhost:7860
  - service: http_status:404          # the catch-all stays last
```

Then:

```bash
sudo cloudflared tunnel --config /etc/cloudflared/config.yml ingress validate
sudo cloudflared tunnel --config /etc/cloudflared/config.yml ingress rule https://kurious.<your-domain>   # shows which rule matches
cloudflared tunnel route dns <tunnel-name-or-id> kurious.<your-domain>                                     # creates the DNS record
sudo systemctl restart cloudflared
```

`tunnel route dns` needs the account login (`~/.cloudflared/cert.pem`, from `cloudflared tunnel login`). Without it, add the DNS record in the dashboard instead: **CNAME** `kurious` → `<tunnel-id>.cfargotunnel.com`, proxied.

### 3c. cloudflared runs in a container

Inside that container `localhost` is the container itself. Join it to the app's network and point the route at the service name instead:

```bash
sudo docker network connect kurious_default <cloudflared-container-name>
```

and use `http://kurious:7860` as the service URL in 3a or 3b. Reconnect after recreating the cloudflared container (or add the network to its own compose file).

## 4. Check

Open `https://kurious.<your-domain>` on any device; the browser asks for the mic. The status at the top right should say **Connected**.

## 5. Update to new code

Repeat the copy and extract from step 1 (`.env` and `logs/` stay), then `sudo docker compose up -d --build`.

## 6. Keep strangers off the Groq quota (recommended)

The free Groq key allows 100 requests a day per model, and anyone with the URL can use them. In Zero Trust → **Access → Applications** → **Add an application** → **Self-hosted**, add `kurious.<your-domain>` and allow the team's emails with the **One-time PIN** login.

## Troubleshooting

| Symptom | Cause |
|---|---|
| 502 / Bad gateway | The route's service is not `http://localhost:7860` (or `http://kurious:7860` for 3c), or the app is still starting: `sudo docker compose logs kurious`. |
| 404 from the tunnel | The new rule is below the catch-all, or the hostname in the rule doesn't match. |
| Another site's page instead of Kurious | A wildcard route (`*.<your-domain>`) is listed above the kurious route; routes match top to bottom. Drag kurious above it in the dashboard (or move it up in `config.yml`). Check: `curl -sI https://kurious.<your-domain>` must answer `302` with `location: /Kurious.dc.html`. |
| DNS error / site can't be reached | No DNS record for `kurious.<your-domain>`: see 3b. |
| The page shows "demo mode" | The WebSocket did not connect: check `sudo docker compose logs kurious`, then click "demo mode" to retry. |
| `PermissionError` on `logs/` | Run the `chown` in step 1. |
| Answers fail with a rate-limit error | Groq daily quota used up; it resets the next day (the fallback model has its own quota). |

## Run it without the tunnel

On any machine with Docker: `docker build -t kurious .` then `docker run --rm -p 7860:7860 -e GROQ_API_KEY=<key> kurious`, and open http://localhost:7860 (localhost counts as secure, so the mic works). Without Docker: `py -3.13 asr.py`, see the README.
