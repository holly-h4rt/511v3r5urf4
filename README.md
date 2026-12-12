# 511v3r5urf4

A Telegram bot that downloads video and audio with
[yt-dlp](https://github.com/yt-dlp/yt-dlp) and sends the result back to the chat.
Send a link and the bot downloads it, uploads it, and deletes its temporary files.
Oversized files are split into playable parts. Once a quality is saved, links download
immediately in that quality; until then each link shows a **Video** / **Audio** menu.

## Features

- Supports YouTube, Vimeo, TikTok, X/Twitter, Reddit, SoundCloud, and other
  [yt-dlp sites](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md).
- Remembered video quality via `/quality` or the ⚙️ Quality button: 4320p down to
  240p, plus Best.
- Inline Video/Audio menu, `/video` and `/audio` commands.
- MP4 video (H.264 preferred) and MP3 audio via ffmpeg.
- Automatic splitting above the upload limit, with live progress updates.
- Global concurrency limit, duplicate protection, optional user allowlist.
- SSRF protection: private and local addresses are rejected.
- Non-root Docker image with a persistent staging volume.

## Requirements

- Python 3.11+
- [ffmpeg](https://ffmpeg.org/) with `ffprobe` on `PATH`
- [Deno](https://deno.com/) on `PATH` for reliable YouTube support (included in Docker)
- A bot token from [@BotFather](https://t.me/BotFather)

## Quick start

```bash
git clone https://github.com/holly-h4rt/511v3r5urf4.git
cd 511v3r5urf4

python -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt

cp .env.example .env
# set TELEGRAM_BOT_TOKEN in .env

python -m app
```

`.env` is loaded automatically; already-set environment variables take precedence.
On Debian/Ubuntu, install ffmpeg with `sudo apt-get install ffmpeg`.

## Docker

```bash
git clone https://github.com/holly-h4rt/511v3r5urf4.git
cd 511v3r5urf4

cp .env.example .env
# set TELEGRAM_BOT_TOKEN
docker compose up -d --build
docker compose logs -f
```

The image includes ffmpeg and Deno, runs as an unprivileged user, and stages downloads
in the `bot-data` volume.

## Configuration

Only the token is required.

| Variable | Default | Description |
| --- | --- | --- |
| `TELEGRAM_BOT_TOKEN` | required | Bot token from @BotFather. |
| `MAX_UPLOAD_SIZE` | `50M` | Max size per uploaded file; larger downloads are split when `SPLIT_LARGE_FILES` is on. Accepts `K`, `M`, `G` (binary), e.g. `2G`. |
| `MAX_DOWNLOAD_SIZE` | `2G` | Max size of the original download. Must be at least `MAX_UPLOAD_SIZE`. |
| `SPLIT_LARGE_FILES` | `true` | Split oversized downloads into parts instead of refusing them. |
| `MAX_VIDEO_HEIGHT` | `720` | Default cap for Best. The menu still offers 4320p–240p; explicit choices override it. `0` leaves Best uncapped. |
| `MAX_CONCURRENT_DOWNLOADS` | `2` | Concurrent downloads (1–16). |
| `ALLOWED_USER_IDS` | empty | Comma-separated Telegram user IDs; empty allows everyone. Send `/start` to see your ID. |
| `DOWNLOAD_DIR` | `<temp>/ytdlp-bot` | Temporary download directory; must be writable. |
| `COOKIES_FILE` | none | Netscape-format cookies for sites that require login. |
| `PROXY` | none | Proxy URL passed to yt-dlp, e.g. `http://user:pass@host:8080`. |
| `SOCKET_TIMEOUT` | `30` | yt-dlp network timeout in seconds. |
| `LOG_LEVEL` | `INFO` | Python log level. |
| `TELEGRAM_API_BASE_URL` | none | Base URL of a self-hosted Bot API server, e.g. `http://127.0.0.1:8081/bot`. |
| `TELEGRAM_LOCAL_MODE` | `false` | Enable local Bot API server mode. |

`MAX_UPLOAD_SIZE` is capped at `4G` and `MAX_DOWNLOAD_SIZE` at `20G`.

## Usage

- `/start` — short introduction
- `/help` — limits and tips
- `/quality` — choose the video quality used for all links
- `/video <link>` — download directly as video
- `/audio <link>` — download directly as audio

You can also reply to a message containing a link with `/video` or `/audio`.
Playlists and channel links are rejected; send one video link at a time.

Quality choices are per user. The menu offers 4320p, 2160p, 1440p, 1080p, 720p, 480p,
360p, 240p, and Best. Best uses `MAX_VIDEO_HEIGHT` as its cap; picking a specific
height overrides it. Selecting Best restores the Video/Audio menu, and `/audio <link>`
always downloads audio directly.

## Upload limits and large files

The public Telegram Bot API allows **50 MB per file**, the default `MAX_UPLOAD_SIZE`.
Larger downloads are split into playable MP4/MP3 parts with ffmpeg, sent one after
another with a `Part 1/N` caption.

- `MAX_DOWNLOAD_SIZE` (default `2G`) caps the original download.
- `SPLIT_LARGE_FILES=false` refuses oversized files instead of splitting them.
- Splitting uses stream copy, so it is fast and does not re-encode. Cuts happen at
  keyframes, so part sizes vary; the bot retries with shorter segments if needed.
- The original and the parts coexist on disk, so leave room for both.
- The bot pauses between parts and honours Telegram's `retry_after` responses.

To upload larger files as a single file, run a
[local Bot API server](https://github.com/tdlib/telegram-bot-api) (up to 2 GB) and set:

```dotenv
TELEGRAM_API_BASE_URL=http://127.0.0.1:8081/bot
TELEGRAM_LOCAL_MODE=true
MAX_UPLOAD_SIZE=2G
MAX_DOWNLOAD_SIZE=4G
```

In Docker, `127.0.0.1` refers to the container. Use `network_mode: host` on Linux or
an address the container can reach. The local server must also see the same
`DOWNLOAD_DIR` as the bot, since it reads uploaded files from the filesystem.

## Cookies for restricted sites

Some sites need a signed-in session or reject datacenter IPs. Export cookies from your
browser in Netscape format and point the bot at the file:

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

- Set `ALLOWED_USER_IDS` for a private bot; otherwise anyone who finds it can use your
  server and bandwidth.
- The bot rejects non-HTTP(S) links and hostnames resolving to private, loopback,
  link-local, or otherwise non-public addresses.
- Keep the bot token secret and revoke it with @BotFather if it leaks.
- Download only content you have the right to download and follow the terms of service
  of the sites you use. You are responsible for how you run this bot.

## Development

```bash
pip install -r requirements-dev.txt
python -m pytest
python -m ruff check app tests
```

Tests do not touch the network or Telegram. They cover config parsing, formatting,
yt-dlp options, URL validation, splitting plans, and the download wrapper with fake
yt-dlp and splitter clients.

## Project layout

```text
app/
  __main__.py     entrypoint: loads .env, validates settings, starts polling
  bot.py          Telegram handlers, progress messages, media uploads
  config.py       environment parsing and validation
  downloader.py   yt-dlp wrapper, format selection, splitting, URL safety checks
  formatting.py   progress text, sizes, durations, URL extraction
tests/            unit tests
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

## License

GPL-3.0. See [LICENSE](LICENSE).
