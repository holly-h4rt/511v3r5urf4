from __future__ import annotations

import asyncio
import logging
import shutil
import tempfile
import time
from collections import deque
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import timedelta
from pathlib import Path
from typing import Any

from telegram import (
    BotCommand,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Message,
    Update,
)
from telegram.constants import ChatAction
from telegram.error import RetryAfter, TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from .config import Settings
from .downloader import Downloader, DownloaderError, Media, MediaPart
from .formatting import (
    extract_url,
    format_duration,
    human_size,
    resolve_video_height,
    truncate,
    video_quality_heights,
)

logger = logging.getLogger(__name__)

CALLBACK_PREFIX = "fmt"
QUALITY_PREFIX = "quality"
_ACTIVE_KEY = "active_downloads"
_SETTINGS_KEY = "settings"
_DOWNLOADER_KEY = "downloader"
_SEMAPHORE_KEY = "semaphore"
_QUALITY_KEY = "video_quality"
_RATE_KEY = "rate_limit"


def _start_text(settings: Settings, current: int | None = None) -> str:
    quality = _quality_label(settings, current)
    split_note = (
        "Large files are split into playable parts automatically.\n\n"
        if settings.split_large_files
        else ""
    )
    auto_note = (
        "Your saved quality starts the download as soon as you paste a link. "
        "Pick Best in /quality to get the Video/Audio menu back.\n\n"
        if current
        else ""
    )
    return (
        "👋 Send me a link to a video and I'll download it for you.\n\n"
        f"🎬 Video — your saved quality: {quality}\n"
        "🎵 Audio — MP3\n\n"
        f"{auto_note}"
        f"{split_note}"
        "Commands\n"
        "/video <link> — download as video\n"
        "/audio <link> — download as audio\n"
        "/quality — choose the video quality for all links\n"
        "/help — limits and tips"
    )


def _window_label(seconds: int) -> str:
    if seconds % 3600 == 0:
        hours = seconds // 3600
        return "hour" if hours == 1 else f"{hours} hours"
    if seconds % 60 == 0:
        minutes = seconds // 60
        return "minute" if minutes == 1 else f"{minutes} minutes"
    return f"{seconds} seconds"


def _help_text(settings: Settings) -> str:
    highest = video_quality_heights(settings.max_video_height)[0]
    download_limit = human_size(
        settings.max_download_bytes if settings.split_large_files else settings.max_upload_bytes
    )
    split_line = (
        "• Files above the upload limit are split into playable parts.\n"
        if settings.split_large_files
        else ""
    )
    return (
        "📖 How to use\n\n"
        "1. Send a link from YouTube, Vimeo, TikTok, X/Twitter, Reddit, SoundCloud "
        "or any of the other sites supported by yt-dlp.\n"
        "2. If you saved a quality, the download starts right away. Otherwise tap "
        "🎬 Video to use your saved quality, or 🎵 Audio.\n"
        "3. Wait while the bot downloads and uploads the file.\n\n"
        "Limits\n"
        f"• Max upload size per message: {human_size(settings.max_upload_bytes)}\n"
        f"• Max download size: {download_limit}\n"
        f"• Video quality: up to {highest}p\n"
        f"• Concurrent downloads: {settings.max_concurrent_downloads}\n"
        f"• Your limit: {settings.rate_limit_downloads} downloads per "
        f"{_window_label(settings.rate_limit_window_seconds)}\n\n"
        "Tips\n"
        f"{split_line}"
        "• Your video quality choice is remembered for all links and starts each "
        "download immediately. Change it with /quality; Best brings the Video/Audio "
        "menu back.\n"
        "• Playlists and channels are not supported. Send one video link.\n"
        "• Private or local network links are rejected.\n"
        "• Only download content you have the right to download."
    )


def build_application(settings: Settings, *, downloader: Downloader | None = None) -> Application:
    builder = (
        Application.builder()
        .token(settings.bot_token)
        .concurrent_updates(True)
        .read_timeout(30)
        .write_timeout(120)
        .media_write_timeout(600)
        .pool_timeout(30)
        .post_init(_post_init)
    )
    if settings.api_base_url:
        builder = builder.base_url(settings.api_base_url)
    if settings.local_mode:
        builder = builder.local_mode(True)

    application = builder.build()
    application.bot_data[_SETTINGS_KEY] = settings
    application.bot_data[_DOWNLOADER_KEY] = downloader or Downloader(settings)
    application.bot_data[_SEMAPHORE_KEY] = asyncio.Semaphore(settings.max_concurrent_downloads)
    application.bot_data[_ACTIVE_KEY] = set()
    application.bot_data[_RATE_KEY] = {}

    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("quality", quality_command))
    application.add_handler(CommandHandler(["video", "audio"], download_command))
    application.add_handler(
        CallbackQueryHandler(on_format_choice, pattern=rf"^{CALLBACK_PREFIX}:")
    )
    application.add_handler(
        CallbackQueryHandler(on_quality_choice, pattern=rf"^{QUALITY_PREFIX}:")
    )
    application.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, on_message)
    )
    application.add_error_handler(on_error)
    return application


async def _post_init(application: Application) -> None:
    me = await application.bot.get_me()
    logger.info("Connected to Telegram as @%s", me.username)
    settings: Settings = application.bot_data[_SETTINGS_KEY]
    if not settings.allowed_user_ids:
        logger.warning(
            "ALLOWED_USER_IDS is empty — the bot is open to ALL Telegram users. "
            "Set ALLOWED_USER_IDS to a comma-separated list of user IDs to restrict access."
        )
    await application.bot.set_my_commands(
        [
            BotCommand("start", "Start the bot"),
            BotCommand("help", "How to use the bot"),
            BotCommand("quality", "Choose the video quality for all links"),
            BotCommand("video", "Download a video: /video <link>"),
            BotCommand("audio", "Download audio: /audio <link>"),
        ]
    )


async def _check_access(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    settings: Settings = context.bot_data[_SETTINGS_KEY]
    user = update.effective_user
    if user is not None and settings.allows(user.id):
        return True

    if update.callback_query is not None:
        await update.callback_query.answer("You are not allowed to use this bot.", show_alert=True)
    elif update.effective_message is not None:
        text = "⛔ You are not allowed to use this bot."
        if user is not None:
            text += f"\nYour user ID: {user.id}"
        await update.effective_message.reply_text(text)
    return False


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await _check_access(update, context):
        return
    settings: Settings = context.bot_data[_SETTINGS_KEY]
    await update.effective_message.reply_text(
        _start_text(settings, _stored_height(context))
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await _check_access(update, context):
        return
    settings: Settings = context.bot_data[_SETTINGS_KEY]
    await update.effective_message.reply_text(_help_text(settings))


async def quality_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await _check_access(update, context):
        return
    settings: Settings = context.bot_data[_SETTINGS_KEY]
    await update.effective_message.reply_text(
        "🎬 Default video quality\nThis applies to every link you send.",
        reply_markup=_quality_keyboard(settings, _stored_height(context)),
    )


def _stored_height(context: ContextTypes.DEFAULT_TYPE) -> int | None:
    user_data = context.user_data
    value = user_data.get(_QUALITY_KEY) if user_data is not None else None
    return value if isinstance(value, int) and value > 0 else None


def _quality_label(settings: Settings, height: int | None) -> str:
    if height:
        return f"{height}p"
    return f"Best ({settings.max_video_height}p)" if settings.max_video_height else "Best"


def _quality_keyboard(
    settings: Settings, current: int | None, *, with_back: bool = False
) -> InlineKeyboardMarkup:
    best = "✅ Best" if current is None else "Best"
    if settings.max_video_height:
        best += f" ({settings.max_video_height}p)"
    buttons = [InlineKeyboardButton(best, callback_data=f"{QUALITY_PREFIX}:best")]
    for height in video_quality_heights(settings.max_video_height):
        label = f"✅ {height}p" if height == current else f"{height}p"
        buttons.append(
            InlineKeyboardButton(label, callback_data=f"{QUALITY_PREFIX}:{height}")
        )
    rows = [buttons[index : index + 2] for index in range(0, len(buttons), 2)]
    if with_back:
        rows.append(
            [InlineKeyboardButton("⬅️ Back", callback_data=f"{QUALITY_PREFIX}:back")]
        )
    return InlineKeyboardMarkup(rows)


def _choice_keyboard(settings: Settings, current: int | None = None) -> InlineKeyboardMarkup:
    quality = _quality_label(settings, current)
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    f"🎬 Video {quality}", callback_data=f"{CALLBACK_PREFIX}:video"
                ),
                InlineKeyboardButton("🎵 Audio", callback_data=f"{CALLBACK_PREFIX}:audio"),
            ],
            [
                InlineKeyboardButton("⚙️ Quality", callback_data=f"{CALLBACK_PREFIX}:quality"),
                InlineKeyboardButton("✖️ Cancel", callback_data=f"{CALLBACK_PREFIX}:cancel"),
            ],
        ]
    )


def _link_menu_text(url: str) -> str:
    return f"🎬 Choose a format\n{truncate(url, 300)}"


async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await _check_access(update, context):
        return

    message = update.effective_message
    url = extract_url(message.text)
    if url is None:
        await message.reply_text(
            "Send me a link to download, for example:\n"
            "https://www.youtube.com/watch?v=…\n\n"
            "Use /help for details."
        )
        return

    settings: Settings = context.bot_data[_SETTINGS_KEY]
    height = _stored_height(context)
    if height is None:
        await message.reply_text(
            _link_menu_text(url),
            reply_markup=_choice_keyboard(settings),
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )
        return

    key = _download_key(update, url)
    active: set[tuple[int, str]] = context.bot_data[_ACTIVE_KEY]
    if key in active:
        await message.reply_text("⏳ This link is already downloading.")
        return

    active.add(key)
    try:
        status = await message.reply_text(
            f"🎬 Video {height}p — queued…",
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )
        await _download_and_send(
            status=status,
            reply_to=message,
            context=context,
            url=url,
            audio=False,
            user_id=_user_id(update),
            max_height=height,
        )
    finally:
        active.discard(key)


def _download_key(update: Update, url: str) -> tuple[int, str]:
    user = update.effective_user
    return (user.id if user else 0, url)


def _choice_label(settings: Settings, action: str, max_height: int | None) -> str:
    if action == "audio":
        return "🎵 Audio"
    return f"🎬 Video {_quality_label(settings, max_height)}"


async def on_format_choice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not await _check_access(update, context):
        return

    settings: Settings = context.bot_data[_SETTINGS_KEY]
    parts = (query.data or "").split(":")
    action = parts[1] if len(parts) > 1 else ""
    if action == "cancel":
        await query.answer("Cancelled")
        with suppress(TelegramError):
            await query.edit_message_text("❌ Cancelled.")
        return

    if action == "quality":
        await query.answer()
        url = extract_url(query.message.text if query.message else None)
        text = "🎬 Default video quality\nThis applies to every link you send."
        if url:
            text += f"\n\n{truncate(url, 300)}"
        with suppress(TelegramError):
            await query.edit_message_text(
                text,
                reply_markup=_quality_keyboard(
                    settings, _stored_height(context), with_back=url is not None
                ),
                link_preview_options=LinkPreviewOptions(is_disabled=True),
            )
        return

    if action not in {"video", "audio"}:
        await query.answer()
        return

    max_height = _stored_height(context) if action == "video" else None
    if action == "video" and len(parts) > 2:
        try:
            requested = int(parts[2])
        except ValueError:
            requested = 0
        if requested <= 0:
            await query.answer("That quality is not valid.", show_alert=True)
            return
        max_height = resolve_video_height(requested, settings.max_video_height)

    source = query.message.reply_to_message if query.message else None
    url = extract_url(source.text if source else None) or extract_url(
        query.message.text if query.message else None
    )
    if url is None:
        await query.answer("I lost the link. Please send it again.", show_alert=True)
        return

    key = _download_key(update, url)
    active: set[tuple[int, str]] = context.bot_data[_ACTIVE_KEY]
    if key in active:
        await query.answer("This link is already downloading.", show_alert=True)
        return

    active.add(key)
    await query.answer()
    label = _choice_label(settings, action, max_height)
    with suppress(TelegramError):
        await query.edit_message_text(f"{label} — queued…")

    try:
        await _download_and_send(
            status=query.message,
            reply_to=source or query.message,
            context=context,
            url=url,
            audio=action == "audio",
            user_id=_user_id(update),
            max_height=max_height,
        )
    finally:
        active.discard(key)


async def on_quality_choice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not await _check_access(update, context):
        return

    settings: Settings = context.bot_data[_SETTINGS_KEY]
    value = (query.data or "").split(":", 1)[-1]

    if value == "back":
        await query.answer()
        url = extract_url(query.message.text if query.message else None)
        if url is not None:
            with suppress(TelegramError):
                await query.edit_message_text(
                    _link_menu_text(url),
                    reply_markup=_choice_keyboard(settings, _stored_height(context)),
                    link_preview_options=LinkPreviewOptions(is_disabled=True),
                )
        return

    if value == "best":
        height: int | None = None
    else:
        try:
            requested = int(value)
        except ValueError:
            requested = 0
        if requested <= 0:
            await query.answer("That quality is not valid.", show_alert=True)
            return
        height = resolve_video_height(requested, settings.max_video_height)

    context.user_data[_QUALITY_KEY] = height
    label = _quality_label(settings, height)
    await query.answer(f"Video quality set to {label}.")

    url = extract_url(query.message.text if query.message else None)
    with suppress(TelegramError):
        if url is not None:
            await query.edit_message_text(
                _link_menu_text(url),
                reply_markup=_choice_keyboard(settings, height),
                link_preview_options=LinkPreviewOptions(is_disabled=True),
            )
        else:
            await query.edit_message_text(
                f"🎬 Default video quality: {label}",
                reply_markup=_quality_keyboard(settings, height),
            )


async def download_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await _check_access(update, context):
        return

    message = update.effective_message
    raw_args = " ".join(context.args) if context.args else ""
    url = extract_url(raw_args)
    if url is None and message.reply_to_message is not None:
        url = extract_url(message.reply_to_message.text)

    command = (message.text or "").split(maxsplit=1)[0].lstrip("/").split("@")[0].lower()
    if url is None:
        await message.reply_text(f"Usage: /{command} <link>")
        return

    key = _download_key(update, url)
    active: set[tuple[int, str]] = context.bot_data[_ACTIVE_KEY]
    if key in active:
        await message.reply_text("⏳ This link is already downloading.")
        return

    active.add(key)
    try:
        status = await message.reply_text("🔍 Preparing…")
        await _download_and_send(
            status=status,
            reply_to=message,
            context=context,
            url=url,
            audio=command == "audio",
            user_id=_user_id(update),
            max_height=_stored_height(context) if command == "video" else None,
        )
    finally:
        active.discard(key)


async def _download_and_send(
    *,
    status: Message,
    reply_to: Message,
    context: ContextTypes.DEFAULT_TYPE,
    url: str,
    audio: bool,
    user_id: int,
    max_height: int | None = None,
) -> None:
    try:
        await _run_download(
            status=status,
            reply_to=reply_to,
            context=context,
            url=url,
            audio=audio,
            user_id=user_id,
            max_height=max_height,
        )
        with suppress(TelegramError):
            await status.delete()
    except DownloaderError as exc:
        await _edit(status, f"❌ {exc}")
    except TelegramError:
        logger.exception("Telegram rejected the upload for %s", url)
        await _edit(status, "❌ Telegram rejected the upload. Try a different format.")
    except Exception:
        logger.exception("Unexpected error while handling %s", url)
        await _edit(status, "❌ Something went wrong. Please try again later.")


def _user_id(update: Update) -> int:
    user = update.effective_user
    return user.id if user is not None else 0


def _wait_label(seconds: int) -> str:
    minutes = max(1, round(seconds / 60))
    if minutes < 60:
        return f"{minutes} min"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes} min" if minutes else f"{hours} h"


def _check_rate_limit(context: ContextTypes.DEFAULT_TYPE, settings: Settings, user_id: int) -> None:
    windows: dict[int, deque[float]] = context.bot_data[_RATE_KEY]
    now = time.monotonic()
    timestamps = windows.setdefault(user_id, deque())
    cutoff = now - settings.rate_limit_window_seconds
    while timestamps and timestamps[0] <= cutoff:
        timestamps.popleft()
    if len(timestamps) >= settings.rate_limit_downloads:
        wait = max(1, round(timestamps[0] + settings.rate_limit_window_seconds - now))
        raise DownloaderError(
            f"⏳ Rate limit reached — {settings.rate_limit_downloads} downloads per "
            f"{_window_label(settings.rate_limit_window_seconds)}. "
            f"Try again in {_wait_label(wait)}."
        )


def _prune_rate_windows(windows: dict[int, deque[float]], settings: Settings, now: float) -> None:
    """Drop windows that can no longer hold a live entry, so the map stays small."""
    cutoff = now - settings.rate_limit_window_seconds
    for key in [key for key, stamps in windows.items() if not stamps or stamps[-1] <= cutoff]:
        del windows[key]


def _record_download(context: ContextTypes.DEFAULT_TYPE, settings: Settings, user_id: int) -> None:
    windows: dict[int, deque[float]] = context.bot_data[_RATE_KEY]
    now = time.monotonic()
    _prune_rate_windows(windows, settings, now)
    windows.setdefault(user_id, deque()).append(now)


def _check_disk_space(settings: Settings) -> None:
    try:
        free = shutil.disk_usage(settings.download_dir).free
    except OSError:
        logger.warning("Could not read free disk space in %s", settings.download_dir, exc_info=True)
        return
    if free < settings.min_free_bytes:
        logger.warning(
            "Not enough free disk space in %s: %s free, %s required",
            settings.download_dir,
            human_size(free),
            human_size(settings.min_free_bytes),
        )
        raise DownloaderError("❌ Not enough free disk space on the server. Try again later.")


async def _run_download(
    *,
    status: Message,
    reply_to: Message,
    context: ContextTypes.DEFAULT_TYPE,
    url: str,
    audio: bool,
    user_id: int,
    max_height: int | None = None,
) -> None:
    settings: Settings = context.bot_data[_SETTINGS_KEY]
    downloader: Downloader = context.bot_data[_DOWNLOADER_KEY]
    semaphore: asyncio.Semaphore = context.bot_data[_SEMAPHORE_KEY]

    _check_rate_limit(context, settings, user_id)
    settings.download_dir.mkdir(parents=True, exist_ok=True)
    _check_disk_space(settings)

    if semaphore.locked():
        await _edit(status, "⏳ Queued — waiting for another download to finish…")

    async with semaphore:
        _record_download(context, settings, user_id)
        await _edit(status, "🔍 Fetching media info…")

        queue: asyncio.Queue[str | None] = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def report(text: str) -> None:
            with suppress(RuntimeError):
                loop.call_soon_threadsafe(queue.put_nowait, text)

        reporter = asyncio.create_task(_progress_reporter(status, queue))
        try:
            with tempfile.TemporaryDirectory(prefix="ytdlp-", dir=settings.download_dir) as tmp:
                media = await downloader.download(
                    url,
                    audio=audio,
                    workdir=Path(tmp),
                    max_height=max_height,
                    on_progress=report,
                )
                queue.put_nowait(None)
                with suppress(Exception):
                    await reporter

                total = len(media.parts)
                with suppress(TelegramError):
                    await reply_to.chat.send_action(
                        ChatAction.UPLOAD_VOICE if audio else ChatAction.UPLOAD_VIDEO
                    )
                for index, part in enumerate(media.parts, 1):
                    if total > 1:
                        await _edit(status, f"📤 Uploading part {index}/{total}…")
                    else:
                        await _edit(status, "📤 Uploading to Telegram…")
                    await _send_media(reply_to, media, part, index=index, total=total)
                    if index < total:
                        await asyncio.sleep(1)
        finally:
            queue.put_nowait(None)
            with suppress(Exception):
                await reporter


async def _progress_reporter(
    status: Message, queue: asyncio.Queue[str | None]
) -> None:
    last_edit = 0.0
    while True:
        item = await queue.get()
        if item is None:
            return
        while not queue.empty():
            next_item = queue.get_nowait()
            if next_item is None:
                return
            item = next_item
        now = asyncio.get_running_loop().time()
        if now - last_edit < 1.5:
            continue
        last_edit = now
        await _edit(status, item)


async def _send_media(
    reply_to: Message,
    media: Media,
    part: MediaPart,
    *,
    index: int,
    total: int,
) -> None:
    caption = _caption(media, part, index, total)
    timeout_args: dict[str, Any] = {"read_timeout": 60, "write_timeout": 600}

    try:
        if media.is_audio:
            if total == 1:
                title = truncate(media.title, 64)
            else:
                suffix = f" (part {index}/{total})"
                title = truncate(media.title, 64 - len(suffix)) + suffix
            await _with_flood_retry(
                lambda: reply_to.reply_audio(
                    audio=str(part.path),
                    title=title,
                    performer=truncate(media.uploader, 64) if media.uploader else None,
                    duration=part.duration,
                    caption=caption,
                    **timeout_args,
                )
            )
        else:
            await _with_flood_retry(
                lambda: reply_to.reply_video(
                    video=str(part.path),
                    duration=part.duration,
                    width=media.width,
                    height=media.height,
                    supports_streaming=True,
                    caption=caption,
                    **timeout_args,
                )
            )
    except TelegramError:
        logger.warning("Falling back to a document upload for %s", part.path, exc_info=True)
        await _with_flood_retry(
            lambda: reply_to.reply_document(
                document=str(part.path),
                caption=caption,
                **timeout_args,
            )
        )


def _caption(media: Media, part: MediaPart, index: int, total: int) -> str:
    lines = [truncate(media.title, 200)]
    if media.uploader:
        lines.append(f"👤 {truncate(media.uploader, 100)}")
    if part.duration:
        lines.append(f"⏱ {format_duration(part.duration)}")
    if total > 1:
        lines.append(f"📦 Part {index}/{total}")
    return truncate("\n".join(lines), 1024)


async def _with_flood_retry(send: Callable[[], Awaitable[Any]]) -> Any:
    try:
        return await send()
    except RetryAfter as exc:
        retry_after = exc.retry_after
        seconds = (
            retry_after.total_seconds()
            if isinstance(retry_after, timedelta)
            else float(retry_after)
        )
        logger.warning("Telegram flood limit; retrying in %.0f seconds", seconds)
        await asyncio.sleep(seconds + 1)
        return await send()


async def _edit(message: Message, text: str) -> None:
    with suppress(TelegramError):
        await message.edit_text(text)


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.error("Unhandled exception", exc_info=context.error)
    if isinstance(update, Update) and update.effective_message is not None:
        with suppress(TelegramError):
            await update.effective_message.reply_text(
                "❌ Something went wrong. Please try again."
            )
