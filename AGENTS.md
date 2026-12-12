# AGENTS.md

## Commands

- Install runtime and dev dependencies: `pip install -r requirements-dev.txt`
- Run the bot: `python -m app` (reads `.env`; `TELEGRAM_BOT_TOKEN` is required)
- Tests: `python -m pytest`
- Lint: `python -m ruff check app tests`
- Docker: `docker compose up -d --build`

## Architecture

- `app/__main__.py` loads `.env`, validates `Settings`, checks that the download
  directory is writable, warns when ffmpeg is missing, and starts long polling.
- `app/bot.py` owns Telegram handlers. Pasting a link starts a video download
  immediately when the user has saved a quality; otherwise it shows the format menu.
  Downloads run through `asyncio.to_thread`, so the event loop stays responsive. Progress updates cross from the yt-dlp thread to
  the event loop through `loop.call_soon_threadsafe` and an `asyncio.Queue`.
- `app/downloader.py` wraps yt-dlp. It probes a URL first to reject playlists, then
  downloads. Files are resolved from `requested_downloads`. Oversized media is split
  with ffmpeg into `MediaPart` files under `MAX_UPLOAD_SIZE` unless
  `SPLIT_LARGE_FILES` is false. `MAX_DOWNLOAD_SIZE` caps the original download.
- `app/config.py` parses and validates every environment variable. Invalid settings
  raise `ConfigError` and stop startup.
- `app/formatting.py` contains pure helpers for sizes, durations, progress text, and
  URL extraction.

## Conventions and constraints

- Python 3.11+, `from __future__ import annotations`, async PTB v22 handlers.
- Keep user-facing errors short and free of yt-dlp internals; `DownloaderError`
  subclasses are safe to display.
- Never let yt-dlp fetch private/local addresses. `ensure_public_url` is the SSRF
  guard; keep it in the download path.
- Telegram cloud bots can upload at most 50 MB per file. Larger downloads are split
  into parts by default; `MAX_UPLOAD_SIZE` can be raised only when using a local Bot
  API server.
- Tests must not touch the network or Telegram. `tests/test_downloader.py` injects a
  fake yt-dlp client through `Downloader(ydl_factory=...)` and a fake splitter through
  `Downloader(splitter=...)`.
- Temporary files live in `DOWNLOAD_DIR` and are removed by `TemporaryDirectory`
  after each upload.
- The Docker image includes ffmpeg and Deno. yt-dlp defaults to Deno for YouTube's
  JavaScript challenges, so keep Deno available in runtime images.
