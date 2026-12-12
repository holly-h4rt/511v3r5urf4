import asyncio
from dataclasses import replace
from types import SimpleNamespace

import app.bot as bot
from app.bot import (
    _ACTIVE_KEY,
    _SETTINGS_KEY,
    _choice_keyboard,
    _quality_keyboard,
    _stored_height,
    on_message,
    on_quality_choice,
)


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
