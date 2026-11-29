# STLVIEWER

A Discord bot that turns 3D model files into animated turntable previews.

Drop an **STL**, **3MF**, **STEP** (or OBJ, PLY, GLB, IGES, …) into any channel
and the bot replies with a spinning GIF of the part, plus its size and triangle
count. No commands needed, no GPU required.

```
user  ──▶  bracket.step   (2.4 MB)
bot   ◀──  bracket.gif    (1.1 MB)   60 × 40 × 25 mm · 18 402 triangles
```

## Features

- **Zero friction** — watches every channel of the server and reacts to attachments
- **Real CAD support** — STEP, STP, IGES and BREP are tessellated with OpenCASCADE
- **CPU only** — a small NumPy + Pillow rasteriser, so it runs on a cheap VPS
- **Fast** — a typical part renders in 1–3 s and is cached by file hash afterwards
- **Safe with big files** — decimates dense meshes, caps CPU and memory
- **Self-hosted** — one `docker compose up -d`, no external services

## Supported formats

| Family | Extensions | Notes |
| --- | --- | --- |
| 3D printing | `stl`, `3mf` | binary and ASCII |
| CAD | `step`, `stp`, `iges`, `igs`, `brep` | converted through OpenCASCADE |
| Mesh | `obj`, `ply`, `glb`, `gltf`, `off`, `dae` | glTF needs embedded buffers |

Dimensions are reported in millimetres, the unit all of these formats assume by
convention.

---

# Install on a VPS (Debian 13 + Docker)

The whole installation takes about 10 minutes. You need:

- a VPS with **Debian 13 (trixie)**, at least 1 vCPU / 1 GB RAM / 2 GB disk
- **root** or `sudo` access over SSH
- a Discord account with *Manage Server* permission on the server where the bot
  should run

No ports have to be opened: the bot connects out to Discord, nothing connects in.

## Step 1 — Connect to the server

From your own computer:

```bash
ssh root@YOUR_SERVER_IP
```

If you log in as a normal user, prefix every `docker` command below with `sudo`.

Update the system first:

```bash
apt update && apt upgrade -y
```

## Step 2 — Install Docker

```bash
curl -fsSL https://get.docker.com | sh
systemctl enable --now docker
```

Check both parts are there:

```bash
docker --version          # Docker version 2x.x.x
docker compose version    # Docker Compose version v2.x.x
```

> Optional: run Docker without `sudo` for your user, then log out and back in.
>
> ```bash
> usermod -aG docker $USER
> ```

## Step 3 — Create the Discord application

1. Open <https://discord.com/developers/applications> and click **New Application**.
2. Name it **STLVIEWER** — this is the name members will see.
3. Go to **Bot** → **Reset Token** → **Copy**. This is your `DISCORD_TOKEN`;
   treat it like a password, it is shown only once.
4. Still on **Bot**, scroll to *Privileged Gateway Intents* and enable
   **Message Content Intent**. Without it Discord sends no attachment data and
   the bot will never react to a file.
5. Note the **Application ID** from the *General Information* page — you need it
   in Step 7.

## Step 4 — Download the bot

```bash
apt install -y git
git clone https://github.com/HeiderakCZ/3d-preview-bot.git
cd 3d-preview-bot
```

## Step 5 — Configure it

```bash
cp .env.example .env
nano .env
```

The only mandatory line is the token:

```dotenv
DISCORD_TOKEN=your-token-from-step-3
```

Everything else has a working default. Optional but useful:

```dotenv
GUILD_IDS=123456789012345678      # only serve this server (comma separated)
MAX_CONCURRENT=1                  # parallel renders, keep 1 on a small VPS
RENDER_SIZE=512                   # frame size in pixels
```

Save with `Ctrl+O`, `Enter`, then exit with `Ctrl+X`.

> The `.env` file contains a secret. It is already listed in `.gitignore`, never
> commit or share it.

## Step 6 — Start the bot

```bash
docker compose up -d --build
```

The first build downloads Python and the dependencies, so it takes a few
minutes. Watch the log until it reports a successful login:

```bash
docker compose logs -f
```

```
stlviewer  | 2026-11-29 12:00:03 INFO     stlviewer: starting STLVIEWER (size=512px, frames=32, workers=2)
stlviewer  | 2026-11-29 12:00:05 INFO     stlviewer.bot: logged in as STLVIEWER#4821 (123456789012345678)
stlviewer  | 2026-11-29 12:00:05 INFO     stlviewer.bot: synced commands to My Server
```

Press `Ctrl+C` to stop following the log — the bot keeps running in the
background. It is configured with `restart: unless-stopped`, so it also comes
back after a reboot or a crash.

## Step 7 — Invite the bot to your server

Replace `YOUR_CLIENT_ID` with the Application ID from Step 3 and open the link
in a browser:

```
https://discord.com/oauth2/authorize?client_id=YOUR_CLIENT_ID&permissions=116800&scope=bot%20applications.commands
```

Pick your server, confirm the permissions (*Send Messages*, *Embed Links*,
*Attach Files*, *Add Reactions*, *Read Message History*) and authorize.

## Step 8 — Test it

1. In any channel of that server, drag an **STL**, **3MF** or **STEP** file into
   the message box and send it.
2. The bot adds ⏳ to your message, then ✅, and replies with the spinning
   preview.
3. Type `/preview` to see the slash command, or right-click any message with a
   model → **Apps → Preview 3D model**.

If nothing happens, see [Troubleshooting](#troubleshooting).

## Step 9 — Update later

```bash
cd 3d-preview-bot
git pull
docker compose up -d --build
```

The cache lives in a Docker volume and survives updates.

## Step 10 — Maintenance commands

```bash
docker compose ps                  # is it running?
docker compose logs -f --tail=100  # last 100 log lines, live
docker compose restart             # restart
docker compose down                # stop and remove the container
docker compose up -d               # start again
docker stats stlviewer             # CPU / RAM usage
```

To wipe the preview cache as well:

```bash
docker compose down -v
```

---

## Commands

| Command | What it does |
| --- | --- |
| `/preview file:<attachment>` | Render a model on demand |
| `/about` | Formats, limits and version |
| `/ping` | Latency check |
| Right-click a message → **Apps → Preview 3D model** | Render a file posted earlier |

Automatic previews are the main path: the bot reacts with ⏳ while it works,
then ✅ (or ❌ with a short reason) and posts the GIF.

## Configuration

Everything lives in `.env`; every value has a working default except the token.

| Variable | Default | Description |
| --- | --- | --- |
| `DISCORD_TOKEN` | – | **Required.** Bot token |
| `GUILD_IDS` | empty | Comma separated server IDs; empty = all servers |
| `ALLOWED_EXTENSIONS` | see `.env.example` | File types that trigger a preview |
| `MAX_FILE_MB` | `25` | Ignore bigger files (Discord's own bot download cap) |
| `MAX_CONCURRENT` | `1` | Parallel renders; raise only together with `mem_limit` |
| `MAX_WORKER_MB` | `1536` | Address space per render worker; heavier models fail cleanly |
| `RENDER_SIZE` | `512` | Frame size in pixels |
| `RENDER_FRAMES` | `32` | Frames per turn |
| `RENDER_FRAME_MS` | `52` | Delay per frame |
| `RENDER_SUPERSAMPLE` | `2` | Anti-aliasing factor |
| `RENDER_TILT` | `18` | Camera tilt in degrees |
| `RENDER_BACKGROUND` | `#1e1f22` | Background colour |
| `RENDER_MODEL_COLOUR` | `#d7dce3` | Model colour |
| `RENDER_COLOURS` | `256` | GIF palette size |
| `MAX_FACES` | `60000` | Triangle budget after decimation |
| `CACHE_DIR` | `/data/cache` | Where rendered GIFs are stored |
| `CACHE_MAX_MB` | `2048` | Cache budget, oldest entries go first |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |

A 512 px / 32 frame preview is roughly 0.8–1.5 MB, comfortably inside Discord's
upload limit.

## How it works

```
attachment ──▶ sha256 ──▶ cache hit? ──▶ reply
                  │
                  └──▶ worker process
                         load      one pipeline per file family
                         clean     merge the vertex soup, drop degenerate faces
                         decimate  quadric, with a clustering fallback
                         render    orthographic turntable, flat shading
                         quantise  animated GIF
```

### Pipelines

Every family gets the reader that suits it instead of one generic path:

| Pipeline | Formats | How it reads |
| --- | --- | --- |
| `stl` | `stl` | Binary layout parsed with `np.frombuffer`, ASCII falls back to trimesh |
| `3mf` | `3mf` | Chunked byte regexes straight out of the zip, `lxml` fallback |
| `cad` | `step`, `stp`, `iges`, `igs`, `brep` | OpenCASCADE via cascadio, converted to glTF |
| `mesh` | `obj`, `ply`, `off`, `glb`, `gltf`, `dae` | trimesh |

The 3MF reader is the interesting one. A 12 MB package can expand to well over
100 MB of XML, and a generic XML API costs one Python object per element. The
fast path scans 1 MiB chunks with compiled byte regexes, converts whole runs of
numbers with NumPy into float32/uint32 buffers, and only falls back to `lxml`
when the file uses syntax it does not recognise.

Measured on 82k triangles (`scripts/bench_3mf.py`):

| | time | peak memory |
| --- | --- | --- |
| generic loader (trimesh) | 0.41 s | +118 MB |
| 3MF pipeline | 0.24 s | +26 MB |

A 1M triangle package loads in 2.9 s with 71 MB peak and is clustered down to
300k triangles before it ever reaches the renderer.

A full 32 frame preview at 512 px takes **about 3 s of one core**:

| input | before | now |
| --- | --- | --- |
| 60k triangle STL | 4.5 s | **3.1 s** |
| 60k triangle 3MF | 4.7 s | **3.0 s** |

Most of that is the 60,000 polygons per frame that PIL has to fill. The frame
is drawn at 2x and reduced with an exact 2:1 box filter, sub-pixel triangles
are skipped, and the GIF palette is applied without error diffusion (256
colours, ~40 % smaller files than dithered 96).

Rendering runs in a `ProcessPoolExecutor` with a per-worker memory cap, so a
heavy model fails with a readable message instead of taking the pool down.
Every job is bounded by `MAX_FACES`, `MAX_CONCURRENT` and a 5 minute timeout.

The renderer is deliberately boring: NumPy projects the triangles, a two-light
Lambert model shades them, Pillow paints them back to front. No EGL, no OSMesa,
no Xvfb — the image stays small and works on any VPS, ARM included.

## Running without Docker

```bash
python -m venv .venv
. .venv/bin/activate
pip install .
cp .env.example .env      # fill in DISCORD_TOKEN
set -a && . ./.env && set +a
python -m stlviewer
```

Render a file locally, without Discord, to check how it looks:

```bash
stlviewer-render part.step -o part.gif --size 640 --frames 48
```

## Development

```bash
pip install -e ".[dev]"
pytest
ruff check .
```

## Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| Bot is online but never reacts to files | **Message Content Intent** is off in the developer portal |
| `PrivilegedIntentsRequired` in the log | Same intent — enable it, then `docker compose restart` |
| `docker: command not found` | Docker is not installed, or you need `sudo` / a new SSH session after `usermod` |
| Build fails with `Killed` / `exit code 137` | Not enough RAM (1 GB is tight). Add swap: `fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile` |
| `CAD support needs the 'cascadio' package` | The wheel is missing for your platform: `pip install cascadio` |
| Nothing happens for a 30 MB file | Discord's bot download cap is 25 MB; `MAX_FILE_MB` cannot go above it |
| Previews look blocky | `fast-simplification` missing (clustering fallback) — raise `MAX_FACES` |
| Slash commands are missing | Re-invite the bot with the `applications.commands` scope |
| `Invalid token` on start | The token in `.env` was copied with a line break or is from another application |

## License

MIT — see [LICENSE](LICENSE).
