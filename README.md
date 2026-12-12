# 511v3r5urf4

A small Telegram bot that downloads videos and audio with
[yt-dlp](https://github.com/yt-dlp/yt-dlp) and sends the result back to the chat.

Send a link and the bot downloads the media, uploads it to Telegram, and deletes its
temporary files. Files larger than the upload limit are split into playable parts
automatically. Once you have picked a video quality, pasting a link downloads it right
away in that quality; until then every link opens a **Video** / **Audio** menu.

## Features

- Works with YouTube, Vimeo, TikTok, X/Twitter, Reddit, SoundCloud and the other
  [sites supported by yt-dlp](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md).
- Remembered video quality: choose it once with `/quality` (or the ⚙️ Quality button
  on a link) and every later link downloads in that quality without extra taps.
- Quality options from 4320p (8K) down to 240p, plus Best, so the highest available
  version of a video is always one tap away.
- Inline **Video** / **Audio** menu for links until a quality is saved, plus
  `/video` and `/audio` commands.
- Video downloads are merged to MP4 (H.264 preferred) with a default height that
  each user can override.
- Audio downloads are converted to MP3 with ffmpeg.
- Files above the upload limit are split into playable parts with ffmpeg.
- Live progress updates while downloading.
- Global concurrency limit, per-link duplicate protection, and an optional user allowlist.
- Refuses links to private or local network addresses (SSRF protection).
- Runs as a non-root user in Docker, with a persistent volume for staging files.

## Requirements

- Python 3.11 or newer
- [ffmpeg](https://ffmpeg.org/) on `PATH`, including `ffprobe` (needed for merging
  video, converting audio, and splitting large files)
- [Deno](https://deno.com/) on `PATH` for reliable YouTube support (the Docker image
  includes it)
- A Telegram bot token from [@BotFather](https://t.me/BotFather)

## Quick start

```bash
git clone https://github.com/holly-h4rt/511v3r5urf4.git
cd 511v3r5urf4

python -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt

cp .env.example .env
# put your token in .env: TELEGRAM_BOT_TOKEN=123456:ABC...

python -m app
```

The bot reads `.env` automatically. Environment variables that are already set take
precedence over the file.

On Debian/Ubuntu, install ffmpeg with:

```bash
sudo apt-get install ffmpeg
```

## Docker

```bash
git clone https://github.com/holly-h4rt/511v3r5urf4.git
cd 511v3r5urf4

cp .env.example .env
# edit .env and set TELEGRAM_BOT_TOKEN
docker compose up -d --build
docker compose logs -f
```

The container includes ffmpeg and Deno and runs as an unprivileged user. Downloads are
staged in the `bot-data` volume, so containers can be recreated without filling the
image layer.

## Configuration

All settings are optional except the token.

| Variable | Default | Description |
| --- | --- | --- |
| `TELEGRAM_BOT_TOKEN` | required | Bot token from @BotFather. |
| `MAX_UPLOAD_SIZE` | `50M` | Maximum size of each uploaded file. Larger downloads are split into parts when `SPLIT_LARGE_FILES` is on. Accepts `K`, `M`, `G` (binary units), for example `2G`. |
| `MAX_DOWNLOAD_SIZE` | `2G` | Maximum size of the original download before splitting. Must be at least `MAX_UPLOAD_SIZE`. |
| `SPLIT_LARGE_FILES` | `true` | Split downloads larger than `MAX_UPLOAD_SIZE` into playable parts. Set to `false` to refuse them instead. |
| `MAX_VIDEO_HEIGHT` | `720` | Default height used by Best when no quality is chosen. The menu always offers 4320p down to 240p, and an explicit choice overrides this default. `0` leaves Best uncapped. |
| `MAX_CONCURRENT_DOWNLOADS` | `2` | Number of downloads that may run at once (1–16). |
| `ALLOWED_USER_IDS` | empty | Comma-separated Telegram user IDs. Empty means everyone. Send `/start` to the bot to see your ID when access is denied. |
| `DOWNLOAD_DIR` | `<temp>/ytdlp-bot` | Directory for temporary download folders. It must be writable by the bot. |
| `COOKIES_FILE` | none | Netscape-format cookies file for sites that require a login. |
| `PROXY` | none | Proxy URL passed to yt-dlp, for example `http://user:pass@host:8080`. |
| `SOCKET_TIMEOUT` | `30` | yt-dlp network timeout in seconds. |
| `LOG_LEVEL` | `INFO` | Python log level. |
| `TELEGRAM_API_BASE_URL` | none | Base URL of a self-hosted Bot API server, for example `http://127.0.0.1:8081/bot`. |
| `TELEGRAM_LOCAL_MODE` | `false` | Enable local Bot API server mode. |

`MAX_UPLOAD_SIZE` is capped at `4G` and `MAX_DOWNLOAD_SIZE` at `20G` to catch typos.
The real Telegram limit depends on the server you use (see below).

## Using the bot

1. Send a link.
2. With a saved quality, the download starts immediately. Without one, tap **Video**
   to use the default quality, or **Audio**.
3. Wait for the progress message to finish and the file to arrive.

Your video quality choice is remembered for every link you send. Set it with
`/quality` or the **⚙️ Quality** button on the link menu, and pasting a link then
starts the download straight away. Pick **Best** to bring the menu back; `/audio
<link>` always downloads audio directly. The menu offers 4320p,
2160p, 1440p, 1080p, 720p, 480p, 360p and 240p, plus Best. Best uses
`MAX_VIDEO_HEIGHT` as its default cap; picking a specific height uses that height.
Each user has their own choice.

Commands:

- `/start` — short introduction
- `/help` — limits and tips
- `/quality` — choose the video quality used for all links
- `/video <link>` — download directly as video
- `/audio <link>` — download directly as audio

You can also reply to a message containing a link with `/video` or `/audio`.

Playlists and channel links are rejected; send one video link at a time.

## Upload limits and large files

The public Telegram Bot API lets bots upload files up to **50 MB per message**, so
`MAX_UPLOAD_SIZE` defaults to `50M`.

When a finished download is larger than that, the bot splits it into playable MP4 or
MP3 parts with ffmpeg and sends them one after another. Each part gets a `Part 1/N`
caption.

- `MAX_DOWNLOAD_SIZE` (default `2G`) caps the original download. Raise it to split
  bigger files. It must be at least `MAX_UPLOAD_SIZE`.
- `SPLIT_LARGE_FILES=false` turns splitting off; oversized files are refused.
- Splitting uses stream copy, so it is fast and does not re-encode. Cuts happen at
  keyframes, so part sizes vary; the bot retries with shorter segments if a part is
  still too large.
- The original and the parts exist on disk at the same time, so leave enough free
  space. With the defaults, a download needs up to `MAX_DOWNLOAD_SIZE` plus the parts.
- The bot pauses between parts and honours Telegram's `retry_after` flood responses.

If you prefer a single file, run a
[local Bot API server](https://github.com/tdlib/telegram-bot-api) and point the bot at
it. The local server accepts uploads up to 2 GB:

```bash
telegram-bot-api --api-id=<api_id> --api-hash=<api_hash> --local
```

```dotenv
TELEGRAM_API_BASE_URL=http://127.0.0.1:8081/bot
TELEGRAM_LOCAL_MODE=true
MAX_UPLOAD_SIZE=2G
MAX_DOWNLOAD_SIZE=4G
```

If the bot runs in Docker, `127.0.0.1` refers to the container. Use `network_mode: host`
on Linux, or point the base URL at an address the container can reach.

With `TELEGRAM_LOCAL_MODE=true`, the Bot API server reads uploaded files from the
filesystem directly. It must be able to see the same `DOWNLOAD_DIR` as the bot, so run
both on the same host or share the directory between them.

## Cookies for restricted sites

Some sites require a signed-in session or reject datacenter IPs. Export cookies from
your browser in Netscape format, put the file next to the bot, and set:

```dotenv
COOKIES_FILE=/absolute/path/to/cookies.txt
```

With Docker, mount the file read-only and use the path inside the container:

```yaml
volumes:
  - ./cookies.txt:/cookies/cookies.txt:ro
```

```dotenv
COOKIES_FILE=/cookies/cookies.txt
```

Cookies are credentials. Keep the file out of version control and restrict its
permissions.

## Security and legal notes

- Set `ALLOWED_USER_IDS` for a private bot. Without it, anyone who finds the bot can
  use your server and bandwidth.
- The bot rejects non-HTTP(S) links and hostnames that resolve to private, loopback,
  link-local, or otherwise non-public addresses.
- Keep the bot token secret. If it leaks, revoke it with @BotFather.
- Download only content you have the right to download, and follow the terms of service
  of the sites you use. The bot is a thin wrapper around yt-dlp; you are responsible for
  how you run it.

## Development

```bash
pip install -r requirements-dev.txt
python -m pytest
python -m ruff check app tests
```

The tests do not touch the network or Telegram. They cover configuration parsing,
formatting helpers, yt-dlp option building, URL validation, splitting plans, and the
download wrapper with fake yt-dlp and splitter clients.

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
| `The file is ... but the upload limit is ...` | Enable `SPLIT_LARGE_FILES`, choose a lower quality, choose audio, or use a local Bot API server. |
| `The file is ... but it could not be split under ...` | Choose a lower quality, choose audio, raise `MAX_UPLOAD_SIZE` with a local Bot API server, or raise `MAX_DOWNLOAD_SIZE`. |
| `The file is larger than the ... download limit` | Raise `MAX_DOWNLOAD_SIZE` or choose a lower quality. |
| Bot replies `You are not allowed to use this bot` | Add your numeric user ID to `ALLOWED_USER_IDS`. |

## License

GPL-3.0. See [LICENSE](LICENSE).
