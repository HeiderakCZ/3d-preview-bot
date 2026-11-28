# STLVIEWER

A Discord bot that turns 3D model files into animated turntable previews.

Drop an **STL**, **3MF**, **STEP** (or OBJ, PLY, GLB, IGES, …) into any channel
and the bot replies with a spinning GIF of the part, plus its size and triangle
count. No commands needed, no GPU required.

```
user  ──▶  bracket.step  (2.4 MB)
bot   ◀──  bracket.gif   (1.1 MB)  60 × 40 × 25 mm · 18 402 triangles
```

## Features

- **Zero-friction**: watches every channel of the server, reacts to attachments
- **Real CAD support**: STEP, STP, IGES and BREP are tessellated with OpenCASCADE
- **CPU only**: a small NumPy + Pillow rasteriser, so it runs on a €3 VPS
- **Fast**: typical part renders in 1–3 s, cached by file hash afterwards
- **Safe with big files**: decimates dense meshes and caps memory/CPU
- **Self-hosted**: one `docker compose up -d`, no external services

## Supported formats

| Family | Extensions | Notes |
| --- | --- | --- |
| 3D printing | `stl`, `3mf` | binary and ASCII |
| CAD | `step`, `stp`, `iges`, `igs`, `brep` | converted via OpenCASCADE |
| Mesh | `obj`, `ply`, `glb`, `gltf`, `off`, `dae` | glTF needs embedded buffers |

Dimensions are reported in millimetres, the unit every one of these formats
assumes by convention.

## Quick start

Requirements: a Linux server with Docker and Docker Compose, and a Discord
application (2 minutes to create, see below).

```bash
git clone https://github.com/HeiderakCZ/3d-preview-bot.git
cd 3d-preview-bot

cp .env.example .env
nano .env                     # paste DISCORD_TOKEN=...

docker compose up -d --build
docker compose logs -f        # "logged in as STLVIEWER#1234"
```

Invite the bot to your server and drop a model into any channel.

### 1. Create the Discord application

1. Open <https://discord.com/developers/applications> → **New Application**
2. Name it **STLVIEWER** (this is the name users see)
3. **Bot** tab → **Reset Token** → copy the token into `.env`
4. **Bot** tab → *Privileged Gateway Intents* → enable **Message Content Intent**
   (without it Discord sends no attachment data at all)
5. **OAuth2 → URL Generator**: scopes `bot` and `applications.commands`,
   permissions *Send Messages*, *Embed Links*, *Attach Files*, *Add Reactions*,
   *Read Message History*

Or just open this link with your client ID filled in:

```
https://discord.com/oauth2/authorize?client_id=YOUR_CLIENT_ID&permissions=116800&scope=bot%20applications.commands
```

## Commands

| Command | What it does |
| --- | --- |
| `/preview file:<attachment>` | Render a model on demand |
| `/about` | Formats, limits and version |
| `/ping` | Latency check |
| Right click a message → **Apps → Preview 3D model** | Render a file posted earlier |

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
| `MAX_CONCURRENT` | `2` | Parallel renders; one per vCPU is plenty |
| `RENDER_SIZE` | `512` | Frame size in pixels |
| `RENDER_FRAMES` | `32` | Frames per turn |
| `RENDER_FRAME_MS` | `45` | Delay per frame |
| `RENDER_SUPERSAMPLE` | `2` | Anti-aliasing factor |
| `RENDER_TILT` | `18` | Camera tilt in degrees |
| `RENDER_BACKGROUND` | `#1e1f22` | Background colour |
| `RENDER_MODEL_COLOUR` | `#d7dce3` | Model colour |
| `RENDER_COLOURS` | `96` | GIF palette size |
| `MAX_FACES` | `20000` | Triangle budget after decimation |
| `CACHE_DIR` | `/data/cache` | Where rendered GIFs are stored |
| `CACHE_MAX_MB` | `2048` | Cache budget, oldest entries go first |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |

A 512 px / 32 frame preview is roughly 0.8–1.5 MB, comfortably inside
Discord's upload limit.

## How it works

```
attachment ──▶ sha256 ──▶ cache hit? ──▶ reply
                  │
                  └──▶ worker process
                         load  (trimesh / cascadio → OpenCASCADE)
                         clean (merge the vertex soup, drop degenerate faces)
                         decimate (quadric, with a clustering fallback)
                         render (orthographic turntable, flat shading)
                         quantise → animated GIF
```

Rendering happens in a `ProcessPoolExecutor`, so a heavy model never blocks
the event loop or the other previews. Each job is capped by `MAX_FACES`,
`MAX_CONCURRENT` and a 5 minute timeout.

The renderer is deliberately boring: it projects triangles with NumPy, shades
them with a two-light Lambert model and paints them back to front with Pillow.
That means no EGL, no OSMesa, no Xvfb — the Docker image stays small and works
on any VPS, including ARM.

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

| Symptom | Cause |
| --- | --- |
| Bot online but never reacts | **Message Content Intent** is off, or the bot cannot read the channel |
| `PrivilegedIntentsRequired` on start | Same intent, enable it in the developer portal |
| `CAD support needs the 'cascadio' package` | The wheel is missing for your platform; `pip install cascadio` |
| Nothing happens for a 30 MB file | Discord's bot download limit; raise `MAX_FILE_MB` only up to 25 |
| Previews look blocky | `fast-simplification` is missing (clustering fallback); raise `MAX_FACES` |
| Command missing in Discord | Re-invite with the `applications.commands` scope |

## License

MIT — see [LICENSE](LICENSE).
