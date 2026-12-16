import asyncio
from collections import deque
from dataclasses import replace
from types import SimpleNamespace

import pytest

import app.bot as bot
from app.bot import (
    _ACTIVE_KEY,
    _DOWNLOADER_KEY,
    _RATE_KEY,
    _SEMAPHORE_KEY,
    _SETTINGS_KEY,
    _choice_keyboard,
    _quality_keyboard,
    _run_download,
    _stored_height,
    download_command,
    on_message,
    on_quality_choice,
)
from app.downloader import DownloaderError, Media, MediaPart


def labels_of(keyboard):
    return [button.text for row in keyboard.inline_keyboard for button in row]


def data_of(keyboard):
    return [button.callback_data for row in keyboard.inline_keyboard for button in row]


class FakeQuery:
    def __init__(self, callback_data, text="🎬 Default video quality"):
        self.data = callback_data
        self.message = SimpleNamespace(text=text)
        self.answers = []
        self.edits = []

    async def answer(self, text=None, show_alert=False):
        self.answers.append((text, show_alert))

    async def edit_message_text(self, text, reply_markup=None, **kwargs):
        self.edits.append((text, reply_markup))


class FakeUpdate:
    def __init__(self, query):
        self.callback_query = query
        self.effective_user = SimpleNamespace(id=1)
        self.effective_message = query.message


class FakeContext:
    def __init__(self, settings):
        self.bot_data = {_SETTINGS_KEY: settings}
        self.user_data = {}


def test_choice_keyboard_shows_the_saved_quality(settings):
    keyboard = _choice_keyboard(settings, 480)

    assert "🎬 Video 480p" in labels_of(keyboard)
    assert "🎵 Audio" in labels_of(keyboard)
    assert "⚙️ Quality" in labels_of(keyboard)
    assert "✖️ Cancel" in labels_of(keyboard)
    assert "fmt:video" in data_of(keyboard)
    assert "fmt:quality" in data_of(keyboard)


def test_choice_keyboard_uses_the_config_cap_by_default(settings):
    assert "🎬 Video Best (720p)" in labels_of(_choice_keyboard(settings))


def test_choice_keyboard_without_cap_offers_best(settings):
    keyboard = _choice_keyboard(replace(settings, max_video_height=0))

    assert "🎬 Video Best" in labels_of(keyboard)


def test_quality_keyboard_offers_the_highest_qualities(settings):
    texts = labels_of(_quality_keyboard(settings, None))

    assert "4320p" in texts
    assert "2160p" in texts
    assert "1440p" in texts
    assert "1080p" in texts
    assert "720p" in texts


def test_quality_keyboard_marks_the_current_choice(settings):
    keyboard = _quality_keyboard(settings, 480)

    assert "✅ 480p" in labels_of(keyboard)
    assert "720p" in labels_of(keyboard)
    assert "quality:480" in data_of(keyboard)
    assert "quality:720" in data_of(keyboard)


def test_quality_keyboard_marks_best_without_a_cap(settings):
    keyboard = _quality_keyboard(replace(settings, max_video_height=0), None)

    assert "✅ Best" in labels_of(keyboard)
    assert "quality:best" in data_of(keyboard)


def test_quality_keyboard_has_a_back_button_when_opened_from_a_link(settings):
    keyboard = _quality_keyboard(settings, 720, with_back=True)

    assert "⬅️ Back" in labels_of(keyboard)
    assert "quality:back" in data_of(keyboard)


def test_quality_choice_persists_for_later_links(settings):
    context = FakeContext(settings)
    query = FakeQuery("quality:480")

    asyncio.run(on_quality_choice(FakeUpdate(query), context))

    assert _stored_height(context) == 480
    assert context.user_data["video_quality"] == 480
    assert "480p" in query.answers[0][0]


def test_quality_choice_allows_heights_above_the_default_cap(settings):
    context = FakeContext(settings)

    asyncio.run(on_quality_choice(FakeUpdate(FakeQuery("quality:1080")), context))

    assert _stored_height(context) == 1080


def test_quality_choice_can_select_best_without_a_cap(settings):
    context = FakeContext(replace(settings, max_video_height=0))

    asyncio.run(on_quality_choice(FakeUpdate(FakeQuery("quality:best")), context))

    assert context.user_data["video_quality"] is None
    assert _stored_height(context) is None


class FakeMessage:
    def __init__(self, text):
        self.text = text
        self.replies = []

    async def reply_text(self, text, reply_markup=None, **kwargs):
        self.replies.append((text, reply_markup))
        return SimpleNamespace(text=text)


class FakeMessageUpdate:
    def __init__(self, message):
        self.callback_query = None
        self.effective_message = message
        self.effective_user = SimpleNamespace(id=1)


def make_context(settings, quality=None):
    context = FakeContext(settings)
    context.bot_data[_ACTIVE_KEY] = set()
    if quality is not None:
        context.user_data["video_quality"] = quality
    return context


def test_pasting_a_link_with_a_saved_quality_downloads_immediately(settings, monkeypatch):
    calls = []

    async def fake_download(**kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(bot, "_download_and_send", fake_download)
    message = FakeMessage("check this out https://youtu.be/abc123")
    context = make_context(settings, quality=480)

    asyncio.run(on_message(FakeMessageUpdate(message), context))

    assert len(calls) == 1
    assert calls[0]["url"] == "https://youtu.be/abc123"
    assert calls[0]["audio"] is False
    assert calls[0]["max_height"] == 480
    assert message.replies[0][1] is None
    assert "480p" in message.replies[0][0]
    assert context.bot_data[_ACTIVE_KEY] == set()


def test_pasting_a_link_without_a_saved_quality_shows_the_menu(settings, monkeypatch):
    calls = []

    async def fake_download(**kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(bot, "_download_and_send", fake_download)
    message = FakeMessage("https://youtu.be/abc123")
    context = make_context(settings)

    asyncio.run(on_message(FakeMessageUpdate(message), context))

    assert calls == []
    keyboard = message.replies[0][1]
    assert "fmt:video" in data_of(keyboard)
    assert "fmt:audio" in data_of(keyboard)


def test_pasting_a_link_that_is_already_downloading_is_skipped(settings, monkeypatch):
    calls = []

    async def fake_download(**kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(bot, "_download_and_send", fake_download)
    message = FakeMessage("https://youtu.be/abc123")
    context = make_context(settings, quality=480)
    context.bot_data[_ACTIVE_KEY].add((1, "https://youtu.be/abc123"))

    asyncio.run(on_message(FakeMessageUpdate(message), context))

    assert calls == []
    assert "already downloading" in message.replies[0][0]


def test_download_command_skips_a_link_that_is_already_downloading(settings, monkeypatch):
    calls = []

    async def fake_download(**kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(bot, "_download_and_send", fake_download)
    message = FakeMessage("/video https://youtu.be/abc123")
    context = make_context(settings, quality=480)
    context.args = ["https://youtu.be/abc123"]
    context.bot_data[_ACTIVE_KEY].add((1, "https://youtu.be/abc123"))

    asyncio.run(download_command(FakeMessageUpdate(message), context))

    assert calls == []
    assert "already downloading" in message.replies[0][0]
    assert context.bot_data[_ACTIVE_KEY] == {(1, "https://youtu.be/abc123")}


def test_download_command_holds_the_key_only_while_downloading(settings, monkeypatch):
    seen = []

    async def fake_download(**kwargs):
        seen.append((kwargs["audio"], kwargs["max_height"], set(context.bot_data[_ACTIVE_KEY])))

    monkeypatch.setattr(bot, "_download_and_send", fake_download)
    message = FakeMessage("/audio https://youtu.be/abc123")
    context = make_context(settings, quality=480)
    context.args = ["https://youtu.be/abc123"]

    asyncio.run(download_command(FakeMessageUpdate(message), context))

    assert seen == [(True, None, {(1, "https://youtu.be/abc123")})]
    assert context.bot_data[_ACTIVE_KEY] == set()


def test_download_command_releases_the_key_when_the_download_fails(settings, monkeypatch):
    async def fake_download(**kwargs):
        raise DownloaderError("boom")

    monkeypatch.setattr(bot, "_download_and_send", fake_download)
    message = FakeMessage("/video https://youtu.be/abc123")
    context = make_context(settings, quality=480)
    context.args = ["https://youtu.be/abc123"]

    with pytest.raises(DownloaderError):
        asyncio.run(download_command(FakeMessageUpdate(message), context))

    assert context.bot_data[_ACTIVE_KEY] == set()


class FakeStatus:
    def __init__(self):
        self.edits = []

    async def edit_text(self, text, **kwargs):
        self.edits.append(text)

    async def delete(self):
        pass


class FakeChat:
    async def send_action(self, action):
        pass


class FakeReplyTo:
    def __init__(self):
        self.chat = FakeChat()
        self.uploads = []

    async def reply_video(self, **kwargs):
        self.uploads.append(kwargs)

    async def reply_audio(self, **kwargs):
        self.uploads.append(kwargs)

    async def reply_document(self, **kwargs):
        self.uploads.append(kwargs)


class FakeDownloader:
    def __init__(self, media):
        self.media = media
        self.calls = 0

    async def download(self, url, *, audio, workdir, max_height=None, on_progress=None):
        self.calls += 1
        return self.media


def make_media(tmp_path):
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"x" * 10)
    return Media(parts=(MediaPart(path, 5),), title="Clip", is_audio=False)


def download_context(settings, tmp_path):
    context = FakeContext(settings)
    context.bot_data[_DOWNLOADER_KEY] = FakeDownloader(make_media(tmp_path))
    context.bot_data[_SEMAPHORE_KEY] = asyncio.Semaphore(settings.max_concurrent_downloads)
    context.bot_data[_RATE_KEY] = {}
    return context


def run_download(context, user_id=7):
    asyncio.run(
        _run_download(
            status=FakeStatus(),
            reply_to=FakeReplyTo(),
            context=context,
            url="https://example.com/v",
            audio=False,
            user_id=user_id,
        )
    )


def test_downloads_proceed_while_under_the_rate_limit(settings, tmp_path):
    context = download_context(replace(settings, min_free_bytes=1), tmp_path)

    run_download(context)

    assert context.bot_data[_DOWNLOADER_KEY].calls == 1
    assert len(context.bot_data[_RATE_KEY][7]) == 1


def test_rate_limit_rejects_downloads_over_the_quota(settings, tmp_path, monkeypatch):
    clock = {"now": 1000.0}
    monkeypatch.setattr(bot, "time", SimpleNamespace(monotonic=lambda: clock["now"]))
    limited = replace(
        settings, min_free_bytes=1, rate_limit_downloads=2, rate_limit_window_seconds=3600
    )
    context = download_context(limited, tmp_path)

    run_download(context)
    clock["now"] += 60
    run_download(context)
    clock["now"] += 60

    with pytest.raises(DownloaderError, match="Rate limit"):
        run_download(context)

    assert context.bot_data[_DOWNLOADER_KEY].calls == 2

    clock["now"] += 3600
    run_download(context)

    assert context.bot_data[_DOWNLOADER_KEY].calls == 3


def test_rate_limit_is_per_user(settings, tmp_path, monkeypatch):
    clock = {"now": 500.0}
    monkeypatch.setattr(bot, "time", SimpleNamespace(monotonic=lambda: clock["now"]))
    limited = replace(settings, min_free_bytes=1, rate_limit_downloads=1)
    context = download_context(limited, tmp_path)

    run_download(context, user_id=1)

    with pytest.raises(DownloaderError, match="Rate limit"):
        run_download(context, user_id=1)

    run_download(context, user_id=2)


def test_stale_rate_windows_are_evicted(settings, tmp_path, monkeypatch):
    clock = {"now": 10_000.0}
    monkeypatch.setattr(bot, "time", SimpleNamespace(monotonic=lambda: clock["now"]))
    context = download_context(replace(settings, min_free_bytes=1), tmp_path)
    windows = context.bot_data[_RATE_KEY]
    windows[1] = deque([clock["now"] - 7200])
    windows[2] = deque()
    windows[3] = deque([clock["now"] - 60])

    run_download(context, user_id=4)

    assert set(windows) == {3, 4}


def test_low_disk_space_rejects_downloads(settings, tmp_path, monkeypatch):
    monkeypatch.setattr(
        bot.shutil, "disk_usage", lambda path: SimpleNamespace(free=1024, used=0, total=1024)
    )
    context = download_context(replace(settings, min_free_bytes=10 * 1024), tmp_path)

    with pytest.raises(DownloaderError, match="disk space"):
        run_download(context)

    assert context.bot_data[_DOWNLOADER_KEY].calls == 0
