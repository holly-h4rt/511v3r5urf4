from __future__ import annotations

import logging
import os
import re
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .formatting import human_size

DEFAULT_MAX_UPLOAD_SIZE = 50 * 1024 * 1024
MAX_UPLOAD_SIZE_LIMIT = 4 * 1024**3
DEFAULT_MAX_DOWNLOAD_SIZE = 2 * 1024**3
MAX_DOWNLOAD_SIZE_LIMIT = 20 * 1024**3
DEFAULT_MIN_FREE_BYTES = 4 * 1024**3

_SIZE_RE = re.compile(r"^(?P<number>\d+(?:\.\d+)?)\s*(?P<unit>[a-z]*)$", re.IGNORECASE)

_SIZE_UNITS = {
    "": 1,
    "b": 1,
    "k": 1024,
    "kb": 1024,
    "kib": 1024,
    "m": 1024**2,
    "mb": 1024**2,
    "mib": 1024**2,
    "g": 1024**3,
    "gb": 1024**3,
    "gib": 1024**3,
    "t": 1024**4,
    "tb": 1024**4,
    "tib": 1024**4,
}

_TRUTHY = {"1", "true", "yes", "on"}
_FALSY = {"0", "false", "no", "off"}


class ConfigError(ValueError):
    """Raised when the environment configuration is invalid."""


def parse_size(value: str | int) -> int:
    """Parse a byte size such as ``50M``, ``2GB`` or ``1048576``."""
    if isinstance(value, int):
        size = value
    else:
        match = _SIZE_RE.match(value.strip())
        if not match:
            raise ConfigError(f"Invalid size: {value!r}")
        unit = match.group("unit").lower()
        if unit not in _SIZE_UNITS:
            raise ConfigError(f"Unknown size unit in {value!r}")
        size = int(float(match.group("number")) * _SIZE_UNITS[unit])
    if size <= 0:
        raise ConfigError(f"Size must be positive: {value!r}")
    return size


def _parse_bool(value: str | None, *, default: bool = False) -> bool:
    if value is None or not value.strip():
        return default
    text = value.strip().lower()
    if text in _TRUTHY:
        return True
    if text in _FALSY:
        return False
    raise ConfigError(f"Invalid boolean value: {value!r}")


def _parse_int(
    value: str | None,
    *,
    name: str,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    if value is None or not value.strip():
        return default
    try:
        number = int(value)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {value!r}") from exc
    if not minimum <= number <= maximum:
        raise ConfigError(f"{name} must be between {minimum} and {maximum}, got {number}")
    return number


@dataclass(frozen=True)
class Settings:
    bot_token: str
    download_dir: Path = Path(tempfile.gettempdir()) / "ytdlp-bot"
    max_upload_bytes: int = DEFAULT_MAX_UPLOAD_SIZE
    max_download_bytes: int = DEFAULT_MAX_DOWNLOAD_SIZE
    split_large_files: bool = True
    max_video_height: int = 720
    max_concurrent_downloads: int = 2
    rate_limit_downloads: int = 5
    rate_limit_window_seconds: int = 3600
    min_free_bytes: int = DEFAULT_MIN_FREE_BYTES
    allowed_user_ids: frozenset[int] = frozenset()
    cookies_file: Path | None = None
    socket_timeout: float = 30.0
    proxy: str | None = None
    api_base_url: str | None = None
    local_mode: bool = False
    log_level: str = "INFO"

    def allows(self, user_id: int | None) -> bool:
        return not self.allowed_user_ids or user_id in self.allowed_user_ids

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        source = os.environ if env is None else env

        token = (source.get("TELEGRAM_BOT_TOKEN") or "").strip()
        if not token:
            raise ConfigError("TELEGRAM_BOT_TOKEN is required")

        max_upload_bytes = parse_size(source.get("MAX_UPLOAD_SIZE", str(DEFAULT_MAX_UPLOAD_SIZE)))
        if max_upload_bytes > MAX_UPLOAD_SIZE_LIMIT:
            raise ConfigError(
                f"MAX_UPLOAD_SIZE must not exceed {MAX_UPLOAD_SIZE_LIMIT} bytes "
                f"(got {max_upload_bytes})"
            )

        max_download_bytes = parse_size(
            source.get("MAX_DOWNLOAD_SIZE", str(DEFAULT_MAX_DOWNLOAD_SIZE))
        )
        if max_download_bytes > MAX_DOWNLOAD_SIZE_LIMIT:
            raise ConfigError(
                f"MAX_DOWNLOAD_SIZE must not exceed {MAX_DOWNLOAD_SIZE_LIMIT} bytes "
                f"(got {max_download_bytes})"
            )
        if max_download_bytes < max_upload_bytes:
            raise ConfigError("MAX_DOWNLOAD_SIZE must be at least MAX_UPLOAD_SIZE")

        split_large_files = _parse_bool(source.get("SPLIT_LARGE_FILES"), default=True)

        cookies_file = (source.get("COOKIES_FILE") or "").strip()
        cookies_path = Path(cookies_file).expanduser() if cookies_file else None
        if cookies_path is not None and not cookies_path.is_file():
            raise ConfigError(f"COOKIES_FILE does not exist: {cookies_path}")

        allowed = frozenset(_parse_user_ids(source.get("ALLOWED_USER_IDS")))
        if not allowed:
            logging.getLogger(__name__).warning(
                "ALLOWED_USER_IDS is empty — the bot is open to ALL Telegram users. "
                "Set ALLOWED_USER_IDS to a comma-separated list of user IDs to restrict access."
            )

        api_base_url = (source.get("TELEGRAM_API_BASE_URL") or "").strip() or None
        if api_base_url is not None and not api_base_url.startswith(("http://", "https://")):
            raise ConfigError("TELEGRAM_API_BASE_URL must start with http:// or https://")

        local_mode = _parse_bool(source.get("TELEGRAM_LOCAL_MODE"))
        if local_mode and api_base_url is None:
            raise ConfigError("TELEGRAM_LOCAL_MODE requires TELEGRAM_API_BASE_URL")

        log_level = (source.get("LOG_LEVEL") or "INFO").strip().upper()
        if not isinstance(getattr(logging, log_level, None), int):
            raise ConfigError(f"Invalid LOG_LEVEL: {log_level!r}")

        try:
            socket_timeout = float(source.get("SOCKET_TIMEOUT", "30"))
        except ValueError as exc:
            raise ConfigError("SOCKET_TIMEOUT must be a number") from exc
        if socket_timeout <= 0:
            raise ConfigError("SOCKET_TIMEOUT must be positive")

        download_dir = source.get("DOWNLOAD_DIR") or (
            Path(tempfile.gettempdir()) / "ytdlp-bot"
        )

        min_free_bytes = parse_size(source.get("MIN_FREE_DISK", str(DEFAULT_MIN_FREE_BYTES)))
        if min_free_bytes < max_download_bytes:
            raise ConfigError(
                f"MIN_FREE_DISK must be at least MAX_DOWNLOAD_SIZE "
                f"({human_size(max_download_bytes)}), because the free-space check "
                "is a point-in-time measurement."
            )

        return cls(
            bot_token=token,
            download_dir=Path(download_dir).expanduser(),
            max_upload_bytes=max_upload_bytes,
            max_download_bytes=max_download_bytes,
            split_large_files=split_large_files,
            max_video_height=_parse_int(
                source.get("MAX_VIDEO_HEIGHT"),
                name="MAX_VIDEO_HEIGHT",
                default=720,
                minimum=0,
                maximum=4320,
            ),
            max_concurrent_downloads=_parse_int(
                source.get("MAX_CONCURRENT_DOWNLOADS"),
                name="MAX_CONCURRENT_DOWNLOADS",
                default=2,
                minimum=1,
                maximum=16,
            ),
            rate_limit_downloads=_parse_int(
                source.get("RATE_LIMIT_DOWNLOADS"),
                name="RATE_LIMIT_DOWNLOADS",
                default=5,
                minimum=1,
                maximum=1000,
            ),
            rate_limit_window_seconds=_parse_int(
                source.get("RATE_LIMIT_WINDOW"),
                name="RATE_LIMIT_WINDOW",
                default=3600,
                minimum=60,
                maximum=86400,
            ),
            min_free_bytes=min_free_bytes,
            allowed_user_ids=allowed,
            cookies_file=cookies_path,
            socket_timeout=socket_timeout,
            proxy=(source.get("PROXY") or "").strip() or None,
            api_base_url=api_base_url,
            local_mode=local_mode,
            log_level=log_level,
        )


def _parse_user_ids(value: str | None) -> set[int]:
    if not value:
        return set()
    ids: set[int] = set()
    for item in value.split(","):
        item = item.strip()
        if not item:
            continue
        try:
            user_id = int(item)
        except ValueError as exc:
            raise ConfigError(f"Invalid user ID in ALLOWED_USER_IDS: {item!r}") from exc
        if user_id <= 0:
            raise ConfigError(f"User IDs must be positive: {user_id}")
        ids.add(user_id)
    return ids
