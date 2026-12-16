import asyncio
import socket
from dataclasses import replace
from pathlib import Path

import pytest
import yt_dlp
from yt_dlp.networking.exceptions import TransportError

from app.downloader import (
    Downloader,
    DownloadFailedError,
    FileTooLargeError,
    InvalidUrlError,
    MediaPart,
    PlaylistNotSupportedError,
    _guarded_create_connection,
    _guarded_ytdlp_create_connection,
    _plan_segment_seconds,
    ensure_public_url,
    split_media,
)


def make_fake_ydl(
    probe,
    *,
    payload=b"x" * 100,
    error=None,
    requested_downloads=True,
    filename="sample.mp4",
    merged_filename=None,
    write_file=True,
):
    class FakeYDL:
        def __init__(self, options):
            self.options = options
            self.workdir = Path(options["outtmpl"]).parent
            self.path = self.workdir / filename
            self.download_calls = 0

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return False

        def extract_info(self, url, download=False):
            if error is not None:
                raise error
            if not download:
                return probe
            self.download_calls += 1
            if write_file:
                self.path.write_bytes(payload)
            hook = (self.options.get("progress_hooks") or [None])[0]
            if write_file and hook is not None:
                hook(
                    {
                        "status": "downloading",
                        "downloaded_bytes": 50,
                        "total_bytes": 100,
                        "speed": 1024,
                        "eta": 1,
                    }
                )
                hook({"status": "finished"})
            info = dict(probe)
            if requested_downloads:
                info["requested_downloads"] = [{"filepath": str(self.path)}]
            if merged_filename:
                merged = self.workdir / merged_filename
                merged.write_bytes(payload)
                info["filepath"] = str(merged)
            return info

        def prepare_filename(self, info):
            return str(self.path)

    return FakeYDL


def run_download(settings, factory, *, audio=False, workdir, **kwargs):
    downloader = Downloader(settings, ydl_factory=factory, url_validator=lambda url: None)
    return asyncio.run(
        downloader.download(
            "https://example.com/watch?v=1",
            audio=audio,
            workdir=workdir,
            **kwargs,
        )
    )


def test_download_returns_media(settings, tmp_path):
    workdir = tmp_path / "work"
    workdir.mkdir()
    factory = make_fake_ydl(
        {
            "title": "My Video",
            "duration": 12.5,
            "width": 1280,
            "height": 720,
            "uploader": "Someone",
        }
    )

    media = run_download(settings, factory, workdir=workdir)

    assert media.title == "My Video"
    assert media.path.read_bytes() == b"x" * 100
    assert media.is_audio is False
    assert media.duration == 12
    assert media.width == 1280
    assert media.height == 720
    assert media.uploader == "Someone"


def test_download_audio(settings, tmp_path):
    workdir = tmp_path / "work"
    workdir.mkdir()
    factory = make_fake_ydl({"title": "A Song"}, filename="sample.mp3")

    media = run_download(settings, factory, audio=True, workdir=workdir)

    assert media.is_audio is True
    assert media.path.name == "sample.mp3"


def test_download_finds_file_without_requested_downloads(settings, tmp_path):
    workdir = tmp_path / "work"
    workdir.mkdir()
    factory = make_fake_ydl({"title": "Fallback"}, requested_downloads=False)

    media = run_download(settings, factory, workdir=workdir)

    assert media.path.name == "sample.mp4"


def test_download_prefers_merged_file(settings, tmp_path):
    workdir = tmp_path / "work"
    workdir.mkdir()
    factory = make_fake_ydl(
        {"title": "Merged"}, filename="video-only.mp4", merged_filename="merged.mp4"
    )

    media = run_download(settings, factory, workdir=workdir)

    assert media.path.name == "merged.mp4"


def test_download_rejects_playlists(settings, tmp_path):
    workdir = tmp_path / "work"
    workdir.mkdir()
    factory = make_fake_ydl({"_type": "playlist", "entries": [{"id": "1"}]})

    with pytest.raises(PlaylistNotSupportedError):
        run_download(settings, factory, workdir=workdir)


def test_download_rejects_files_over_the_limit(settings, tmp_path):
    workdir = tmp_path / "work"
    workdir.mkdir()
    factory = make_fake_ydl({"title": "Big"}, payload=b"x" * 2048)
    small_limit = replace(
        settings, max_upload_bytes=1024, max_download_bytes=4096, split_large_files=False
    )

    with pytest.raises(FileTooLargeError, match="upload limit"):
        run_download(small_limit, factory, workdir=workdir)


def test_download_splits_large_file(settings, tmp_path):
    workdir = tmp_path / "work"
    workdir.mkdir()
    factory = make_fake_ydl({"title": "Big"}, payload=b"x" * 2048)
    small_limit = replace(settings, max_upload_bytes=1024, max_download_bytes=4096)

    def splitter(path, *, max_bytes, audio, workdir, duration):
        parts = []
        for number in range(1, 3):
            part = workdir / f"part_{number}.mp4"
            part.write_bytes(b"x" * 1000)
            parts.append(MediaPart(part, 5))
        return parts

    downloader = Downloader(
        small_limit,
        ydl_factory=factory,
        url_validator=lambda url: None,
        splitter=splitter,
    )
    updates = []
    media = asyncio.run(
        downloader.download(
            "https://example.com/v",
            audio=False,
            workdir=workdir,
            on_progress=updates.append,
        )
    )

    assert [part.path.name for part in media.parts] == ["part_1.mp4", "part_2.mp4"]
    assert media.path.name == "part_1.mp4"
    assert media.duration is None
    assert any("Splitting" in update for update in updates)


def test_download_rejects_oversized_split_parts(settings, tmp_path):
    workdir = tmp_path / "work"
    workdir.mkdir()
    factory = make_fake_ydl({"title": "Big"}, payload=b"x" * 2048)
    small_limit = replace(settings, max_upload_bytes=1024, max_download_bytes=4096)

    def splitter(path, *, max_bytes, audio, workdir, duration):
        part = workdir / "part_1.mp4"
        part.write_bytes(b"x" * 2048)
        return [MediaPart(part, 5)]

    downloader = Downloader(
        small_limit,
        ydl_factory=factory,
        url_validator=lambda url: None,
        splitter=splitter,
    )

    with pytest.raises(FileTooLargeError, match="could not be split"):
        asyncio.run(
            downloader.download("https://example.com/v", audio=False, workdir=workdir)
        )


def test_download_rejects_files_over_the_download_limit(settings, tmp_path):
    workdir = tmp_path / "work"
    workdir.mkdir()
    factory = make_fake_ydl({"title": "Big"}, payload=b"x" * 2048)
    limits = replace(
        settings, max_upload_bytes=1024, max_download_bytes=1500, split_large_files=True
    )

    with pytest.raises(FileTooLargeError, match="download limit"):
        run_download(limits, factory, workdir=workdir)


def test_download_reports_missing_file_as_possible_size_abort(settings, tmp_path):
    workdir = tmp_path / "work"
    workdir.mkdir()
    factory = make_fake_ydl({"title": "Missing"}, write_file=False)

    with pytest.raises(FileTooLargeError, match="without a file"):
        run_download(settings, factory, workdir=workdir)


def test_download_maps_yt_dlp_size_error(settings, tmp_path):
    workdir = tmp_path / "work"
    workdir.mkdir()
    factory = make_fake_ydl(
        {"title": "Big"},
        error=yt_dlp.utils.DownloadError(
            "ERROR: File is larger than max-filesize (200 bytes > 100 bytes)"
        ),
    )

    with pytest.raises(FileTooLargeError):
        run_download(settings, factory, workdir=workdir)


def test_download_maps_sign_in_errors(settings, tmp_path):
    workdir = tmp_path / "work"
    workdir.mkdir()
    factory = make_fake_ydl(
        {"title": "Video"},
        error=yt_dlp.utils.DownloadError(
            "ERROR: Sign in to confirm you're not a bot"
        ),
    )

    with pytest.raises(DownloadFailedError, match="COOKIES_FILE"):
        run_download(settings, factory, workdir=workdir)


def test_download_strips_ansi_codes_from_errors(settings, tmp_path):
    workdir = tmp_path / "work"
    workdir.mkdir()
    factory = make_fake_ydl(
        {"title": "Video"},
        error=yt_dlp.utils.DownloadError(
            "\x1b[0;31mERROR:\x1b[0m Unsupported URL: https://example.com/x"
        ),
    )

    with pytest.raises(DownloadFailedError, match="not supported"):
        run_download(settings, factory, workdir=workdir)


def test_download_maps_ffmpeg_error(settings, tmp_path):
    workdir = tmp_path / "work"
    workdir.mkdir()
    factory = make_fake_ydl(
        {"title": "Video"},
        error=yt_dlp.utils.DownloadError("ERROR: ffmpeg not found. Please install ffmpeg"),
    )

    with pytest.raises(DownloadFailedError, match="ffmpeg"):
        run_download(settings, factory, workdir=workdir)


def test_download_uses_selected_format_metadata(settings, tmp_path):
    workdir = tmp_path / "work"
    workdir.mkdir()
    factory = make_fake_ydl(
        {"title": "Video", "duration": 100, "width": 1920, "height": 1080}
    )
    downloader = Downloader(settings, ydl_factory=factory, url_validator=lambda url: None)
    original = factory.extract_info

    def extract_info(self, url, download=False):
        info = original(self, url, download)
        if download:
            info["requested_downloads"][0].update(
                {"duration": 10, "width": 1280, "height": 720}
            )
        return info

    factory.extract_info = extract_info

    media = asyncio.run(
        downloader.download("https://example.com/v", audio=False, workdir=workdir)
    )

    assert (media.duration, media.width, media.height) == (10, 1280, 720)


def test_download_reports_progress(settings, tmp_path):
    workdir = tmp_path / "work"
    workdir.mkdir()
    factory = make_fake_ydl({"title": "Progress"})
    updates = []

    run_download(settings, factory, workdir=workdir, on_progress=updates.append)

    assert updates
    assert updates[0].startswith("⬇️ Downloading")


def test_video_options(settings, tmp_path):
    downloader = Downloader(settings)
    options = downloader.build_options(audio=False, workdir=tmp_path)

    assert options["merge_output_format"] == "mp4"
    assert "[height<=720]" in options["format"]
    assert "/b/b" not in options["format"]
    assert options["max_filesize"] == settings.max_download_bytes
    assert "postprocessors" not in options
    assert options["noplaylist"] is True


def test_video_options_without_splitting(settings, tmp_path):
    downloader = Downloader(replace(settings, split_large_files=False))
    options = downloader.build_options(audio=False, workdir=tmp_path)

    assert options["max_filesize"] == settings.max_upload_bytes


def test_video_options_without_height_cap(settings, tmp_path):
    downloader = Downloader(replace(settings, max_video_height=0))
    options = downloader.build_options(audio=False, workdir=tmp_path)

    assert "[height<=" not in options["format"]


def test_video_options_use_selected_height(settings, tmp_path):
    downloader = Downloader(settings)
    options = downloader.build_options(audio=False, workdir=tmp_path, max_height=480)

    assert "[height<=480]" in options["format"]
    assert "[height<=720]" not in options["format"]


def test_video_options_allow_height_above_the_default_cap(settings, tmp_path):
    downloader = Downloader(settings)
    options = downloader.build_options(audio=False, workdir=tmp_path, max_height=1080)

    assert "[height<=1080]" in options["format"]
    assert "[height<=720]" not in options["format"]


def test_download_passes_selected_height(settings, tmp_path):
    workdir = tmp_path / "work"
    workdir.mkdir()
    seen: list[str] = []
    base = make_fake_ydl({"title": "Selected"})

    class CapturingYDL(base):
        def __init__(self, options):
            super().__init__(options)
            seen.append(options["format"])

    run_download(settings, CapturingYDL, workdir=workdir, max_height=480)

    assert seen
    assert "[height<=480]" in seen[0]


def test_audio_options(settings, tmp_path):
    downloader = Downloader(settings)
    options = downloader.build_options(audio=True, workdir=tmp_path)

    assert options["format"].startswith("bestaudio")
    assert options["postprocessors"] == [
        {
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": "192",
        }
    ]


def test_options_include_cookies_and_proxy(settings, tmp_path):
    cookies = tmp_path / "cookies.txt"
    cookies.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    custom = replace(settings, cookies_file=cookies, proxy="http://proxy:8080")
    downloader = Downloader(custom)

    options = downloader.build_options(audio=False, workdir=tmp_path)

    assert options["cookiefile"] == str(cookies)
    assert options["proxy"] == "http://proxy:8080"


def test_split_media_requires_ffmpeg(tmp_path, monkeypatch):
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"x" * 100)
    monkeypatch.setattr("app.downloader.shutil.which", lambda name: None)

    with pytest.raises(FileTooLargeError, match="ffmpeg"):
        split_media(path, max_bytes=10, audio=False, workdir=tmp_path)


def test_split_media_requires_duration(tmp_path, monkeypatch):
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"x" * 100)
    monkeypatch.setattr("app.downloader.shutil.which", lambda name: "/usr/bin/ffmpeg")
    monkeypatch.setattr("app.downloader._probe_duration", lambda path: None)

    with pytest.raises(FileTooLargeError, match="duration"):
        split_media(path, max_bytes=10, audio=False, workdir=tmp_path)


def test_plan_segment_seconds_uses_size_ratio():
    assert _plan_segment_seconds(100, 1000, 100) == pytest.approx(9.0)


def test_plan_segment_seconds_has_minimum():
    assert _plan_segment_seconds(10, 1000, 1) == 1.0


@pytest.mark.parametrize(("duration", "total", "limit"), [(0, 10, 5), (10, 0, 5), (10, 10, 0)])
def test_plan_segment_seconds_rejects_invalid_inputs(duration, total, limit):
    with pytest.raises(ValueError):
        _plan_segment_seconds(duration, total, limit)


def test_public_url_accepts_public_addresses():
    def resolver(host, port):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]

    ensure_public_url("https://example.com/watch?v=1", resolver=resolver)


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com/file",
        "file:///etc/passwd",
        "http://localhost:8080/video",
        "http://127.0.0.1/video",
        "http://10.0.0.5/video",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/video",
    ],
)
def test_public_url_rejects_private_and_local_targets(url):
    with pytest.raises(InvalidUrlError):
        ensure_public_url(url)


def test_public_url_encodes_internationalized_hostnames():
    seen = {}

    def resolver(host, port):
        seen["host"] = host
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]

    ensure_public_url("https://bücher.example/video", resolver=resolver)

    assert seen["host"].startswith("xn--")


def test_public_url_rejects_hosts_resolving_to_private_addresses():
    def resolver(host, port):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.1.20", 0))]

    with pytest.raises(InvalidUrlError, match="private"):
        ensure_public_url("https://internal.example.com/video", resolver=resolver)


def test_public_url_rejects_unresolvable_hosts():
    def resolver(host, port):
        raise socket.gaierror("not found")

    with pytest.raises(InvalidUrlError, match="resolved"):
        ensure_public_url("https://missing.example.com/video", resolver=resolver)


def _resolver(*addresses):
    def resolve(host, port):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 0)) for address in addresses]

    return resolve


@pytest.mark.parametrize(
    "address",
    ["127.0.0.1", "169.254.169.254", "10.0.0.5", "192.168.1.20", "0.0.0.0", "::1"],
)
def test_connection_guard_rejects_private_and_local_addresses(monkeypatch, address):
    connects = []
    monkeypatch.setattr(
        "app.downloader._REAL_CREATE_CONNECTION",
        lambda *args, **kwargs: connects.append(args),
    )

    with pytest.raises(InvalidUrlError, match="private or local"):
        _guarded_create_connection(("rebind.example.com", 80), 5, resolver=_resolver(address))

    assert connects == []


@pytest.mark.parametrize("host", ["localhost", "bot.localhost", "127.0.0.1", "::1"])
def test_connection_guard_rejects_local_hosts(host):
    with pytest.raises(InvalidUrlError, match="private or local"):
        _guarded_create_connection((host, 80), 5, resolver=_resolver("93.184.216.34"))


def test_connection_guard_rejects_unresolvable_hosts(monkeypatch):
    def resolver(host, port):
        raise socket.gaierror("not found")

    monkeypatch.setattr(
        "app.downloader._REAL_CREATE_CONNECTION", lambda *args, **kwargs: pytest.fail("connected")
    )

    with pytest.raises(InvalidUrlError, match="private or local"):
        _guarded_create_connection(("missing.example.com", 80), 5, resolver=resolver)


def test_connection_guard_rejection_survives_ytdlp_error_handling():
    with pytest.raises(InvalidUrlError) as excinfo:
        _guarded_create_connection(("127.0.0.1", 80), 5)

    assert isinstance(excinfo.value, TransportError)
    assert str(excinfo.value) == "Links to private or local addresses are not allowed."


def test_connection_guard_allows_public_addresses(monkeypatch):
    sentinel = object()
    connects = []

    def fake_create_connection(address, timeout=None, source_address=None, *, all_errors=False):
        connects.append((address, timeout, source_address, all_errors))
        return sentinel

    monkeypatch.setattr("app.downloader._REAL_CREATE_CONNECTION", fake_create_connection)

    result = _guarded_create_connection(
        ("example.com", 443),
        7,
        ("127.0.0.1", 0),
        resolver=_resolver("93.184.216.34"),
    )

    assert result is sentinel
    assert connects == [(("93.184.216.34", 443), 7, ("127.0.0.1", 0), False)]


def test_connection_guard_resolves_once_and_connects_to_the_validated_ip(monkeypatch):
    sentinel = object()
    lookups = []
    connects = []

    def resolver(host, port):
        lookups.append(host)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]

    def fake_create_connection(address, *args, **kwargs):
        connects.append(address)
        return sentinel

    monkeypatch.setattr("app.downloader._REAL_CREATE_CONNECTION", fake_create_connection)

    result = _guarded_create_connection(("rebind.example.com", 443), 5, resolver=resolver)

    assert result is sentinel
    assert lookups == ["rebind.example.com"]
    assert connects == [("93.184.216.34", 443)]


def test_connection_guard_cannot_be_rebound_between_lookups(monkeypatch):
    sentinel = object()
    lookups = []
    connects = []

    def resolver(host, port):
        lookups.append(host)
        address = "93.184.216.34" if len(lookups) == 1 else "127.0.0.1"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 0))]

    def fake_create_connection(address, timeout=None, source_address=None, **kwargs):
        # The real create_connection would resolve the host name again here.
        if address[0] == "rebind.example.com":
            raise AssertionError("host name reached the socket layer")
        connects.append(address)
        return sentinel

    monkeypatch.setattr("app.downloader._REAL_CREATE_CONNECTION", fake_create_connection)

    result = _guarded_create_connection(("rebind.example.com", 443), 5, resolver=resolver)

    assert result is sentinel
    assert len(lookups) == 1
    assert connects == [("93.184.216.34", 443)]


def test_ytdlp_connection_wrapper_pins_the_validated_ip():
    sentinel = object()
    connects = []

    def original(address, timeout=None, source_address=None, **kwargs):
        connects.append(address)
        return sentinel

    guarded = _guarded_ytdlp_create_connection(original, resolver=_resolver("93.184.216.34"))

    assert guarded(("example.com", 443), 5) is sentinel
    assert connects == [("93.184.216.34", 443)]


def test_connection_guard_falls_back_to_the_next_validated_address(monkeypatch):
    sentinel = object()
    connects = []

    def resolver(host, port):
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.35", 0)),
        ]

    def fake_create_connection(address, *args, **kwargs):
        connects.append(address)
        if len(connects) == 1:
            raise OSError("unreachable")
        return sentinel

    monkeypatch.setattr("app.downloader._REAL_CREATE_CONNECTION", fake_create_connection)

    result = _guarded_create_connection(("example.com", 443), 5, resolver=resolver)

    assert result is sentinel
    assert connects == [("93.184.216.34", 443), ("93.184.216.35", 443)]


def test_connection_guard_raises_the_last_connect_error(monkeypatch):
    def fake_create_connection(address, *args, **kwargs):
        raise OSError(f"unreachable {address[0]}")

    monkeypatch.setattr("app.downloader._REAL_CREATE_CONNECTION", fake_create_connection)

    resolver = _resolver("93.184.216.34", "93.184.216.35")

    with pytest.raises(OSError, match="unreachable 93.184.216.35"):
        _guarded_create_connection(("example.com", 443), 5, resolver=resolver)


def test_translate_error_redacts_url_credentials(settings):
    proxy = "http://proxyuser:proxypass@proxy.example:8080"
    downloader = Downloader(replace(settings, proxy=proxy), url_validator=lambda url: None)
    error = yt_dlp.utils.DownloadError(
        "ERROR: unable to download https://alice:hunter2@example.com/v: "
        f"tunnel through {proxy} failed"
    )

    message = str(downloader._translate_error(error))

    assert "hunter2" not in message
    assert "alice" not in message
    assert "proxypass" not in message
    assert "https://***@example.com/v" in message
    assert message.startswith("Download failed: ")


def test_translate_error_keeps_urls_without_credentials(settings):
    downloader = Downloader(settings, url_validator=lambda url: None)
    error = yt_dlp.utils.DownloadError(
        "ERROR: unable to download https://example.com/v: connection timed out"
    )

    message = str(downloader._translate_error(error))

    assert "https://example.com/v" in message


def test_translate_error_redacts_before_truncating(settings):
    downloader = Downloader(settings, url_validator=lambda url: None)
    error = yt_dlp.utils.DownloadError(
        "ERROR: " + "x" * 240 + " https://bob:swordfish@example.com/v"
    )

    message = str(downloader._translate_error(error))

    assert "swordfish" not in message
    assert len(message) <= len("Download failed: ") + 250


def test_download_patches_connections_during_the_network_phase(settings, tmp_path):
    workdir = tmp_path / "work"
    workdir.mkdir()
    original = socket.create_connection
    seen = {}
    base = make_fake_ydl({"title": "Guarded"})

    class CheckingYDL(base):
        def extract_info(self, url, download=False):
            seen["patched"] = socket.create_connection is not original
            return super().extract_info(url, download=download)

    run_download(settings, CheckingYDL, workdir=workdir)

    assert seen["patched"] is True
    assert socket.create_connection is original


def test_download_maps_guard_rejection_to_invalid_url(settings, tmp_path):
    workdir = tmp_path / "work"
    workdir.mkdir()
    factory = make_fake_ydl(
        {"title": "Blocked"},
        error=yt_dlp.utils.DownloadError(
            "ERROR: Links to private or local addresses are not allowed."
        ),
    )

    with pytest.raises(InvalidUrlError, match="private or local"):
        run_download(settings, factory, workdir=workdir)
