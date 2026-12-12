from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import shutil
import socket
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yt_dlp
from yt_dlp.utils import DownloadError as YtDlpDownloadError

from .config import Settings
from .formatting import format_progress, human_size, resolve_video_height

logger = logging.getLogger(__name__)

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


class DownloaderError(Exception):
    """Base class for failures whose message is safe to show to a user."""


class InvalidUrlError(DownloaderError):
    pass


class PlaylistNotSupportedError(DownloaderError):
    pass


class FileTooLargeError(DownloaderError):
    pass


class DownloadFailedError(DownloaderError):
    pass


@dataclass(frozen=True)
class MediaPart:
    path: Path
    duration: int | None = None


@dataclass(frozen=True)
class Media:
    parts: tuple[MediaPart, ...]
    title: str
    is_audio: bool
    width: int | None = None
    height: int | None = None
    uploader: str | None = None

    def __post_init__(self) -> None:
        if not self.parts:
            raise ValueError("Media needs at least one part")

    @property
    def path(self) -> Path:
        return self.parts[0].path

    @property
    def duration(self) -> int | None:
        return self.parts[0].duration if len(self.parts) == 1 else None


def ensure_public_url(
    url: str,
    *,
    resolver: Callable[..., list[Any]] = socket.getaddrinfo,
) -> None:
    """Reject URLs that would make yt-dlp fetch local or private addresses."""
    parsed = urlparse(url)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise InvalidUrlError("Only http:// and https:// links are supported.")
    host = parsed.hostname
    if not host:
        raise InvalidUrlError("That link has no host name.")

    host = host.lower().rstrip(".")
    if host == "localhost" or host.endswith(".localhost"):
        raise InvalidUrlError("Links to local addresses are not allowed.")

    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            ascii_host = host.encode("idna").decode("ascii")
        except UnicodeError as exc:
            raise InvalidUrlError("That host name is not valid.") from exc
        try:
            infos = resolver(ascii_host, None)
        except OSError as exc:
            raise InvalidUrlError("That host name could not be resolved.") from exc
        addresses = []
        for info in infos:
            address = str(info[4][0]).split("%", 1)[0]
            try:
                addresses.append(ipaddress.ip_address(address))
            except ValueError:
                continue

    if not addresses:
        raise InvalidUrlError("That host name could not be resolved.")
    if any(not address.is_global for address in addresses):
        raise InvalidUrlError("Links to private or local addresses are not allowed.")


def _probe_duration(path: Path) -> float | None:
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        return None
    try:
        result = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    try:
        value = float(result.stdout.strip())
    except ValueError:
        return None
    return value if value > 0 else None


def _duration_seconds(value: float | None) -> int | None:
    return max(1, round(value)) if value else None


def _plan_segment_seconds(
    duration: float,
    total_bytes: int,
    max_bytes: int,
    *,
    safety: float = 0.9,
) -> float:
    if duration <= 0 or total_bytes <= 0 or max_bytes <= 0:
        raise ValueError("duration, total_bytes and max_bytes must be positive")
    return max(1.0, duration * (max_bytes * safety) / total_bytes)


def split_media(
    path: Path,
    *,
    max_bytes: int,
    audio: bool,
    workdir: Path,
    duration: float | None = None,
) -> list[MediaPart]:
    """Split a media file into playable parts no larger than *max_bytes*."""
    total_bytes = path.stat().st_size
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise FileTooLargeError(
            f"The file is {human_size(total_bytes)}, but ffmpeg is not available to split it."
        )

    total_duration = duration or _probe_duration(path)
    if not total_duration or total_duration <= 0:
        raise FileTooLargeError(
            f"The file is {human_size(total_bytes)}, but its duration could not be "
            "determined, so it cannot be split automatically."
        )

    if audio:
        extension, segment_format = "mp3", "mp3"
    elif path.suffix.lower() in {".webm"}:
        extension, segment_format = "webm", "webm"
    elif path.suffix.lower() in {".mkv"}:
        extension, segment_format = "mkv", "matroska"
    else:
        extension, segment_format = "mp4", "mp4"
    parts_dir = workdir / "parts"
    target = _plan_segment_seconds(total_duration, total_bytes, max_bytes)
    logger.info(
        "Splitting %s (%s, %.1fs) into parts under %s",
        path.name,
        human_size(total_bytes),
        total_duration,
        human_size(max_bytes),
    )

    last_error = ""
    for attempt in range(4):
        shutil.rmtree(parts_dir, ignore_errors=True)
        parts_dir.mkdir(parents=True, exist_ok=True)
        pattern = parts_dir / f"part_%04d.{extension}"
        command = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-y",
            "-i",
            str(path),
            "-c",
            "copy",
            "-f",
            "segment",
            "-segment_time",
            f"{target:.3f}",
            "-segment_start_number",
            "1",
            "-reset_timestamps",
            "1",
        ]
        command += ["-segment_format", segment_format]
        if segment_format == "mp4":
            command += ["-segment_format_options", "movflags=+faststart"]
        command.append(str(pattern))

        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=7200,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise FileTooLargeError(
                "Splitting the file timed out. Try a lower quality or a local Bot API server."
            ) from exc

        if result.returncode != 0:
            lines = [line for line in (result.stderr or "").splitlines() if line.strip()]
            last_error = lines[-1][:200] if lines else "ffmpeg failed"
            logger.warning("ffmpeg split attempt %d failed: %s", attempt + 1, last_error)
            target *= 0.7
            continue

        files = sorted(parts_dir.glob(f"part_*.{extension}"))
        if not files:
            last_error = "ffmpeg produced no parts"
            target *= 0.7
            continue

        oversized = [
            item
            for item in files
            if item.stat().st_size == 0 or item.stat().st_size > max_bytes
        ]
        if oversized:
            last_error = f"{len(oversized)} part(s) exceeded {human_size(max_bytes)}"
            logger.info("Split attempt %d produced oversized parts; retrying", attempt + 1)
            target *= 0.7
            continue

        parts = [
            MediaPart(path=item, duration=_duration_seconds(_probe_duration(item)))
            for item in files
        ]
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logger.debug("Could not remove original %s", path, exc_info=True)
        logger.info("Split %s into %d parts", path.name, len(parts))
        return parts

    shutil.rmtree(parts_dir, ignore_errors=True)
    logger.warning("Could not split %s: %s", path.name, last_error)
    raise FileTooLargeError(
        f"The file is {human_size(total_bytes)}, but it could not be split under "
        f"{human_size(max_bytes)}. Try a lower quality or a local Bot API server."
    )


class Downloader:
    def __init__(
        self,
        settings: Settings,
        *,
        ydl_factory: Callable[[dict[str, Any]], Any] = yt_dlp.YoutubeDL,
        url_validator: Callable[[str], None] = ensure_public_url,
        splitter: Callable[..., list[MediaPart]] = split_media,
    ) -> None:
        self._settings = settings
        self._ydl_factory = ydl_factory
        self._validate_url = url_validator
        self._splitter = splitter

    async def download(
        self,
        url: str,
        *,
        audio: bool,
        workdir: Path,
        max_height: int | None = None,
        on_progress: Callable[[str], None] | None = None,
    ) -> Media:
        return await asyncio.to_thread(
            self._download_sync, url, audio, workdir, max_height, on_progress
        )

    def _download_sync(
        self,
        url: str,
        audio: bool,
        workdir: Path,
        max_height: int | None,
        on_progress: Callable[[str], None] | None,
    ) -> Media:
        self._validate_url(url)
        options = self.build_options(
            audio=audio, workdir=workdir, max_height=max_height, on_progress=on_progress
        )

        try:
            with self._ydl_factory(options) as ydl:
                probe = ydl.extract_info(url, download=False)
                self._ensure_single_item(probe)

                info = ydl.extract_info(url, download=True)
                self._ensure_single_item(info)
                try:
                    path = self._locate_file(info, ydl, workdir, audio=audio)
                except DownloadFailedError:
                    if self._settings.split_large_files:
                        limit = human_size(self._settings.max_download_bytes)
                        hint = (
                            f"It may be larger than the {limit} download limit. "
                            "Raise MAX_DOWNLOAD_SIZE or try a lower quality."
                        )
                    else:
                        limit = human_size(self._settings.max_upload_bytes)
                        hint = (
                            f"It may be larger than the {limit} upload limit. "
                            "Try a lower quality or enable SPLIT_LARGE_FILES."
                        )
                    raise FileTooLargeError(
                        f"The download finished without a file. {hint} "
                        "The site may also have refused it."
                    ) from None
        except DownloaderError:
            raise
        except YtDlpDownloadError as exc:
            raise self._translate_error(exc) from exc
        except OSError as exc:
            raise DownloadFailedError(f"Could not save the downloaded file: {exc}") from exc

        if not path.is_file():
            raise DownloadFailedError("The download finished but no file was found.")
        size = path.stat().st_size
        if size == 0:
            raise DownloadFailedError("The downloaded file is empty.")
        if self._settings.split_large_files and size > self._settings.max_download_bytes:
            raise FileTooLargeError(
                f"The file is {human_size(size)}, but the download limit is "
                f"{human_size(self._settings.max_download_bytes)}. "
                "Raise MAX_DOWNLOAD_SIZE or try a lower quality."
            )
        requested = info.get("requested_downloads") or []
        selected = requested[0] if requested and isinstance(requested[0], dict) else {}

        def as_int(value: Any) -> int | None:
            return int(value) if isinstance(value, (int, float)) else None

        duration = as_int(selected.get("duration")) or as_int(info.get("duration"))
        title = (info.get("title") or path.stem).strip() or path.stem

        parts: tuple[MediaPart, ...]
        if size > self._settings.max_upload_bytes:
            if not self._settings.split_large_files:
                raise FileTooLargeError(
                    f"The file is {human_size(size)}, but the upload limit is "
                    f"{human_size(self._settings.max_upload_bytes)}. Try a lower quality."
                )
            if on_progress is not None:
                on_progress("✂️ Splitting large file…")
            try:
                split_parts = self._splitter(
                    path,
                    max_bytes=self._settings.max_upload_bytes,
                    audio=audio,
                    workdir=workdir,
                    duration=duration,
                )
            except DownloaderError:
                raise
            except Exception as exc:
                logger.exception("Unexpected error while splitting %s", path)
                raise DownloadFailedError("The file could not be split for upload.") from exc

            if not split_parts:
                raise FileTooLargeError("The file could not be split for upload.")
            for part in split_parts:
                if (
                    not part.path.is_file()
                    or part.path.stat().st_size == 0
                    or part.path.stat().st_size > self._settings.max_upload_bytes
                ):
                    raise FileTooLargeError(
                        f"The file is {human_size(size)}, but it could not be split under "
                        f"{human_size(self._settings.max_upload_bytes)}."
                    )
            parts = tuple(split_parts)
        else:
            parts = (MediaPart(path=path, duration=duration),)

        return Media(
            parts=parts,
            title=title,
            is_audio=audio,
            width=as_int(selected.get("width")) or as_int(info.get("width")),
            height=as_int(selected.get("height")) or as_int(info.get("height")),
            uploader=(info.get("uploader") or info.get("channel") or None),
        )

    def build_options(
        self,
        *,
        audio: bool,
        workdir: Path,
        max_height: int | None = None,
        on_progress: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        settings = self._settings
        options: dict[str, Any] = {
            "outtmpl": str(workdir / "%(title).120B [%(id)s].%(ext)s"),
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "color": "never",
            "cachedir": False,
            "restrictfilenames": True,
            "windowsfilenames": True,
            "overwrites": True,
            "socket_timeout": settings.socket_timeout,
            "retries": 3,
            "fragment_retries": 3,
            "concurrent_fragment_downloads": 4,
            "max_filesize": (
                settings.max_download_bytes
                if settings.split_large_files
                else settings.max_upload_bytes
            ),
        }

        if settings.cookies_file is not None:
            options["cookiefile"] = str(settings.cookies_file)
        if settings.proxy:
            options["proxy"] = settings.proxy

        if audio:
            options["format"] = "bestaudio[ext=m4a]/bestaudio/best"
            options["postprocessors"] = [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "192",
                }
            ]
        else:
            height = resolve_video_height(max_height, settings.max_video_height)
            cap = f"[height<={height}]" if height else ""
            fallback = f"b{cap}/b" if cap else "b"
            options["format"] = (
                f"bv*[vcodec^=avc1]{cap}+ba[ext=m4a]/"
                f"bv*[ext=mp4]{cap}+ba[ext=m4a]/"
                f"b[ext=mp4]{cap}/"
                f"bv*{cap}+ba/{fallback}"
            )
            options["merge_output_format"] = "mp4"

        if on_progress is not None:
            last_report = {"at": 0.0}

            def progress_hook(data: dict[str, Any]) -> None:
                now = time.monotonic()
                if data.get("status") != "finished" and now - last_report["at"] < 1.0:
                    return
                last_report["at"] = now
                text = format_progress(data)
                if text:
                    on_progress(text)

            options["progress_hooks"] = [progress_hook]

        return options

    @staticmethod
    def _ensure_single_item(info: Any) -> None:
        if not isinstance(info, dict):
            raise DownloadFailedError("That link could not be read.")
        if info.get("_type") == "playlist" or info.get("entries") is not None:
            raise PlaylistNotSupportedError(
                "Playlists and channels are not supported. Send a link to a single video."
            )

    @staticmethod
    def _locate_file(
        info: dict[str, Any],
        ydl: Any,
        workdir: Path,
        *,
        audio: bool,
    ) -> Path:
        for key in ("filepath", "_filename"):
            candidate = info.get(key)
            if candidate and Path(candidate).is_file():
                return Path(candidate)

        for entry in info.get("requested_downloads") or []:
            candidate = entry.get("filepath") or entry.get("_filename")
            if candidate and Path(candidate).is_file():
                return Path(candidate)

        try:
            prepared = Path(ydl.prepare_filename(info))
        except Exception:  # yt-dlp can raise on malformed metadata
            prepared = None
        if prepared is not None:
            candidates = [prepared]
            if audio:
                candidates.append(prepared.with_suffix(".mp3"))
            for candidate in candidates:
                if candidate.is_file():
                    return candidate

        files = [
            item
            for item in workdir.rglob("*")
            if item.is_file() and not item.name.endswith((".part", ".ytdl", ".temp"))
        ]
        if not files:
            raise DownloadFailedError("The download finished but no file was produced.")
        return max(files, key=lambda item: item.stat().st_size)

    def _translate_error(self, error: YtDlpDownloadError) -> DownloaderError:
        message = _ANSI_RE.sub("", str(error))
        message = re.sub(r"^ERROR:\s*", "", message, flags=re.IGNORECASE).strip()
        lower = message.lower()

        if "max-filesize" in lower or ("filesize" in lower and "larger than" in lower):
            if self._settings.split_large_files:
                return FileTooLargeError(
                    f"The file is larger than the "
                    f"{human_size(self._settings.max_download_bytes)} download limit. "
                    "Raise MAX_DOWNLOAD_SIZE or try a lower quality."
                )
            return FileTooLargeError(
                f"That file is larger than the {human_size(self._settings.max_upload_bytes)} "
                "upload limit. Try a lower quality."
            )
        if "ffmpeg" in lower:
            return DownloadFailedError(
                "This download needs ffmpeg, which is not available on the server."
            )
        if "unsupported url" in lower:
            return DownloadFailedError("That site is not supported by yt-dlp.")
        if "sign in" in lower or ("confirm you" in lower and "bot" in lower):
            return DownloadFailedError(
                "The site requires a signed-in session. "
                "Ask the operator to configure COOKIES_FILE."
            )
        if "private video" in lower or "video unavailable" in lower:
            return DownloadFailedError("That video is unavailable or private.")

        detail = message.splitlines()[0] if message else "Unknown error."
        return DownloadFailedError(f"Download failed: {detail[:250]}")
