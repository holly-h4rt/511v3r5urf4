from __future__ import annotations

import logging
import shutil
import sys

from dotenv import load_dotenv
from telegram import Update

from .bot import build_application
from .config import ConfigError, Settings
from .formatting import human_size

logger = logging.getLogger(__name__)


def main() -> None:
    load_dotenv()
    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc

    logging.basicConfig(
        level=settings.log_level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)

    try:
        settings.download_dir.mkdir(parents=True, exist_ok=True)
        probe = settings.download_dir / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        raise SystemExit(f"DOWNLOAD_DIR {settings.download_dir} is not writable: {exc}") from exc

    if shutil.which("ffmpeg") is None:
        logger.warning(
            "ffmpeg was not found; audio conversion, video merging and file splitting will fail"
        )
    if shutil.which("ffprobe") is None:
        logger.warning(
            "ffprobe was not found; large files may not be split or timed correctly"
        )
    if shutil.which("deno") is None:
        logger.warning("Deno was not found; some YouTube formats may be unavailable")

    height = f"{settings.max_video_height}p" if settings.max_video_height else "unlimited"
    logger.info(
        "Starting bot (max upload %s, max download %s, split %s, max height %s, concurrency %d)",
        human_size(settings.max_upload_bytes),
        human_size(settings.max_download_bytes),
        "on" if settings.split_large_files else "off",
        height,
        settings.max_concurrent_downloads,
    )

    application = build_application(settings)
    application.run_polling(
        allowed_updates=Update.ALL_TYPES,
        drop_pending_updates=True,
    )


if __name__ == "__main__":
    main()
