import pytest

from app.config import Settings


@pytest.fixture
def settings(tmp_path):
    return Settings(
        bot_token="123456:TEST",
        download_dir=tmp_path,
        max_upload_bytes=1024 * 1024,
        max_video_height=720,
        max_concurrent_downloads=2,
    )
