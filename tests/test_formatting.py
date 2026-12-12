import pytest

from app.formatting import (
    QUALITY_HEIGHTS,
    extract_url,
    format_duration,
    format_progress,
    human_size,
    resolve_video_height,
    truncate,
    video_quality_heights,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0, "0 B"),
        (512, "512 B"),
        (1024, "1.0 KiB"),
        (1536, "1.5 KiB"),
        (50 * 1024**2, "50.0 MiB"),
        (2 * 1024**3, "2.0 GiB"),
    ],
)
def test_human_size(value, expected):
    assert human_size(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, ""), (0, "0:00"), (65, "1:05"), (3600, "1:00:00"), (3661, "1:01:01")],
)
def test_format_duration(value, expected):
    assert format_duration(value) == expected


def test_truncate():
    assert truncate("short", 10) == "short"
    assert truncate("a long title", 6) == "a lon…"
    assert truncate("abc", 1) == "a"


def test_video_quality_heights_without_cap():
    assert video_quality_heights(0) == list(QUALITY_HEIGHTS)
    assert video_quality_heights(None) == list(QUALITY_HEIGHTS)


def test_video_quality_heights_always_include_the_highest_steps():
    assert video_quality_heights(720) == list(QUALITY_HEIGHTS)
    assert video_quality_heights(720)[:4] == [4320, 2160, 1440, 1080]


def test_video_quality_heights_include_non_standard_cap():
    assert video_quality_heights(900) == [4320, 2160, 1440, 1080, 900, 720, 480, 360, 240]


def test_video_quality_heights_below_smallest_step():
    assert video_quality_heights(144) == [4320, 2160, 1440, 1080, 720, 480, 360, 240, 144]


@pytest.mark.parametrize(
    ("requested", "cap", "expected"),
    [
        (None, 720, 720),
        (None, 0, None),
        (480, 720, 480),
        (1080, 720, 1080),
        (2160, 720, 2160),
        (1080, 0, 1080),
        (0, 720, 1),
    ],
)
def test_resolve_video_height(requested, cap, expected):
    assert resolve_video_height(requested, cap) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("check https://youtu.be/abc.", "https://youtu.be/abc"),
        ("https://example.com/a_(b)", "https://example.com/a_(b)"),
        ("(https://example.com/watch?v=1)", "https://example.com/watch?v=1"),
        ("https://example.com/path?q=1, then more", "https://example.com/path?q=1"),
        ("no link here", None),
        ("ftp://example.com/file", None),
        (None, None),
    ],
)
def test_extract_url(text, expected):
    assert extract_url(text) == expected


def test_format_progress_with_total():
    text = format_progress(
        {
            "status": "downloading",
            "downloaded_bytes": 5 * 1024**2,
            "total_bytes": 10 * 1024**2,
            "speed": 1024**2,
            "eta": 5,
        }
    )

    assert text == "⬇️ Downloading · 50% · 5.0 MiB / 10.0 MiB · 1.0 MiB/s · ETA 0:05"


def test_format_progress_without_total():
    text = format_progress(
        {"status": "downloading", "downloaded_bytes": 2048, "speed": None}
    )

    assert text == "⬇️ Downloading · 2.0 KiB"


def test_format_progress_processing_and_other_statuses():
    assert format_progress({"status": "finished"}) == "🔧 Processing the file…"
    assert format_progress({"status": "queued"}) is None
