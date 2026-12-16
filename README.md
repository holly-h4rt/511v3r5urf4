# 511v3r5urf4

A Telegram bot that downloads video and audio with
[yt-dlp](https://github.com/yt-dlp/yt-dlp)

## Features

- Any [yt-dlp site](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md):
  YouTube, Vimeo, TikTok, X/Twitter, Reddit, SoundCloud, and more.
- Remembered quality from 4320p down to 240p, plus Best.
- MP4 video (H.264 preferred) and MP3 audio via ffmpeg.
- Automatic splitting above the upload limit, with live progress updates.
- Global concurrency limit, duplicate protection, optional user allowlist.
- SSRF protection: private and local addresses are rejected.
- Non-root Docker image with a persistent staging volume.
- uploads the result to the chat, and
deletes its temporary files. Oversized files are split into playable parts.
Once a quality is saved, links download immediately in that quality; until then
each link shows a **Video** / **Audio** menu.

## Requirements

- Python 3.11+
- [ffmpeg](https://ffmpeg.org/) with `ffprobe` on `PATH`
- [Deno](https://deno.com/) on `PATH` for reliable YouTube support (included in Docker)
- A bot token from [@BotFather](https://t.me/BotFather)

## Quick start

```bash
git clone https://github.com/holly-h4rt/511v3r5urf4.git
cd 511v3r5urf4
```
```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
```
```bash
cp .env.example .env
# set TELEGRAM_BOT_TOKEN in .env

python -m app
```

`.env` is loaded automatically; already-set environment variables take precedence.
On Debian/Ubuntu, install ffmpeg with `sudo apt-get install ffmpeg`.

## Docker

```bash
cp .env.example .env
# set TELEGRAM_BOT_TOKEN
```
```bash
docker compose up -d --build
docker compose logs -f
```

The image includes ffmpeg and Deno, runs as an unprivileged user, and stages
downloads in the `bot-data` volume.

## Configuration

Only the token is required. When `ALLOWED_USER_IDS` is empty the bot is open to
every Telegram user, and it logs a warning at startup; set it for anything other
than a throwaway instance.

| Variable | Default | Description |
| --- | --- | --- |
| `TELEGRAM_BOT_TOKEN` | required | Bot token from @BotFather. |
| `MAX_UPLOAD_SIZE` | `50M` | Max size per uploaded file. Larger downloads are split when `SPLIT_LARGE_FILES` is on. |
| `MAX_DOWNLOAD_SIZE` | `2G` | Max size of the original download; must be at least `MAX_UPLOAD_SIZE`. |
| `SPLIT_LARGE_FILES` | `true` | Split oversized downloads into parts instead of refusing them. |
| `MAX_VIDEO_HEIGHT` | `720` | Cap for Best; explicit quality choices override it. `0` leaves Best uncapped. |
| `MAX_CONCURRENT_DOWNLOADS` | `2` | Concurrent downloads (1–16). |
| `RATE_LIMIT_DOWNLOADS` | `5` | Downloads per user inside `RATE_LIMIT_WINDOW` (1–1000). |
| `RATE_LIMIT_WINDOW` | `3600` | Sliding window in seconds for the per-user limit (60–86400). |
| `MIN_FREE_DISK` | `4G` | Refuse downloads when `DOWNLOAD_DIR` has less free space than this. Must be at least `MAX_DOWNLOAD_SIZE`. |
| `ALLOWED_USER_IDS` | empty | Comma-separated Telegram user IDs; empty allows everyone (not recommended). `/start` shows your ID. |
| `DOWNLOAD_DIR` | `<temp>/ytdlp-bot` | Temporary download directory; must be writable. |
| `COOKIES_FILE` | none | Netscape-format cookies for sites that require login. |
| `PROXY` | none | Proxy URL passed to yt-dlp, e.g. `http://user:pass@host:8080`. |
| `SOCKET_TIMEOUT` | `30` | yt-dlp network timeout in seconds. |
| `LOG_LEVEL` | `INFO` | Python log level. |
| `TELEGRAM_API_BASE_URL` | none | Base URL of a self-hosted Bot API server, e.g. `http://127.0.0.1:8081/bot`. |
| `TELEGRAM_LOCAL_MODE` | `false` | Enable local Bot API server mode. |

Sizes accept `K`, `M`, `G` (binary), e.g. `2G`. `MAX_UPLOAD_SIZE` is capped at
`4G` and `MAX_DOWNLOAD_SIZE` at `20G`.

## Usage

- `/start` — short introduction
- `/help` — limits and tips
- `/quality` — choose the video quality used for all links
- `/video <link>` — download directly as video
- `/audio <link>` — download directly as audio

You can also reply to a message containing a link with `/video` or `/audio`.
Playlists and channel links are rejected; send one video link at a time.

Quality choices are per user: 4320p down to 240p, plus Best. Best uses
`MAX_VIDEO_HEIGHT` as its cap; picking a specific height overrides it. Selecting
Best restores the Video/Audio menu, and `/audio <link>` always downloads audio.

## Upload limits and large files

The public Telegram Bot API allows **50 MB per file**, the default
`MAX_UPLOAD_SIZE`. Larger downloads are split into playable MP4/MP3 parts with
ffmpeg and sent one after another with a `Part 1/N` caption. Splitting uses
stream copy, so cuts happen at keyframes and part sizes vary; the bot retries
with shorter segments if needed. The original and the parts coexist on disk, so
leave room for both.

To upload larger files as a single file, run a
[local Bot API server](https://github.com/tdlib/telegram-bot-api) (up to 2 GB) and set:

```dotenv
TELEGRAM_API_BASE_URL=http://127.0.0.1:8081/bot
TELEGRAM_LOCAL_MODE=true
MAX_UPLOAD_SIZE=2G
MAX_DOWNLOAD_SIZE=4G
```

In Docker, `127.0.0.1` refers to the container. Use `network_mode: host` on Linux
or an address the container can reach. The local server must also see the same
`DOWNLOAD_DIR` as the bot, since it reads uploaded files from the filesystem.

## Cookies for restricted sites

Some sites need a signed-in session or reject datacenter IPs. Export cookies from
your browser in Netscape format and point the bot at the file:

```dotenv
COOKIES_FILE=/absolute/path/to/cookies.txt
```

With Docker, mount it read-only and use the container path:

```yaml
volumes:
  - ./cookies.txt:/cookies/cookies.txt:ro
```

```dotenv
COOKIES_FILE=/cookies/cookies.txt
```

Cookies are credentials: keep them out of version control and restrict permissions.

## Security and legal notes

- Set `ALLOWED_USER_IDS` for a private bot; otherwise anyone who finds it can use
  your server and bandwidth. The bot logs a warning at startup while the list is
  empty.
- The bot rejects non-HTTP(S) links and hostnames resolving to private, loopback,
  link-local, or otherwise non-public addresses. Every TCP connection yt-dlp opens
  is checked again and connects to the validated IP, so redirects and DNS rebinding
  to a private address fail.
- Error messages shown in chat have URL credentials (`user:pass@`) and the configured
  `PROXY` value redacted.
- `RATE_LIMIT_DOWNLOADS` / `RATE_LIMIT_WINDOW` cap per-user usage, and
  `MIN_FREE_DISK` stops downloads before the staging disk fills up.
- Keep the bot token secret and revoke it with @BotFather if it leaks.
- The Docker image applies Debian security updates at build time and ships without
  pip. Rebuild it regularly: `libmbedcrypto16` and `libxml2` (dependencies of
  ffmpeg) have no fixed version in Debian 13 yet.
- `docker-compose.yml` runs the container with a read-only root filesystem, all
  Linux capabilities dropped, and privilege escalation disabled.
- Download only content you have the right to download and follow the terms of
  service of the sites you use. You are responsible for how you run this bot.

## Development

```bash
pip install -r requirements-dev.txt
python -m pytest
python -m ruff check app tests
```

Tests do not touch the network or Telegram; yt-dlp and the splitter are faked.

### Updating dependencies

`requirements.txt` is hash-pinned for `pip install --require-hashes`. To bump the
runtime dependencies, edit `requirements.in` and regenerate the lock file:

```bash
pip install pip-tools
pip-compile --generate-hashes --strip-extras requirements.in
pip install --require-hashes -r requirements.txt
```

Dev pins live in `requirements-dev.txt` (input: `requirements-dev.in`) and are
hash-pinned too, so `pip install -r requirements-dev.txt` keeps working.

## Project layout

```text
app/
  __main__.py     entrypoint: loads .env, validates settings, starts polling
  bot.py          Telegram handlers, progress messages, media uploads
  config.py       environment parsing and validation
  downloader.py   yt-dlp wrapper, format selection, splitting, URL safety checks
  formatting.py   progress text, sizes, durations, URL extraction
tests/            unit tests
requirements.in   runtime dependencies (compiled into requirements.txt)
requirements.txt  hash-pinned runtime lock; installed with --require-hashes
Dockerfile        Python 3.13 + ffmpeg + Deno, non-root user
docker-compose.yml
```

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `ffmpeg was not found` | Install ffmpeg or use the Docker image. |
| YouTube formats are missing or downloads fail | [Install Deno](https://docs.deno.com/runtime/getting_started/installation/) or use the Docker image. |
| `That site is not supported by yt-dlp` | Update yt-dlp: `pip install -U yt-dlp`, then restart the bot. |
| `Sign in to confirm you're not a bot` | Provide `COOKIES_FILE`. |
| `The file is ... but the upload limit is ...` | Enable `SPLIT_LARGE_FILES`, choose a lower quality or audio, or use a local Bot API server. |
| `The file is ... but it could not be split under ...` | Choose a lower quality or audio, raise `MAX_UPLOAD_SIZE` with a local Bot API server, or raise `MAX_DOWNLOAD_SIZE`. |
| `The file is larger than the ... download limit` | Raise `MAX_DOWNLOAD_SIZE` or choose a lower quality. |
| Bot replies `You are not allowed to use this bot` | Add your numeric user ID to `ALLOWED_USER_IDS`. |
| `Rate limit reached` | Wait for the window to pass or raise `RATE_LIMIT_DOWNLOADS`. |
| `Not enough free disk space` | Free space under `DOWNLOAD_DIR`, lower `MIN_FREE_DISK`, or raise the volume size. |

## License

GPL-3.0. See [LICENSE](LICENSE).
