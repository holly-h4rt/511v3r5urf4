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
  `_run_download` enforces the per-user sliding-window rate limit and the free
  disk check before the concurrency semaphore; `_prune_rate_windows` drops expired
  per-user windows so the map does not grow with every user.
- `app/downloader.py` wraps yt-dlp. It probes a URL first to reject playlists, then
  downloads. Files are resolved from `requested_downloads`. Oversized media is split
  with ffmpeg into `MediaPart` files under `MAX_UPLOAD_SIZE` unless
  `SPLIT_LARGE_FILES` is false. `MAX_DOWNLOAD_SIZE` caps the original download.
  `ensure_public_url` is the pre-check; `_guarded_connections` patches
  `socket.create_connection` (and yt-dlp's imported aliases) so every TCP connect
  is validated again. The guard resolves once and connects to the validated IP, so
  a second lookup cannot rebind the host. The patch is process-global, so
  `_CONNECT_GUARD_LOCK` serializes the yt-dlp phase. `_BlockedAddressError` is an
  `InvalidUrlError` and a yt-dlp `TransportError`, which keeps the safe message out
  of yt-dlp's generic handler errors. `_redact_secrets` strips URL credentials and
  the configured proxy from translated errors.
- `app/config.py` parses and validates every environment variable. Invalid settings
  raise `ConfigError` and stop startup. An empty `ALLOWED_USER_IDS` logs a warning
  because the bot is then open to everyone. `MIN_FREE_DISK` must be at least
  `MAX_DOWNLOAD_SIZE`, since the free-space check is a single point-in-time read.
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
- `requirements.txt` is a `pip-compile --generate-hashes` lock of `requirements.in`;
  Docker installs it with `--require-hashes`. Regenerate both runtime and dev locks
  after changing dependencies.
- Temporary files live in `DOWNLOAD_DIR` and are removed by `TemporaryDirectory`
  after each upload.
- The Docker image includes ffmpeg and Deno. yt-dlp defaults to Deno for YouTube's
  JavaScript challenges, so keep Deno available in runtime images.
