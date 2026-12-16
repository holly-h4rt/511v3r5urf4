import logging
import tempfile
from pathlib import Path

import pytest

from app.config import ConfigError, Settings, parse_size


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("1024", 1024),
        ("1K", 1024),
        ("1KB", 1024),
        ("1KiB", 1024),
        ("1.5M", int(1.5 * 1024**2)),
        ("50M", 50 * 1024**2),
        ("2G", 2 * 1024**3),
        (4096, 4096),
    ],
)
def test_parse_size(value, expected):
    assert parse_size(value) == expected


@pytest.mark.parametrize("value", ["", "abc", "10XB", "0", "-5M", "1.2.3M"])
def test_parse_size_rejects_invalid_values(value):
    with pytest.raises(ConfigError):
        parse_size(value)


def test_from_env_uses_defaults():
    settings = Settings.from_env({"TELEGRAM_BOT_TOKEN": "123:abc"})

    assert settings.bot_token == "123:abc"
    assert settings.max_upload_bytes == 50 * 1024**2
    assert settings.max_download_bytes == 2 * 1024**3
    assert settings.split_large_files is True
    assert settings.max_video_height == 720
    assert settings.max_concurrent_downloads == 2
    assert settings.rate_limit_downloads == 5
    assert settings.rate_limit_window_seconds == 3600
    assert settings.min_free_bytes == 4 * 1024**3
    assert settings.allowed_user_ids == frozenset()
    assert settings.download_dir == Path(tempfile.gettempdir()) / "ytdlp-bot"
    assert settings.allows(42) is True


def test_from_env_reads_custom_values(tmp_path):
    cookies = tmp_path / "cookies.txt"
    cookies.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")

    settings = Settings.from_env(
        {
            "TELEGRAM_BOT_TOKEN": "123:abc",
            "DOWNLOAD_DIR": str(tmp_path),
            "MAX_UPLOAD_SIZE": "2G",
            "MAX_DOWNLOAD_SIZE": "3G",
            "SPLIT_LARGE_FILES": "false",
            "MAX_VIDEO_HEIGHT": "1080",
            "MAX_CONCURRENT_DOWNLOADS": "4",
            "RATE_LIMIT_DOWNLOADS": "10",
            "RATE_LIMIT_WINDOW": "600",
            "MIN_FREE_DISK": "8G",
            "ALLOWED_USER_IDS": " 111, 222 ",
            "COOKIES_FILE": str(cookies),
            "SOCKET_TIMEOUT": "15",
            "PROXY": "http://proxy:8080",
            "TELEGRAM_API_BASE_URL": "http://localhost:8081/bot",
            "TELEGRAM_LOCAL_MODE": "true",
            "LOG_LEVEL": "debug",
        }
    )

    assert settings.download_dir == tmp_path
    assert settings.max_upload_bytes == 2 * 1024**3
    assert settings.max_download_bytes == 3 * 1024**3
    assert settings.split_large_files is False
    assert settings.max_video_height == 1080
    assert settings.max_concurrent_downloads == 4
    assert settings.rate_limit_downloads == 10
    assert settings.rate_limit_window_seconds == 600
    assert settings.min_free_bytes == 8 * 1024**3
    assert settings.allowed_user_ids == frozenset({111, 222})
    assert settings.allows(111) is True
    assert settings.allows(333) is False
    assert settings.cookies_file == cookies
    assert settings.socket_timeout == 15
    assert settings.proxy == "http://proxy:8080"
    assert settings.api_base_url == "http://localhost:8081/bot"
    assert settings.local_mode is True
    assert settings.log_level == "DEBUG"


def test_from_env_requires_token():
    with pytest.raises(ConfigError, match="TELEGRAM_BOT_TOKEN"):
        Settings.from_env({})


@pytest.mark.parametrize(
    ("env", "match"),
    [
        ({"ALLOWED_USER_IDS": "1,two"}, "ALLOWED_USER_IDS"),
        ({"ALLOWED_USER_IDS": "0"}, "positive"),
        ({"COOKIES_FILE": "/does/not/exist.txt"}, "COOKIES_FILE"),
        ({"MAX_UPLOAD_SIZE": "5G"}, "MAX_UPLOAD_SIZE"),
        ({"MAX_DOWNLOAD_SIZE": "1M"}, "MAX_DOWNLOAD_SIZE"),
        ({"MAX_DOWNLOAD_SIZE": "50G"}, "MAX_DOWNLOAD_SIZE"),
        ({"SPLIT_LARGE_FILES": "maybe"}, "boolean"),
        ({"MAX_VIDEO_HEIGHT": "99999"}, "MAX_VIDEO_HEIGHT"),
        ({"MAX_CONCURRENT_DOWNLOADS": "0"}, "MAX_CONCURRENT_DOWNLOADS"),
        ({"RATE_LIMIT_DOWNLOADS": "0"}, "RATE_LIMIT_DOWNLOADS"),
        ({"RATE_LIMIT_DOWNLOADS": "1001"}, "RATE_LIMIT_DOWNLOADS"),
        ({"RATE_LIMIT_DOWNLOADS": "many"}, "RATE_LIMIT_DOWNLOADS"),
        ({"RATE_LIMIT_WINDOW": "30"}, "RATE_LIMIT_WINDOW"),
        ({"RATE_LIMIT_WINDOW": "90000"}, "RATE_LIMIT_WINDOW"),
        ({"MIN_FREE_DISK": "lots"}, "Invalid size"),
        ({"TELEGRAM_API_BASE_URL": "localhost:8081"}, "TELEGRAM_API_BASE_URL"),
        ({"TELEGRAM_LOCAL_MODE": "true"}, "TELEGRAM_API_BASE_URL"),
        ({"LOG_LEVEL": "verbose"}, "LOG_LEVEL"),
        ({"SOCKET_TIMEOUT": "soon"}, "SOCKET_TIMEOUT"),
        ({"SOCKET_TIMEOUT": "-1"}, "SOCKET_TIMEOUT"),
        ({"TELEGRAM_LOCAL_MODE": "maybe"}, "boolean"),
    ],
)
def test_from_env_rejects_invalid_values(env, match):
    env = {"TELEGRAM_BOT_TOKEN": "123:abc", **env}
    with pytest.raises(ConfigError, match=match):
        Settings.from_env(env)


def test_min_free_disk_must_cover_the_download_limit():
    env = {
        "TELEGRAM_BOT_TOKEN": "123:abc",
        "MAX_DOWNLOAD_SIZE": "8G",
        "MIN_FREE_DISK": "4G",
    }

    with pytest.raises(ConfigError, match="MIN_FREE_DISK"):
        Settings.from_env(env)


def test_min_free_disk_equal_to_the_download_limit_is_allowed():
    env = {
        "TELEGRAM_BOT_TOKEN": "123:abc",
        "MAX_DOWNLOAD_SIZE": "4G",
        "MIN_FREE_DISK": "4G",
    }

    settings = Settings.from_env(env)

    assert settings.min_free_bytes == settings.max_download_bytes == 4 * 1024**3


def test_empty_allowlist_logs_a_warning(caplog):
    with caplog.at_level(logging.WARNING, logger="app.config"):
        Settings.from_env({"TELEGRAM_BOT_TOKEN": "123:abc"})

    messages = [record.getMessage() for record in caplog.records]
    assert any("ALLOWED_USER_IDS is empty" in message for message in messages)


def test_configured_allowlist_logs_no_warning(caplog):
    with caplog.at_level(logging.WARNING, logger="app.config"):
        Settings.from_env({"TELEGRAM_BOT_TOKEN": "123:abc", "ALLOWED_USER_IDS": "42"})

    assert not [record for record in caplog.records if "ALLOWED_USER_IDS" in record.getMessage()]
