from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_TRAILING_PUNCTUATION = ".,;:!?'\""

QUALITY_HEIGHTS = (4320, 2160, 1440, 1080, 720, 480, 360, 240)


def video_quality_heights(max_height: int | None = None) -> list[int]:
    """Return selectable heights, highest first, including every standard step."""
    heights = set(QUALITY_HEIGHTS)
    if max_height and max_height > 0:
        heights.add(max_height)
    return sorted(heights, reverse=True)


def resolve_video_height(requested: int | None, cap: int | None) -> int | None:
    """Return the height to download; an explicit request wins over the default cap."""
    if requested is None:
        return cap if cap and cap > 0 else None
    return max(1, int(requested))


def human_size(num_bytes: int | float) -> str:
    value = float(num_bytes)
    if value < 1024:
        return f"{int(value)} B"
    for unit in ("KiB", "MiB", "GiB", "TiB"):
        value /= 1024
        if value < 1024:
            return f"{value:.1f} {unit}"
    return f"{value:.1f} PiB"


def format_duration(seconds: int | float | None) -> str:
    if seconds is None:
        return ""
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def truncate(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    if limit <= 1:
        return text[:limit]
    return text[: limit - 1].rstrip() + "…"


def extract_url(text: str | None) -> str | None:
    """Return the first http(s) URL in *text*, without trailing punctuation."""
    if not text:
        return None
    match = _URL_RE.search(text)
    if not match:
        return None
    url = match.group(0).rstrip(_TRAILING_PUNCTUATION)
    while url.endswith(")") and url.count("(") < url.count(")"):
        url = url[:-1]
    return url or None


def format_progress(data: Mapping[str, Any]) -> str | None:
    status = data.get("status")
    if status == "finished":
        return "🔧 Processing the file…"
    if status != "downloading":
        return None

    downloaded = int(data.get("downloaded_bytes") or 0)
    total = data.get("total_bytes") or data.get("total_bytes_estimate")

    parts = ["⬇️ Downloading"]
    if total:
        percentage = min(100, int(downloaded * 100 / total))
        parts.append(f"{percentage}%")
        parts.append(f"{human_size(downloaded)} / {human_size(int(total))}")
    else:
        parts.append(human_size(downloaded))

    speed = data.get("speed")
    if speed:
        parts.append(f"{human_size(speed)}/s")

    eta = data.get("eta")
    if eta:
        parts.append(f"ETA {format_duration(eta)}")

    return " · ".join(parts)
