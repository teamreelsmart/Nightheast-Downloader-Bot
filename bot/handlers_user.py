"""User handlers: profile, bilingual UI, thumbnail previews, UPI QR, Mini App, download."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from html import escape
import logging
import math
from pathlib import Path
import shutil
from typing import Any
from urllib.parse import quote
from uuid import uuid4

from telethon import events
from telethon.tl.types import DocumentAttributeVideo

try:
    from telethon.utils import pack_bot_file_id
except Exception:  # pragma: no cover
    pack_bot_file_id = None

from bot.bot_api import btn_cb, btn_url, btn_webapp
from bot.database import BotSettings, UserRecord
from bot.downloader import (
    DownloadError,
    SlowDownloadError,
    download_file,
    download_hls_video,
    download_thumbnail,
    fetch_bytes,
)
from bot.fonts import render_file_caption, small_caps
from bot.force_join import build_force_join_prompt, get_missing_channels
from bot.i18n import t
from bot.media import (
    convert_image_to_jpeg_bytes,
    is_video_file,
    prepare_streamable_video,
    prepare_thumbnail,
    probe_video,
)
from bot.progress import ProgressTracker, format_bytes
from bot.qr_payment import generate_upi_qr_png
from bot.state import AppState, PendingBatch, UserPrompt
from bot.nightheast_api import (
    NightheastApiError,
    NightheastFile,
    extract_nightheast_input,
    fetch_nightheast_with_rotation,
    pick_lowest_quality_stream,
    sort_stream_qualities,
)

logger = logging.getLogger(__name__)

TELEGRAM_HARD_MAX_BYTES = 2000 * 1024 * 1024  # 2000 MiB (~2 GB)
FILES_PER_PAGE = 8


def _requires_ad_for_watch(settings: BotSettings, user: UserRecord) -> bool:
    """Return True when every video watch must be unlocked by an ad first."""
    return bool(
        (not user.is_premium)
        and settings.free_daily_limit == 0
        and settings.ads_enabled
        and settings.monetag_zone_id
    )


def _plan_limits(settings: BotSettings, user: UserRecord) -> tuple[int | None, int]:
    if user.is_premium:
        return None, min(TELEGRAM_HARD_MAX_BYTES, settings.premium_max_file_size_bytes)
    effective_daily = settings.free_daily_limit + max(0, user.bonus_downloads)
    return (
        effective_daily,
        min(TELEGRAM_HARD_MAX_BYTES, settings.free_max_file_size_bytes),
    )


def _format_autodel_label(seconds: int) -> str:
    if seconds >= 3600 and seconds % 3600 == 0:
        return f"{seconds // 3600} hour(s)"
    if seconds >= 60 and seconds % 60 == 0:
        return f"{seconds // 60} minute(s)"
    return f"{seconds} second(s)"


def _sorted_stream_qualities(streams: dict[str, str]) -> list[str]:
    return [q for q, _ in sort_stream_qualities(streams)]


async def _schedule_telegram_delete(
    client: Any, chat_id: int, message_id: int, delay_seconds: int
) -> None:
    try:
        await asyncio.sleep(delay_seconds)
        await client.delete_messages(chat_id, [message_id])
    except Exception:
        pass


def _video_special_link(bot_username: str, video_id: str) -> str:
    clean_bot = (bot_username or "").lstrip("@").strip()
    if not clean_bot or not video_id:
        return ""
    return f"https://t.me/{clean_bot}?start=vid_{video_id}"


def _video_telegram_share_url(special_link: str, title: str) -> str:
    if not special_link:
        return ""
    msg = f"🎬 Watch / Download: {title}"
    return (
        f"https://t.me/share/url?url={quote(special_link, safe='')}"
        f"&text={quote(msg, safe='')}"
    )


def _file_share_buttons(
    lang: str, bot_username: str, video_id: str
) -> list[list[dict[str, Any]]] | None:
    if not bot_username or not video_id:
        return None
    return [[btn_cb(t(lang, "btn_share_video"), f"shr:{video_id}", style="primary")]]


def _build_home_view(
    settings: BotSettings, user: UserRecord, public_base_url: str = ""
) -> tuple[str, list[list[dict[str, Any]]]]:
    lang = user.language
    daily_limit, max_bytes = _plan_limits(settings, user)
    if user.is_premium:
        plan_line = t(lang, "plan_premium_line")
    elif settings.free_daily_limit == 0:
        credits_left = max(0, (daily_limit or 0) - user.daily_count)
        plan_line = t(lang, "plan_ad_required_line", credits=credits_left)
    else:
        plan_line = t(lang, "plan_free_line", used=user.daily_count, limit=daily_limit)

    header = f"⚡ <b>{small_caps('Nightheast Downloader Bot')}</b>"
    body = (
        settings.welcome_text.strip()
        if settings.welcome_text.strip()
        else t(lang, "welcome_default")
    )

    text = (
        f"{header}\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"{body}\n\n"
        f"{plan_line}\n"
        f"{t(lang, 'max_size_line', size=format_bytes(max_bytes))}"
    )

    buttons: list[list[dict[str, Any]]] = [
        [
            btn_cb(
                t(lang, "btn_premium", price=settings.premium_price_inr),
                "prem:view",
                style="success",
            ),
            btn_cb(t(lang, "btn_profile"), "usr:profile", style="primary"),
        ]
    ]
    second_row: list[dict[str, Any]] = [
        btn_cb(t(lang, "btn_history"), "usr:history:1"),
        btn_cb(t(lang, "btn_help"), "usr:help"),
    ]
    if public_base_url.startswith("https://"):
        second_row.append(
            btn_webapp(t(lang, "btn_miniapp"), f"{public_base_url}/miniapp", style="primary")
        )
    if settings.support_url:
        second_row.append(
            btn_url(t(lang, "btn_support"), settings.support_url, style="primary")
        )
    buttons.append(second_row)
    return text, buttons


def _build_profile_view(
    settings: BotSettings, user: UserRecord
) -> tuple[str, list[list[dict[str, Any]]]]:
    lang = user.language
    daily_limit, max_bytes = _plan_limits(settings, user)
    if user.is_premium:
        expiry = (
            user.premium_until.strftime("%Y-%m-%d")
            if user.premium_until
            else "Lifetime"
        )
        quota_str = "♾ Unlimited"
        plan_str = f"💎 Premium ({expiry})"
    else:
        remaining = max(0, (daily_limit or 0) - user.daily_count)
        quota_str = f"{remaining} / {daily_limit}"
        plan_str = "🆓 Free"

    target_lang = "en" if lang == "hinglish" else "hinglish"
    text = (
        f"👤 <b>{small_caps(t(lang, 'profile_title'))}</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        + t(
            lang,
            "profile_body",
            user_id=user.user_id,
            name=escape(user.first_name or "-"),
            username=f"@{escape(user.username)}" if user.username else "-",
            lang_label=t(lang, "profile_lang_name"),
            plan_str=plan_str,
            quota_str=quota_str,
            max_size=format_bytes(max_bytes),
            total_dl=user.total_downloads,
            total_data=format_bytes(user.total_bytes),
        )
    )
    buttons = [
        [
            btn_cb(
                t(lang, "btn_upgrade", price=settings.premium_price_inr),
                "prem:view",
                style="success",
            ),
            btn_cb(
                t(lang, "btn_switch_lang"),
                f"usr:lang:{target_lang}",
                style="primary",
            ),
        ],
        [
            btn_cb(t(lang, "btn_history"), "usr:history:1", style="primary"),
            btn_cb(t(lang, "btn_back"), "usr:home"),
        ],
    ]
    return text, buttons


def _build_premium_view(
    settings: BotSettings, user: UserRecord
) -> tuple[str, list[list[dict[str, Any]]]]:
    lang = user.language
    if user.is_premium:
        expiry = (
            user.premium_until.strftime("%Y-%m-%d")
            if user.premium_until
            else "Lifetime"
        )
        text = (
            f"💎 <b>{small_caps('Your Premium Plan')}</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            + t(
                lang,
                "premium_already",
                expiry=expiry,
                max_size=format_bytes(settings.premium_max_file_size_bytes),
            )
        )
        buttons = [[btn_cb(t(lang, "btn_back"), "usr:home")]]
        return text, buttons

    text = (
        f"💎 <b>{small_caps('Premium Plan')} — ₹{settings.premium_price_inr} / {settings.premium_days} Days</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        + t(
            lang,
            "premium_offer",
            max_size=format_bytes(settings.premium_max_file_size_bytes),
            price=settings.premium_price_inr,
            days=settings.premium_days,
        )
    )
    buttons = [
        [
            btn_cb(
                t(lang, "btn_buy_now", price=settings.premium_price_inr),
                "prem:buy",
                style="success",
            )
        ],
        [btn_cb(t(lang, "btn_back"), "usr:home")],
    ]
    return text, buttons


async def _build_limit_reached_response(
    state: AppState,
    settings: BotSettings,
    user: UserRecord,
    tb_file: NightheastFile,
    *,
    refresh_cb: str = "",
) -> tuple[str, list[list[dict[str, Any]]]]:
    """Build daily-limit-ended / ad-required card with Mini App stream & ad unlock options."""
    lang = user.language
    lowest = pick_lowest_quality_stream(tb_file.fast_stream_url)
    buttons: list[list[dict[str, Any]]] = []
    ads_active = bool(settings.ads_enabled and settings.monetag_zone_id)
    base_url = state.config.public_base_url
    ad_mode_zero = settings.free_daily_limit == 0

    stream_note = ""
    if lowest is not None:
        quality, stream_url = lowest
        if base_url.startswith("https://"):
            token = await state.db.create_stream_token(
                user_id=user.user_id,
                title=tb_file.name,
                quality=quality,
                stream_url=stream_url,
                streams=tb_file.fast_stream_url if ad_mode_zero else {quality: stream_url},
                subtitle_url=tb_file.subtitle_url,
                size_label=tb_file.size_formatted or format_bytes(tb_file.size),
                duration=tb_file.duration,
                is_limit_stream=True,
                thumbnail=tb_file.thumbnail,
                require_ad=(ad_mode_zero and ads_active),
            )
            player_url = f"{base_url}/miniapp/player?token={token}"
            if ad_mode_zero and ads_active:
                btn_label = t(lang, "btn_watch_ad_play")
                stream_note = t(lang, "ad_required_stream_note")
            elif ads_active:
                btn_label = t(lang, "btn_watch_ad_low_miniapp", quality=quality)
                stream_note = t(lang, "limit_stream_note", quality=escape(quality))
            else:
                btn_label = t(lang, "btn_watch_low_miniapp", quality=quality)
                stream_note = t(lang, "limit_stream_note", quality=escape(quality))
            buttons.append([btn_webapp(btn_label, player_url, style="primary")])
        else:
            stream_note = t(lang, "limit_no_https", quality=escape(quality))

    if base_url.startswith("https://") and ads_active:
        ad_row = [
            btn_webapp(
                t(lang, "btn_watch_ad_download", bonus=max(1, settings.bonus_per_ad))
                if ad_mode_zero
                else t(lang, "btn_earn_bonus"),
                f"{base_url}/miniapp?tab=account&need=1",
                style="primary",
            )
        ]
        if refresh_cb:
            ad_row.append(
                btn_cb(t(lang, "btn_refresh_preview"), refresh_cb, style="success")
            )
        buttons.append(ad_row)

    buttons.append(
        [
            btn_cb(
                t(lang, "btn_upgrade", price=settings.premium_price_inr),
                "prem:view",
                style="success",
            )
        ]
    )

    if ad_mode_zero:
        text = t(
            lang,
            "ad_required_msg",
            title=small_caps("Watch Ad to Unlock"),
            name=escape(tb_file.name),
            stream_note=stream_note,
            price=settings.premium_price_inr,
            days=settings.premium_days,
        )
    else:
        text = t(
            lang,
            "limit_reached_msg",
            title=small_caps("Daily Download Limit Reached"),
            limit=settings.free_daily_limit,
            name=escape(tb_file.name),
            stream_note=stream_note,
            price=settings.premium_price_inr,
            days=settings.premium_days,
        )
    return text, buttons


async def _fetch_thumb_jpeg(url: str | None) -> bytes | None:
    if not url:
        return None
    raw_thumb = await fetch_bytes(url)
    if not raw_thumb:
        return None
    return await convert_image_to_jpeg_bytes(raw_thumb)


async def _archive_video_to_channel(
    state: AppState,
    log_channel_id: str,
    video_id: str,
    terabox_url: str,
    tb_file: NightheastFile,
    submitted_by: int,
    thumb_jpg: bytes | None = None,
) -> None:
    """Best-effort backup of submitted video link & metadata to a private channel."""
    if not log_channel_id:
        return
    try:
        target_chat = (
            int(log_channel_id) if log_channel_id.lstrip("-").isdigit() else log_channel_id
        )
        size_str = tb_file.size_formatted or format_bytes(tb_file.size)
        qualities = ", ".join(_sorted_stream_qualities(tb_file.fast_stream_url)) or "N/A"
        caption = (
            f"🗂 <b>Saved Video #<code>{escape(video_id)}</code></b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"🎬 <b>Name:</b> <code>{escape(tb_file.name)}</code>\n"
            f"📦 <b>Size:</b> {escape(size_str)} | 🎞 <b>Quality:</b> {escape(tb_file.quality or 'HD')}\n"
            f"📺 <b>Streams:</b> {escape(qualities)} | ⏱ {escape(tb_file.duration or 'N/A')}\n"
            f"👤 <b>User ID:</b> <code>{submitted_by}</code>\n"
            f"🔗 <b>Link:</b> {escape(terabox_url)}"
        )
        if thumb_jpg is None:
            thumb_jpg = await _fetch_thumb_jpeg(tb_file.thumbnail)
        if thumb_jpg:
            await state.bot_api.send_photo(
                chat_id=target_chat,
                photo_bytes=thumb_jpg,
                filename="archive.jpg",
                caption=caption,
            )
        else:
            await state.bot_api.send_message(chat_id=target_chat, text=caption)
    except Exception as exc:
        logger.warning("Archive channel backup failed (%s): %s", log_channel_id, exc)


async def _send_file_preview(
    state: AppState,
    chat_id: int,
    user: UserRecord,
    settings: BotSettings,
    token: str,
    idx: int,
    tb_file: NightheastFile,
    *,
    terabox_url: str = "",
    replace_message_id: int | None = None,
    show_back_to_folder: bool = False,
    pre_fetched_thumb: bytes | None = None,
) -> None:
    """Send rich file preview (thumbnail + details + Download / Mini App buttons)."""
    lang = user.language
    daily_limit, max_bytes = _plan_limits(settings, user)
    size_str = tb_file.size_formatted or format_bytes(tb_file.size)
    stream_qualities = _sorted_stream_qualities(tb_file.fast_stream_url)
    qualities_str = ", ".join(stream_qualities) if stream_qualities else "N/A"
    ads_active = bool(settings.ads_enabled and settings.monetag_zone_id)
    ad_mode_zero = settings.free_daily_limit == 0
    watch_needs_ad = _requires_ad_for_watch(settings, user)

    limit_reached = daily_limit is not None and user.daily_count >= daily_limit
    if user.is_premium:
        quota_status = "💎 Unlimited"
    elif ad_mode_zero and limit_reached:
        quota_status = t(lang, "ad_required_badge")
    elif ad_mode_zero:
        left = max(0, (daily_limit or 0) - user.daily_count)
        quota_status = f"🎬 Ad Mode ({left} DL credit left)"
    elif limit_reached:
        quota_status = t(
            lang, "limit_reached_badge", used=user.daily_count, limit=daily_limit
        )
    else:
        left = max(0, (daily_limit or 0) - user.daily_count)
        quota_status = f"🆓 {left}/{daily_limit} left today"

    caption = t(
        lang,
        "preview_card",
        name=escape(tb_file.name),
        size=escape(size_str),
        quality=escape(tb_file.quality or "HD"),
        stream_qualities=escape(qualities_str),
        duration=escape(tb_file.duration or "N/A"),
        quota_status=quota_status,
    )

    buttons: list[list[dict[str, Any]]] = []
    action_row: list[dict[str, Any]] = []
    base_url = state.config.public_base_url

    if limit_reached:
        if ad_mode_zero and ads_active and base_url.startswith("https://"):
            buttons.append(
                [
                    btn_webapp(
                        t(lang, "btn_watch_ad_download", bonus=max(1, settings.bonus_per_ad)),
                        f"{base_url}/miniapp?tab=account&need=1",
                        style="primary",
                    ),
                    btn_cb(
                        t(lang, "btn_refresh_preview"),
                        f"dl:preview:{token}:{idx}",
                        style="success",
                    ),
                ]
            )
        else:
            action_row.append(
                btn_cb(
                    t(lang, "btn_upgrade", price=settings.premium_price_inr),
                    "prem:view",
                    style="success",
                )
            )
    elif tb_file.size > max_bytes or tb_file.size > TELEGRAM_HARD_MAX_BYTES:
        action_row.append(
            btn_cb(
                t(lang, "btn_upgrade", price=settings.premium_price_inr),
                "prem:view",
                style="success",
            )
        )
    else:
        action_row.append(
            btn_cb(t(lang, "btn_download"), f"dl:one:{token}:{idx}", style="success")
        )

    video_id = (
        state.db.make_video_id(terabox_url, tb_file.name) if terabox_url else ""
    )
    if base_url.startswith("https://") and tb_file.fast_stream_url:
        if limit_reached or watch_needs_ad:
            lowest = pick_lowest_quality_stream(tb_file.fast_stream_url)
            if lowest:
                q_low, u_low = lowest
                sorted_qs = _sorted_stream_qualities(tb_file.fast_stream_url)
                token_streams = tb_file.fast_stream_url if (watch_needs_ad and sorted_qs) else {q_low: u_low}
                st_token = await state.db.create_stream_token(
                    user_id=user.user_id,
                    title=tb_file.name,
                    quality=q_low,
                    stream_url=u_low,
                    streams=token_streams,
                    subtitle_url=tb_file.subtitle_url,
                    size_label=size_str,
                    duration=tb_file.duration,
                    is_limit_stream=limit_reached,
                    thumbnail=tb_file.thumbnail,
                    video_id=video_id,
                    require_ad=watch_needs_ad or (limit_reached and ads_active),
                )
                if watch_needs_ad:
                    label = t(lang, "btn_watch_ad_play")
                elif ads_active:
                    label = t(lang, "btn_watch_ad_low_miniapp", quality=q_low)
                else:
                    label = t(lang, "btn_watch_low_miniapp", quality=q_low)
                action_row.append(
                    btn_webapp(
                        label,
                        f"{base_url}/miniapp/player?token={st_token}",
                        style="primary",
                    )
                )
        else:
            sorted_qs = _sorted_stream_qualities(tb_file.fast_stream_url)
            default_q = sorted_qs[-1]
            st_token = await state.db.create_stream_token(
                user_id=user.user_id,
                title=tb_file.name,
                quality=default_q,
                stream_url=tb_file.fast_stream_url[default_q],
                streams=tb_file.fast_stream_url,
                subtitle_url=tb_file.subtitle_url,
                size_label=size_str,
                duration=tb_file.duration,
                is_limit_stream=False,
                thumbnail=tb_file.thumbnail,
                video_id=video_id,
                require_ad=False,
            )
            action_row.append(
                btn_webapp(
                    t(lang, "btn_watch_miniapp"),
                    f"{base_url}/miniapp/player?token={st_token}",
                    style="primary",
                )
            )

    if action_row:
        buttons.append(action_row)
    if limit_reached and ad_mode_zero and ads_active and base_url.startswith("https://"):
        buttons.append(
            [
                btn_cb(
                    t(lang, "btn_upgrade", price=settings.premium_price_inr),
                    "prem:view",
                    style="success",
                )
            ]
        )
    is_vid = tb_file.file_type == "video" or is_video_file(Path(tb_file.name), tb_file.file_type)
    if (
        not limit_reached
        and tb_file.size <= max_bytes
        and tb_file.size <= TELEGRAM_HARD_MAX_BYTES
        and tb_file.fast_stream_url
    ):
        sorted_stream_qs = _sorted_stream_qualities(tb_file.fast_stream_url)
        if sorted_stream_qs:
            buttons.append(
                [
                    btn_cb(
                        t(lang, "btn_fast_download", quality=sorted_stream_qs[-1]),
                        f"dl:fast:{token}:{idx}",
                        style="primary",
                    )
                ]
            )
    if video_id and state.bot_username and is_vid:
        buttons.append(
            [btn_cb(t(lang, "btn_share_video"), f"shr:{video_id}", style="primary")]
        )
    if show_back_to_folder:
        buttons.append([btn_cb(t(lang, "btn_back_folder"), f"dl:page:{token}:0")])

    # Fetch thumbnail & convert .webp -> .jpg if available
    thumb_jpg = pre_fetched_thumb if pre_fetched_thumb is not None else await _fetch_thumb_jpeg(tb_file.thumbnail)

    if thumb_jpg:
        sent_id = await state.bot_api.send_photo(
            chat_id=chat_id,
            photo_bytes=thumb_jpg,
            filename="preview.jpg",
            caption=caption,
            buttons=buttons,
            replace_message_id=replace_message_id,
        )
        if sent_id is not None:
            return

    await state.bot_api.edit_or_send(
        chat_id, caption, message_id=replace_message_id, buttons=buttons
    )


def _build_batch_view(
    settings: BotSettings,
    user: UserRecord,
    token: str,
    batch: PendingBatch,
    *,
    public_base_url: str = "",
    page: int = 0,
) -> tuple[str, list[list[dict[str, Any]]]]:
    lang = user.language
    total = len(batch.files)
    total_pages = max(1, (total + FILES_PER_PAGE - 1) // FILES_PER_PAGE)
    page = max(0, min(page, total_pages - 1))
    start = page * FILES_PER_PAGE
    end = min(total, start + FILES_PER_PAGE)

    selected_count = len(batch.selected)
    daily_limit, _ = _plan_limits(settings, user)
    if user.is_premium or daily_limit is None:
        credits_str = "♾ Unlimited"
        shortfall = 0
    else:
        remaining = max(0, daily_limit - user.daily_count)
        credits_str = str(remaining)
        shortfall = max(0, selected_count - remaining)

    lines = [
        f"📁 <b>{small_caps(t(lang, 'folder_title'))} ({total} files)</b>",
        t(
            lang,
            "batch_credit_line",
            credits=credits_str,
            selected=selected_count,
            total=total,
        ),
        f"{t(lang, 'folder_hint')}",
    ]

    buttons: list[list[dict[str, Any]]] = []
    if selected_count > 0 and shortfall == 0:
        buttons.append(
            [
                btn_cb(
                    t(lang, "btn_dl_selected", count=selected_count),
                    f"dl:batch:{token}",
                    style="success",
                )
            ]
        )
    elif shortfall > 0:
        bonus_per_ad = max(1, settings.bonus_per_ad)
        ads_needed = math.ceil(shortfall / bonus_per_ad)
        lines.append(
            t(
                lang,
                "batch_shortfall_note",
                selected=selected_count,
                shortfall=shortfall,
                ads_needed=ads_needed,
            )
        )
        ad_row: list[dict[str, Any]] = []
        if (
            public_base_url.startswith("https://")
            and settings.ads_enabled
            and settings.monetag_zone_id
        ):
            ad_row.append(
                btn_webapp(
                    t(
                        lang,
                        "btn_watch_ads_batch",
                        bonus=bonus_per_ad,
                        shortfall=shortfall,
                    ),
                    f"{public_base_url}/miniapp?tab=account&need={shortfall}",
                    style="primary",
                )
            )
        ad_row.append(
            btn_cb(
                t(lang, "btn_refresh_credits"),
                f"dl:refresh:{token}:{page}",
                style="success",
            )
        )
        buttons.append(ad_row)
        buttons.append(
            [
                btn_cb(
                    t(lang, "btn_upgrade", price=settings.premium_price_inr),
                    "prem:view",
                    style="success",
                )
            ]
        )

    lines.append("")
    buttons.append(
        [
            btn_cb(t(lang, "btn_select_all"), f"dl:selall:{token}:{page}", style="primary"),
            btn_cb(t(lang, "btn_clear_sel"), f"dl:selnone:{token}:{page}"),
        ]
    )

    for idx in range(start, end):
        item = batch.files[idx]
        checked = idx in batch.selected
        mark = "✅" if checked else "⬜"
        size_label = item.size_formatted or format_bytes(item.size)
        extra = f" | {item.quality}" if item.quality else ""
        lines.append(
            f"{mark} {idx + 1}. <code>{escape(item.name)}</code>\n"
            f"   📦 <b>{escape(size_label)}</b>{escape(extra)}"
        )
        short_name = item.name if len(item.name) <= 24 else item.name[:21] + "..."
        buttons.append(
            [
                btn_cb(
                    f"{mark} {idx + 1}. {short_name} ({size_label})",
                    f"dl:tog:{token}:{idx}",
                    style="success" if checked else None,
                ),
                btn_cb("👁", f"dl:preview:{token}:{idx}", style="primary"),
            ]
        )

    if total_pages > 1:
        nav_row: list[dict[str, Any]] = []
        if page > 0:
            nav_row.append(btn_cb("⬅️ Prev", f"dl:page:{token}:{page - 1}"))
        nav_row.append(btn_cb(f"{page + 1}/{total_pages}", "fj:noop"))
        if page + 1 < total_pages:
            nav_row.append(btn_cb("Next ➡️", f"dl:page:{token}:{page + 1}"))
        buttons.append(nav_row)

    return "\n".join(lines), buttons


def _build_upload_caption(
    settings: BotSettings,
    lang: str,
    tb_file: NightheastFile,
    size_bytes: int,
    bot_username: str,
) -> str:
    caption = render_file_caption(
        settings.file_caption,
        file_name=tb_file.name,
        size=format_bytes(size_bytes),
        quality=tb_file.quality,
        duration=tb_file.duration,
        bot_username=bot_username,
    )
    if settings.auto_delete_seconds > 0:
        caption += t(
            lang,
            "autodel_footer",
            time_label=_format_autodel_label(settings.auto_delete_seconds),
        )
    return caption


async def _record_file_history(
    state: AppState,
    *,
    user_id: int,
    terabox_url: str,
    tb_file: NightheastFile,
    video_id: str,
    action: str,
) -> None:
    vid = video_id or (
        state.db.make_video_id(terabox_url, tb_file.name) if terabox_url else ""
    )
    if not vid:
        return
    try:
        await state.db.record_user_history(
            user_id=user_id,
            video_id=vid,
            terabox_url=terabox_url,
            name=tb_file.name,
            size=tb_file.size,
            size_formatted=tb_file.size_formatted or format_bytes(tb_file.size),
            quality=tb_file.quality or "HD",
            duration=tb_file.duration,
            thumbnail=tb_file.thumbnail,
            action=action,
        )
    except Exception as exc:
        logger.debug("History record failed: %s", exc)


async def _build_history_view(
    state: AppState, user: UserRecord, page: int = 1
) -> tuple[str, list[list[dict[str, Any]]]]:
    lang = user.language
    items, total = await state.db.list_user_history(user.user_id, page=page, per_page=6)
    total_pages = max(1, (total + 5) // 6)
    page = max(1, min(page, total_pages))

    header = f"📜 <b>{small_caps(t(lang, 'history_title'))}</b>"
    if not items:
        text = f"{header}\n━━━━━━━━━━━━━━━━━━━━\n{t(lang, 'history_empty')}"
        return text, [[btn_cb(t(lang, "btn_home"), "usr:home", style="primary")]]

    lines = [f"{header} ({total})\n━━━━━━━━━━━━━━━━━━━━"]
    buttons: list[list[dict[str, Any]]] = []
    start_num = (page - 1) * 6 + 1
    for offset, item in enumerate(items):
        num = start_num + offset
        icon = "📥" if item.action == "download" else "▶️"
        size_label = item.size_formatted or format_bytes(item.size)
        lines.append(
            f"{num}. {icon} <code>{escape(item.name)}</code>\n"
            f"   📦 <b>{escape(size_label)}</b> | 🎞 {escape(item.quality)}"
        )
        short = item.name if len(item.name) <= 24 else item.name[:21] + "..."
        buttons.append(
            [
                btn_cb(f"{icon} {num}. {short}", f"usr:hopen:{item.video_id}", style="primary"),
                btn_cb("🔗", f"shr:{item.video_id}"),
            ]
        )

    if total_pages > 1:
        nav: list[dict[str, Any]] = []
        if page > 1:
            nav.append(btn_cb("⬅️ Prev", f"usr:history:{page - 1}"))
        nav.append(btn_cb(f"{page}/{total_pages}", "fj:noop"))
        if page < total_pages:
            nav.append(btn_cb("Next ➡️", f"usr:history:{page + 1}"))
        buttons.append(nav)

    buttons.append(
        [
            btn_cb(t(lang, "btn_clear_history"), "usr:clear_hist", style="danger"),
            btn_cb(t(lang, "btn_home"), "usr:home"),
        ]
    )
    return "\n".join(lines), buttons


async def _process_single_file(
    client: Any,
    state: AppState,
    chat_id: int,
    reply_to_msg_id: int | None,
    user_id: int,
    tb_file: NightheastFile,
    status_msg_id: int,
    *,
    terabox_url: str = "",
    video_id: str = "",
    access_code: str = "",
    prefer_fast_stream: bool = False,
) -> bool:
    """Send via instant Telegram cache if present; else download, upload & cache."""
    settings = await state.db.get_settings()
    user = await state.db.get_user(user_id)
    if user is None:
        return False
    lang = user.language

    if user.is_banned:
        await state.bot_api.edit_or_send(
            chat_id, t(lang, "banned"), message_id=status_msg_id
        )
        return False

    daily_limit, max_bytes = _plan_limits(settings, user)
    if daily_limit is not None and user.daily_count >= daily_limit:
        lim_text, lim_buttons = await _build_limit_reached_response(
            state, settings, user, tb_file
        )
        await state.bot_api.edit_or_send(
            chat_id, lim_text, message_id=status_msg_id, buttons=lim_buttons
        )
        return False

    if tb_file.size > TELEGRAM_HARD_MAX_BYTES:
        await state.bot_api.edit_or_send(
            chat_id,
            t(lang, "telegram_2gb_limit", file_size=format_bytes(tb_file.size)),
            message_id=status_msg_id,
        )
        return False

    if tb_file.size > max_bytes:
        await state.bot_api.edit_or_send(
            chat_id,
            t(
                lang,
                "size_limit_exceeded",
                file_size=format_bytes(tb_file.size),
                max_size=format_bytes(max_bytes),
                price=settings.premium_price_inr,
            ),
            message_id=status_msg_id,
            buttons=[
                [
                    btn_cb(
                        t(lang, "btn_upgrade", price=settings.premium_price_inr),
                        "prem:view",
                        style="success",
                    )
                ]
            ],
        )
        return False

    effective_vid = video_id or (
        state.db.make_video_id(terabox_url, tb_file.name) if terabox_url else ""
    )
    is_vid = tb_file.file_type == "video" or is_video_file(Path(tb_file.name), tb_file.file_type)
    file_buttons = _file_share_buttons(
        lang, state.bot_username, effective_vid if is_vid else ""
    )

    # 1. Try Instant Telegram Cache (0s send, zero bandwidth & zero API credits)
    cached = await state.db.get_cached_file(terabox_url, tb_file.name, tb_file.size)
    if cached is not None:
        cached_size = cached.size or tb_file.size
        caption = _build_upload_caption(
            settings, lang, tb_file, cached_size, state.bot_username
        )
        sent_msg_id: int | None = None
        if cached.tg_file_id:
            sent_msg_id = await state.bot_api.send_cached_media(
                chat_id,
                file_id=cached.tg_file_id,
                is_video=cached.is_video,
                caption=caption,
                buttons=file_buttons,
                reply_to_message_id=reply_to_msg_id,
            )
        if (
            sent_msg_id is None
            and cached.backup_chat_id is not None
            and cached.backup_message_id is not None
        ):
            sent_msg_id = await state.bot_api.copy_message(
                chat_id,
                from_chat_id=cached.backup_chat_id,
                message_id=cached.backup_message_id,
                caption=caption,
                buttons=file_buttons,
                reply_to_message_id=reply_to_msg_id,
            )

        if sent_msg_id is not None:
            await state.db.record_download(user_id, cached_size)
            await _record_file_history(
                state,
                user_id=user_id,
                terabox_url=terabox_url,
                tb_file=tb_file,
                video_id=effective_vid,
                action="download",
            )
            if settings.auto_delete_seconds > 0:
                asyncio.create_task(
                    _schedule_telegram_delete(
                        client, chat_id, sent_msg_id, settings.auto_delete_seconds
                    )
                )
            return True

        await state.db.delete_cached_file(terabox_url, tb_file.name, tb_file.size)

    # Refresh download URL on demand if this preview came from a cached saved entry
    dlink = tb_file.normal_dlink
    streams_map = tb_file.fast_stream_url
    effective_code = (
        access_code
        or tb_file.access_code
        or settings.nightheast_access_code
    )
    if (not dlink or (prefer_fast_stream and not streams_map)) and terabox_url and effective_code:
        try:
            refreshed = await fetch_nightheast_with_rotation(
                state.db,
                state.config.nightheast_api_url,
                terabox_url,
                effective_code,
                auto_rotate=settings.auto_rotate_keys,
            )
            matched = refreshed.files[0] if refreshed.files else None
            if matched:
                if matched.normal_dlink:
                    dlink = matched.normal_dlink
                if matched.fast_stream_url:
                    streams_map = matched.fast_stream_url
        except Exception as exc:
            logger.warning("On-demand dlink refresh failed for %s: %s", tb_file.name, exc)

    sorted_streams = sort_stream_qualities(streams_map)
    best_stream = sorted_streams[-1] if sorted_streams else None

    if not dlink and best_stream is None:
        await state.bot_api.edit_or_send(
            chat_id,
            "❌ <b>Download Link Expired</b>\nPlease send the Nightheast link again.",
            message_id=status_msg_id,
        )
        return False

    if state.download_semaphore.locked():
        await state.bot_api.edit_or_send(
            chat_id,
            t(lang, "queued", title=small_caps("Queued..."), name=escape(tb_file.name)),
            message_id=status_msg_id,
        )

    work_dir = state.config.download_dir / f"{user_id}_{uuid4().hex[:8]}"
    async with state.download_semaphore:
        try:
            use_hls_only = bool(
                (prefer_fast_stream and best_stream is not None)
                or (not dlink and best_stream is not None)
            )
            tracker = ProgressTracker(
                bot_api=state.bot_api,
                chat_id=chat_id,
                message_id=status_msg_id,
                stage_title=t(
                    lang,
                    "stage_fast_download" if use_hls_only else "stage_download",
                ),
                filename=tb_file.name,
            )
            await tracker.update(0, tb_file.size, force=True)

            async def dl_cb(done: int, total: int) -> None:
                await tracker.update(done, total)

            used_fast_stream = False
            if use_hls_only:
                assert best_stream is not None
                file_path = await download_hls_video(
                    m3u8_url=best_stream[1],
                    dest_dir=work_dir,
                    filename=tb_file.name,
                    expected_size=tb_file.size,
                    progress_cb=dl_cb,
                )
                used_fast_stream = True
            else:
                try:
                    # Nightheast download_url returns a non-resumable MPEG-TS (.ts) stream
                    dl_filename = tb_file.download_filename or tb_file.name
                    min_bps = (
                        200 * 1024
                        if (best_stream is not None and tb_file.size > 15 * 1024 * 1024)
                        else 0
                    )
                    file_path = await download_file(
                        url=dlink,
                        dest_dir=work_dir,
                        filename=dl_filename,
                        expected_size=tb_file.size,
                        progress_cb=dl_cb,
                        connections=1,
                        min_speed_bps=min_bps,
                        speed_grace_seconds=18.0,
                        allow_aria2=False,
                    )
                except (SlowDownloadError, DownloadError) as dl_exc:
                    if best_stream is None:
                        raise
                    logger.warning(
                        "Primary download slow/failed for %s (%s); switching to fast HLS (%s)",
                        tb_file.name,
                        dl_exc,
                        best_stream[0],
                    )
                    tracker.reset_stage(t(lang, "stage_fast_download"))
                    await tracker.update(0, tb_file.size, force=True)
                    file_path = await download_hls_video(
                        m3u8_url=best_stream[1],
                        dest_dir=work_dir,
                        filename=tb_file.name,
                        expected_size=tb_file.size,
                        progress_cb=dl_cb,
                    )
                    used_fast_stream = True

            actual_size = file_path.stat().st_size
            if actual_size > max_bytes or actual_size > TELEGRAM_HARD_MAX_BYTES:
                await state.bot_api.edit_or_send(
                    chat_id,
                    t(
                        lang,
                        "size_limit_exceeded",
                        file_size=format_bytes(actual_size),
                        max_size=format_bytes(max_bytes),
                        price=settings.premium_price_inr,
                    ),
                    message_id=status_msg_id,
                )
                return False

            thumb_path: Path | None = None
            attributes: list[Any] | None = None
            supports_streaming = False

            if is_video_file(file_path, tb_file.file_type):
                await state.bot_api.edit_message_text(
                    chat_id,
                    status_msg_id,
                    t(
                        lang,
                        "preparing_video",
                        title=small_caps("Preparing Streamable Video..."),
                        name=escape(tb_file.name),
                    ),
                )
                raw_thumb: Path | None = None
                if tb_file.thumbnail:
                    raw_thumb = await download_thumbnail(
                        tb_file.thumbnail, work_dir / "raw_thumb.webp"
                    )

                meta = await probe_video(file_path)
                file_path = await prepare_streamable_video(file_path, meta)
                actual_size = file_path.stat().st_size
                thumb_path = await prepare_thumbnail(
                    file_path, raw_thumb, work_dir, duration_sec=meta.duration
                )
                supports_streaming = True
                attributes = [
                    DocumentAttributeVideo(
                        duration=meta.duration,
                        w=meta.width or 1280,
                        h=meta.height or 720,
                        supports_streaming=True,
                    )
                ]

            tracker.reset_stage(t(lang, "stage_upload"))
            await tracker.update(0, actual_size, force=True)

            async def ul_cb(sent: int, total: int) -> None:
                await tracker.update(sent, total)

            caption = _build_upload_caption(
                settings, lang, tb_file, actual_size, state.bot_username
            )

            sent_msg = await client.send_file(
                chat_id,
                file=str(file_path),
                caption=caption,
                parse_mode="html",
                thumb=str(thumb_path) if thumb_path else None,
                attributes=attributes,
                supports_streaming=supports_streaming,
                reply_to=reply_to_msg_id,
                progress_callback=ul_cb,
            )

            if sent_msg is not None and file_buttons:
                await state.bot_api.edit_message_reply_markup(
                    chat_id, sent_msg.id, buttons=file_buttons
                )

            if sent_msg is not None and getattr(sent_msg, "media", None) is not None:
                tg_file_id = ""
                if pack_bot_file_id is not None:
                    try:
                        tg_file_id = pack_bot_file_id(sent_msg.media) or ""
                    except Exception:
                        tg_file_id = ""
                backup_chat_id: int | str | None = None
                backup_msg_id: int | None = None
                if settings.log_channel_id:
                    target_chat: int | str = (
                        int(settings.log_channel_id)
                        if settings.log_channel_id.lstrip("-").isdigit()
                        else settings.log_channel_id
                    )
                    try:
                        backup_msg_id = await state.bot_api.copy_message(
                            target_chat,
                            from_chat_id=chat_id,
                            message_id=sent_msg.id,
                        )
                        if backup_msg_id is not None:
                            backup_chat_id = target_chat
                    except Exception:
                        pass
                if not used_fast_stream and (tg_file_id or backup_msg_id is not None):
                    try:
                        await state.db.save_cached_file(
                            terabox_url=terabox_url,
                            name=tb_file.name,
                            size=actual_size,
                            quality=tb_file.quality,
                            duration=tb_file.duration,
                            tg_file_id=tg_file_id,
                            is_video=supports_streaming,
                            backup_chat_id=backup_chat_id,
                            backup_message_id=backup_msg_id,
                        )
                    except Exception as exc:
                        logger.warning("Failed saving cached file metadata: %s", exc)

            await state.db.record_download(user_id, actual_size)
            await _record_file_history(
                state,
                user_id=user_id,
                terabox_url=terabox_url,
                tb_file=tb_file,
                video_id=effective_vid,
                action="download",
            )

            if settings.auto_delete_seconds > 0 and sent_msg is not None:
                asyncio.create_task(
                    _schedule_telegram_delete(
                        client, chat_id, sent_msg.id, settings.auto_delete_seconds
                    )
                )

            return True

        except DownloadError as exc:
            await state.bot_api.edit_or_send(
                chat_id,
                f"❌ <b>Download Failed</b>\n<code>{escape(str(exc))}</code>",
                message_id=status_msg_id,
            )
            return False
        except Exception as exc:
            logger.exception("Error processing file %s", tb_file.name)
            await state.bot_api.edit_or_send(
                chat_id,
                f"❌ <b>Error</b>\n<code>{escape(str(exc))}</code>",
                message_id=status_msg_id,
            )
            return False
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)


async def _notify_admins_new_user(
    state: AppState,
    user: UserRecord,
    settings: BotSettings,
    *,
    full_name: str = "",
    start_arg: str = "",
) -> None:
    """Send a first-time user alert to all configured admins."""
    if not settings.notify_new_users or not state.config.admin_ids:
        return
    try:
        total_users = await state.db.count_users()
    except Exception:
        total_users = 0

    display_name = full_name or user.first_name or "User"
    username_line = f"@{escape(user.username)}" if user.username else "<i>None</i>"
    param_line = f"\n🔖 <b>Start Param:</b> <code>{escape(start_arg)}</code>" if start_arg else ""
    total_line = f"\n👥 <b>Total Users:</b> <b>{total_users}</b>" if total_users > 0 else ""

    text = (
        f"🆕 <b>{small_caps('New User Started Bot!')}</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"👤 <b>Name:</b> <a href=\"tg://user?id={user.user_id}\">{escape(display_name)}</a>\n"
        f"🔗 <b>Username:</b> {username_line}\n"
        f"🆔 <b>User ID:</b> <code>{user.user_id}</code>"
        f"{param_line}{total_line}"
    )
    buttons = [
        [
            btn_cb("👤 User Info", f"adm:uinfo:{user.user_id}", style="primary"),
            btn_cb("⚙️ Alert Settings", "adm:settings"),
        ]
    ]

    async def _send_one(admin_id: int) -> None:
        try:
            await state.bot_api.send_message(admin_id, text, buttons=buttons)
        except Exception as exc:
            logger.warning(
                "Failed to notify admin %s about new user %s: %s",
                admin_id,
                user.user_id,
                exc,
            )

    await asyncio.gather(*(_send_one(aid) for aid in state.config.admin_ids))


async def run_premium_expiry_check(state: AppState) -> tuple[int, int]:
    """Notify users whose Premium expires soon or has just expired."""
    settings = await state.db.get_settings()
    renew_cb = "prem:buy" if settings.upi_id else "prem:view"

    reminded = 0
    soon_users = await state.db.find_users_needing_expiry_reminder(within_hours=48)
    for u in soon_users:
        if u.premium_until is None:
            continue
        until_str = u.premium_until.strftime("%Y-%m-%d")
        text = t(
            u.language,
            "prem_expiring_soon",
            title=small_caps("Premium Expiring Soon"),
            expiry=until_str,
        )
        buttons = [
            [
                btn_cb(
                    t(u.language, "btn_renew_now", price=settings.premium_price_inr),
                    renew_cb,
                    style="success",
                )
            ]
        ]
        try:
            await state.bot_api.send_message(u.user_id, text, buttons=buttons)
            reminded += 1
        except Exception as exc:
            logger.debug("Expiry reminder send failed for %s: %s", u.user_id, exc)
        await state.db.mark_expiry_reminded(u.user_id, until_str)

    expired_count = 0
    expired_users = await state.db.expire_due_premium_users()
    for u in expired_users:
        text = t(
            u.language,
            "prem_expired_notice",
            title=small_caps("Premium Plan Expired"),
        )
        buttons = [
            [
                btn_cb(
                    t(u.language, "btn_renew_now", price=settings.premium_price_inr),
                    renew_cb,
                    style="success",
                )
            ]
        ]
        try:
            await state.bot_api.send_message(u.user_id, text, buttons=buttons)
            expired_count += 1
        except Exception as exc:
            logger.debug("Expired notice send failed for %s: %s", u.user_id, exc)

    return reminded, expired_count


async def _open_saved_video_in_bot(
    state: AppState,
    *,
    chat_id: int,
    user: UserRecord,
    settings: BotSettings,
    video_id: str,
    reply_to_message_id: int | None = None,
    replace_message_id: int | None = None,
) -> bool:
    """Open a saved video preview directly from `/start vid_<id>` or `/history`."""
    saved = await state.db.get_saved_video(video_id)
    if saved is None:
        return False

    lang = user.language
    now = datetime.now(timezone.utc)
    cache_mins = max(0, settings.stream_cache_minutes)
    cached_file = await state.db.get_cached_file(saved.terabox_url, saved.name, saved.size)
    streams_fresh = bool(saved.streams) and (
        cache_mins > 0
        and (now - saved.stream_updated_at) <= timedelta(minutes=cache_mins)
    )

    tb_file: NightheastFile | None = None
    files_list: list[NightheastFile] = []
    matched_idx = 0
    status_msg_id = replace_message_id
    effective_code = saved.access_code or settings.nightheast_access_code

    if not cached_file and not streams_fresh and effective_code:
        active_key = await state.db.get_active_api_key()
        if active_key is not None:
            if status_msg_id is None:
                status_msg_id = await state.bot_api.send_message(
                    chat_id,
                    t(lang, "fetching_link", title=small_caps(t(lang, "fetching_title"))),
                    reply_to_message_id=reply_to_message_id,
                )
            try:
                tb_resp = await fetch_nightheast_with_rotation(
                    state.db,
                    state.config.nightheast_api_url,
                    saved.terabox_url,
                    effective_code,
                    auto_rotate=settings.auto_rotate_keys,
                )
                if tb_resp.files:
                    files_list = tb_resp.files
                    matched_idx = 0
                    tb_file = files_list[0]
            except Exception as exc:
                logger.warning("Deep-link refresh failed for %s: %s", video_id, exc)

    if tb_file is None:
        tb_file = NightheastFile(
            name=saved.name,
            file_path=f"/{saved.name}",
            size=saved.size,
            size_formatted=saved.size_formatted or format_bytes(saved.size),
            file_type="video",
            duration=saved.duration,
            quality=saved.quality,
            normal_dlink="",
            fast_stream_url=dict(saved.streams),
            subtitle_url=saved.subtitle_url,
            thumbnail=saved.thumbnail,
            folder="root",
            access_code=effective_code,
        )
        files_list = [tb_file]
        matched_idx = 0

    state.prune_batches()
    tok = uuid4().hex[:10]
    state.pending_batches[tok] = PendingBatch(
        user_id=user.user_id,
        files=files_list,
        terabox_url=saved.terabox_url,
        access_code=effective_code,
    )
    pre_thumb = await state.db.get_saved_video_thumb(saved.id) if saved.has_thumb else None
    await _send_file_preview(
        state,
        chat_id,
        user,
        settings,
        tok,
        matched_idx,
        tb_file,
        terabox_url=saved.terabox_url,
        replace_message_id=status_msg_id,
        pre_fetched_thumb=pre_thumb,
    )
    return True


def register_user_handlers(client: Any, state: AppState) -> None:
    """Register user commands, profile/language, QR payment, previews & downloads."""

    @client.on(events.NewMessage(pattern=r"^/cancel(?:@\w+)?(?:\s|$)"))
    async def cmd_cancel_user(event: Any) -> None:
        prompt = state.user_prompts.pop(event.sender_id, None)
        if prompt:
            user = await state.db.upsert_user(event.sender_id)
            await state.bot_api.edit_or_send(
                event.chat_id,
                t(user.language, "cancelled"),
                message_id=prompt.menu_msg_id,
                buttons=[[btn_cb(t(user.language, "btn_home"), "usr:home", style="primary")]],
            )
            raise events.StopPropagation

    @client.on(events.NewMessage(pattern=r"^/start(?:@\w+)?(?:\s+(.*))?$"))
    async def cmd_start(event: Any) -> None:
        logger.info("Command /start from sender_id=%s", event.sender_id)
        start_arg = (event.pattern_match.group(1) or "").strip()
        sender = await event.get_sender()
        first_name = getattr(sender, "first_name", None)
        last_name = getattr(sender, "last_name", None)
        full_name = " ".join(p for p in (first_name, last_name) if p).strip()
        user, is_new = await state.db.upsert_user_with_status(
            event.sender_id,
            username=getattr(sender, "username", None),
            first_name=first_name,
        )
        lang = user.language
        settings = await state.db.get_settings()
        if is_new and settings.notify_new_users:
            await _notify_admins_new_user(
                state,
                user,
                settings,
                full_name=full_name,
                start_arg=start_arg,
            )

        if user.is_banned:
            await state.bot_api.send_message(
                event.chat_id, t(lang, "banned"), reply_to_message_id=event.id
            )
            return

        if settings.maintenance_mode and event.sender_id not in state.config.admin_ids:
            await state.bot_api.send_message(
                event.chat_id, t(lang, "maintenance"), reply_to_message_id=event.id
            )
            return

        missing = await get_missing_channels(
            client, event.sender_id, settings.force_join_channels
        )
        if missing:
            text, buttons = build_force_join_prompt(missing, lang=lang)
            await state.bot_api.send_message(
                event.chat_id, text, buttons=buttons, reply_to_message_id=event.id
            )
            return

        if start_arg.startswith("vid_"):
            video_id = start_arg[4:].strip()
            if await _open_saved_video_in_bot(
                state,
                chat_id=event.chat_id,
                user=user,
                settings=settings,
                video_id=video_id,
                reply_to_message_id=event.id,
            ):
                return

        text, buttons = _build_home_view(settings, user, state.config.public_base_url)
        await state.bot_api.send_message(
            event.chat_id, text, buttons=buttons, reply_to_message_id=event.id
        )

    @client.on(events.NewMessage(pattern=r"^/(?:profile|myplan|status)(?:@\w+)?(?:\s|$)"))
    async def cmd_profile(event: Any) -> None:
        logger.info("Command /profile from sender_id=%s", event.sender_id)
        sender = await event.get_sender()
        user = await state.db.upsert_user(
            event.sender_id,
            username=getattr(sender, "username", None),
            first_name=getattr(sender, "first_name", None),
        )
        settings = await state.db.get_settings()
        text, buttons = _build_profile_view(settings, user)
        await state.bot_api.send_message(
            event.chat_id, text, buttons=buttons, reply_to_message_id=event.id
        )

    @client.on(events.NewMessage(pattern=r"^/(?:language|lang)(?:@\w+)?(?:\s|$)"))
    async def cmd_language(event: Any) -> None:
        logger.info("Command /language from sender_id=%s", event.sender_id)
        user = await state.db.upsert_user(event.sender_id)
        text = (
            f"🌐 <b>{small_caps('Select Language')}</b>\n\n"
            f"Current: <b>{t(user.language, 'profile_lang_name')}</b>"
        )
        buttons = [
            [
                btn_cb("🇮🇳 Hinglish", "usr:lang:hinglish", style="primary"),
                btn_cb("🇬🇧 English", "usr:lang:en", style="primary"),
            ],
            [btn_cb(t(user.language, "btn_profile"), "usr:profile")],
        ]
        await state.bot_api.send_message(
            event.chat_id, text, buttons=buttons, reply_to_message_id=event.id
        )

    @client.on(events.NewMessage(pattern=r"^/history(?:@\w+)?(?:\s|$)"))
    async def cmd_history(event: Any) -> None:
        logger.info("Command /history from sender_id=%s", event.sender_id)
        sender = await event.get_sender()
        user = await state.db.upsert_user(
            event.sender_id,
            username=getattr(sender, "username", None),
            first_name=getattr(sender, "first_name", None),
        )
        text, buttons = await _build_history_view(state, user, page=1)
        await state.bot_api.send_message(
            event.chat_id, text, buttons=buttons, reply_to_message_id=event.id
        )

    @client.on(events.NewMessage(pattern=r"^/premium(?:@\w+)?(?:\s|$)"))
    async def cmd_premium(event: Any) -> None:
        logger.info("Command /premium from sender_id=%s", event.sender_id)
        sender = await event.get_sender()
        user = await state.db.upsert_user(
            event.sender_id,
            username=getattr(sender, "username", None),
            first_name=getattr(sender, "first_name", None),
        )
        settings = await state.db.get_settings()
        text, buttons = _build_premium_view(settings, user)
        await state.bot_api.send_message(
            event.chat_id, text, buttons=buttons, reply_to_message_id=event.id
        )

    @client.on(events.CallbackQuery(pattern=rb"^usr:"))
    async def handle_user_nav_cb(event: Any) -> None:
        data = event.data.decode("utf-8", errors="ignore")
        user = await state.db.upsert_user(event.sender_id)
        settings = await state.db.get_settings()

        if data == "usr:home":
            text, buttons = _build_home_view(settings, user, state.config.public_base_url)
            await state.bot_api.edit_or_send(
                event.chat_id, text, message_id=event.message_id, buttons=buttons
            )
            await event.answer()
            return

        if data in ("usr:profile", "usr:plan"):
            text, buttons = _build_profile_view(settings, user)
            await state.bot_api.edit_or_send(
                event.chat_id, text, message_id=event.message_id, buttons=buttons
            )
            await event.answer()
            return

        if data.startswith("usr:lang:"):
            target_lang = data.split(":")[2]
            user = await state.db.set_user_language(event.sender_id, target_lang)
            text, buttons = _build_profile_view(settings, user)
            await state.bot_api.edit_or_send(
                event.chat_id, text, message_id=event.message_id, buttons=buttons
            )
            await event.answer(
                "Language: English" if user.language == "en" else "Language: Hinglish"
            )
            return

        if data == "usr:help":
            lang = user.language
            text = (
                f"❓ <b>{small_caps(t(lang, 'help_title'))}</b>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                + t(lang, "help_body")
            )
            await state.bot_api.edit_or_send(
                event.chat_id,
                text,
                message_id=event.message_id,
                buttons=[[btn_cb(t(lang, "btn_back"), "usr:home")]],
            )
            await event.answer()
            return

        if data.startswith("usr:history:"):
            page = int(data.split(":")[2]) if data.split(":")[2].isdigit() else 1
            text, buttons = await _build_history_view(state, user, page=page)
            await state.bot_api.edit_or_send(
                event.chat_id, text, message_id=event.message_id, buttons=buttons
            )
            await event.answer()
            return

        if data == "usr:clear_hist":
            await state.db.clear_user_history(event.sender_id)
            text, buttons = await _build_history_view(state, user, page=1)
            await state.bot_api.edit_or_send(
                event.chat_id, text, message_id=event.message_id, buttons=buttons
            )
            await event.answer(t(user.language, "history_cleared"))
            return

        if data.startswith("usr:hopen:"):
            video_id = data.split(":", maxsplit=2)[2]
            await event.answer("Opening video...")
            ok = await _open_saved_video_in_bot(
                state,
                chat_id=event.chat_id,
                user=user,
                settings=settings,
                video_id=video_id,
                replace_message_id=event.message_id,
            )
            if not ok:
                await event.answer(t(user.language, "link_expired"), alert=True)
            return

    @client.on(events.CallbackQuery(pattern=rb"^shr:"))
    async def handle_share_video_cb(event: Any) -> None:
        video_id = event.data.decode("utf-8", errors="ignore").split(":", maxsplit=1)[1]
        user = await state.db.upsert_user(event.sender_id)
        lang = user.language
        special_link = _video_special_link(state.bot_username, video_id)
        if not special_link:
            await event.answer("Bot username unavailable.", alert=True)
            return
        saved = await state.db.get_saved_video(video_id)
        title = saved.name if saved else "Nightheast Video"
        share_url = _video_telegram_share_url(special_link, title)
        card = t(
            lang,
            "share_link_card",
            title=small_caps("Special Shareable Link"),
            name=escape(title),
            url=escape(special_link),
        )
        await state.bot_api.send_message(
            event.chat_id,
            card,
            buttons=[[btn_url(t(lang, "btn_send_share"), share_url, style="success")]],
            reply_to_message_id=event.message_id,
        )
        await event.answer("🔗 Special link generated!")

    @client.on(events.CallbackQuery(pattern=rb"^prem:"))
    async def handle_premium_cb(event: Any) -> None:
        data = event.data.decode("utf-8", errors="ignore")
        user = await state.db.upsert_user(event.sender_id)
        lang = user.language
        settings = await state.db.get_settings()

        if data == "prem:view":
            state.user_prompts.pop(event.sender_id, None)
            text, buttons = _build_premium_view(settings, user)
            await state.bot_api.edit_or_send(
                event.chat_id, text, message_id=event.message_id, buttons=buttons
            )
            await event.answer()
            return

        if data == "prem:buy":
            if not settings.upi_id:
                await event.answer(t(lang, "upi_not_set"), alert=True)
                return

            try:
                qr_bytes = generate_upi_qr_png(
                    upi_id=settings.upi_id,
                    payee_name=settings.upi_name,
                    amount_inr=settings.premium_price_inr,
                    user_id=event.sender_id,
                )
            except Exception as exc:
                await event.answer(f"QR error: {exc}", alert=True)
                return

            caption = t(
                lang,
                "qr_caption",
                title=small_caps("Scan & Pay via UPI"),
                price=settings.premium_price_inr,
                days=settings.premium_days,
                upi_id=escape(settings.upi_id),
                user_id=event.sender_id,
            )
            buttons = [
                [
                    btn_cb(
                        t(lang, "btn_send_ss"),
                        "prem:send_ss",
                        style="primary",
                    )
                ],
                [btn_cb(t(lang, "btn_cancel"), "prem:cancel", style="danger")],
            ]
            await state.bot_api.send_photo(
                chat_id=event.chat_id,
                photo_bytes=qr_bytes,
                filename=f"upi_{event.sender_id}.png",
                caption=caption,
                buttons=buttons,
                replace_message_id=event.message_id,
            )
            await event.answer()
            return

        if data == "prem:send_ss":
            state.user_prompts[event.sender_id] = UserPrompt(
                "awaiting_payment_screenshot", event.message_id
            )
            prompt_text = t(
                lang,
                "send_ss_prompt",
                title=small_caps("Send Payment Screenshot"),
            )
            ok, _ = await state.bot_api.edit_message_caption(
                chat_id=event.chat_id,
                message_id=event.message_id,
                caption=prompt_text,
                buttons=[[btn_cb(t(lang, "btn_cancel"), "prem:cancel", style="danger")]],
            )
            if not ok:
                await state.bot_api.send_message(
                    event.chat_id,
                    prompt_text,
                    buttons=[[btn_cb(t(lang, "btn_cancel"), "prem:cancel", style="danger")]],
                )
            await event.answer()
            return

        if data == "prem:cancel":
            state.user_prompts.pop(event.sender_id, None)
            text, buttons = _build_home_view(settings, user, state.config.public_base_url)
            await state.bot_api.edit_or_send(
                event.chat_id, text, message_id=event.message_id, buttons=buttons
            )
            await event.answer()
            return

    @client.on(events.NewMessage(func=lambda e: e.sender_id in state.user_prompts))
    async def handle_user_prompt_input(event: Any) -> None:
        if not event.is_private:
            return
        text = (event.raw_text or "").strip()
        if text.startswith("/"):
            return

        prompt = state.user_prompts.get(event.sender_id)
        if prompt is None or prompt.mode != "awaiting_payment_screenshot":
            return

        user = await state.db.upsert_user(event.sender_id)
        lang = user.language
        if not event.photo:
            await state.bot_api.send_message(
                event.chat_id,
                t(lang, "send_ss_need_photo"),
                reply_to_message_id=event.id,
            )
            raise events.StopPropagation

        state.user_prompts.pop(event.sender_id, None)
        sender = await event.get_sender()
        username = getattr(sender, "username", None)
        first_name = getattr(sender, "first_name", None)
        settings = await state.db.get_settings()

        req = await state.db.create_payment_request(
            user_id=event.sender_id,
            username=username,
            first_name=first_name,
            amount_inr=settings.premium_price_inr,
            days=settings.premium_days,
        )

        photo_bytes = await event.download_media(file=bytes)
        if isinstance(photo_bytes, (bytes, bytearray)):
            admin_caption = (
                f"🧾 <b>{small_caps('New Payment Screenshot')}</b>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                f"🆔 <b>Request ID:</b> <code>{escape(req.id)}</code>\n"
                f"👤 <b>User:</b> {escape(first_name or '-')} "
                f"(@{escape(username) if username else '-'})\n"
                f"🔢 <b>User ID:</b> <code>{event.sender_id}</code>\n"
                f"💰 <b>Plan:</b> ₹{req.amount_inr} / {req.days} Days"
            )
            admin_buttons = [
                [
                    btn_cb(
                        f"✅ Approve ({req.days}d)",
                        f"pay:approve:{req.id}",
                        style="success",
                    ),
                    btn_cb("❌ Reject", f"pay:reject:{req.id}", style="danger"),
                ]
            ]
            for admin_id in state.config.admin_ids:
                try:
                    await state.bot_api.send_photo(
                        chat_id=admin_id,
                        photo_bytes=bytes(photo_bytes),
                        filename=f"pay_{req.id}.jpg",
                        caption=admin_caption,
                        buttons=admin_buttons,
                    )
                except Exception as exc:
                    logger.warning(
                        "Failed to notify admin %s about payment %s: %s",
                        admin_id,
                        req.id,
                        exc,
                    )

        if prompt.menu_msg_id:
            await state.bot_api.delete_message(event.chat_id, prompt.menu_msg_id)

        await state.bot_api.send_message(
            event.chat_id,
            t(
                lang,
                "ss_received",
                title=small_caps("Screenshot Received!"),
                req_id=escape(req.id),
            ),
            reply_to_message_id=event.id,
        )
        raise events.StopPropagation

    @client.on(events.CallbackQuery(pattern=rb"^fj:"))
    async def handle_force_join_cb(event: Any) -> None:
        data = event.data.decode("utf-8", errors="ignore")
        if data == "fj:noop":
            await event.answer()
            return

        user = await state.db.upsert_user(event.sender_id)
        lang = user.language
        settings = await state.db.get_settings()
        missing = await get_missing_channels(
            client, event.sender_id, settings.force_join_channels
        )
        if missing:
            await event.answer(t(lang, "fj_not_joined"), alert=True)
            text, buttons = build_force_join_prompt(missing, lang=lang)
            await state.bot_api.edit_or_send(
                event.chat_id, text, message_id=event.message_id, buttons=buttons
            )
            return

        text, buttons = _build_home_view(settings, user, state.config.public_base_url)
        await state.bot_api.edit_or_send(
            event.chat_id,
            f"{t(lang, 'fj_verified')}\n\n{text}",
            message_id=event.message_id,
            buttons=buttons,
        )
        await event.answer()

    @client.on(events.CallbackQuery(pattern=rb"^dl:"))
    async def handle_download_cb(event: Any) -> None:
        parts = event.data.decode("utf-8", errors="ignore").split(":")
        if len(parts) < 3:
            await event.answer()
            return

        action, token = parts[1], parts[2]
        user = await state.db.upsert_user(event.sender_id)
        lang = user.language

        state.prune_batches()
        batch = state.pending_batches.get(token)
        if batch is None:
            await event.answer(t(lang, "link_expired"), alert=True)
            return

        if batch.user_id != event.sender_id:
            await event.answer(t(lang, "not_your_request"), alert=True)
            return

        settings = await state.db.get_settings()

        if action in ("page", "refresh") and len(parts) == 4:
            page = int(parts[3])
            text, buttons = _build_batch_view(
                settings,
                user,
                token,
                batch,
                public_base_url=state.config.public_base_url,
                page=page,
            )
            await state.bot_api.edit_or_send(
                event.chat_id, text, message_id=event.message_id, buttons=buttons
            )
            await event.answer("🔄 Credits updated!" if action == "refresh" else "")
            return

        if action == "tog" and len(parts) == 4:
            idx = int(parts[3])
            if idx < 0 or idx >= len(batch.files):
                await event.answer("Invalid file.", alert=True)
                return
            if idx in batch.selected:
                batch.selected.remove(idx)
            else:
                batch.selected.add(idx)
            page = idx // FILES_PER_PAGE
            text, buttons = _build_batch_view(
                settings,
                user,
                token,
                batch,
                public_base_url=state.config.public_base_url,
                page=page,
            )
            await state.bot_api.edit_or_send(
                event.chat_id, text, message_id=event.message_id, buttons=buttons
            )
            await event.answer()
            return

        if action in ("selall", "selnone") and len(parts) == 4:
            page = int(parts[3])
            if action == "selall":
                batch.selected = set(range(len(batch.files)))
            else:
                batch.selected.clear()
            text, buttons = _build_batch_view(
                settings,
                user,
                token,
                batch,
                public_base_url=state.config.public_base_url,
                page=page,
            )
            await state.bot_api.edit_or_send(
                event.chat_id, text, message_id=event.message_id, buttons=buttons
            )
            await event.answer()
            return

        if action == "preview" and len(parts) == 4:
            idx = int(parts[3])
            if idx < 0 or idx >= len(batch.files):
                await event.answer("Invalid file.", alert=True)
                return
            await event.answer()
            await _send_file_preview(
                state,
                event.chat_id,
                user,
                settings,
                token,
                idx,
                batch.files[idx],
                terabox_url=batch.terabox_url,
                replace_message_id=event.message_id,
                show_back_to_folder=len(batch.files) > 1,
            )
            return

        if event.sender_id in state.active_user_tasks:
            await event.answer(t(lang, "already_downloading"), alert=True)
            return

        if action in ("one", "fast") and len(parts) == 4:
            idx = int(parts[3])
            if idx < 0 or idx >= len(batch.files):
                await event.answer("Invalid file.", alert=True)
                return
            tb_file = batch.files[idx]

            daily_limit, _ = _plan_limits(settings, user)
            if daily_limit is not None and user.daily_count >= daily_limit:
                lim_text, lim_buttons = await _build_limit_reached_response(
                    state,
                    settings,
                    user,
                    tb_file,
                    refresh_cb=f"dl:preview:{token}:{idx}",
                )
                await state.bot_api.edit_or_send(
                    event.chat_id,
                    lim_text,
                    message_id=event.message_id,
                    buttons=lim_buttons,
                )
                await event.answer()
                return

            await event.answer("Starting fast download..." if action == "fast" else "Starting download...")
            status_msg_id = await state.bot_api.edit_or_send(
                event.chat_id,
                f"⏳ <b>Starting...</b>\n📄 <code>{escape(tb_file.name)}</code>",
                message_id=event.message_id,
            )
            if status_msg_id is None:
                return

            state.active_user_tasks.add(event.sender_id)
            try:
                ok = await _process_single_file(
                    client,
                    state,
                    event.chat_id,
                    None,
                    event.sender_id,
                    tb_file,
                    status_msg_id,
                    terabox_url=batch.terabox_url,
                    video_id=state.db.make_video_id(batch.terabox_url, tb_file.name)
                    if batch.terabox_url
                    else "",
                    access_code=batch.access_code or tb_file.access_code,
                    prefer_fast_stream=(action == "fast"),
                )
                if ok:
                    await state.bot_api.delete_message(event.chat_id, status_msg_id)
            finally:
                state.active_user_tasks.discard(event.sender_id)
            return

        if action in ("all", "batch"):
            if action == "all":
                batch.selected = set(range(len(batch.files)))
            selected_indices = sorted(
                i for i in batch.selected if 0 <= i < len(batch.files)
            )
            if not selected_indices:
                await event.answer(t(lang, "batch_none_selected"), alert=True)
                return

            daily_limit, _ = _plan_limits(settings, user)
            if daily_limit is not None:
                remaining = max(0, daily_limit - user.daily_count)
                if len(selected_indices) > remaining:
                    text, buttons = _build_batch_view(
                        settings,
                        user,
                        token,
                        batch,
                        public_base_url=state.config.public_base_url,
                        page=0,
                    )
                    await state.bot_api.edit_or_send(
                        event.chat_id, text, message_id=event.message_id, buttons=buttons
                    )
                    await event.answer(
                        f"Need {len(selected_indices) - remaining} more credit(s)! Watch ads or deselect files.",
                        alert=True,
                    )
                    return

            total_sel = len(selected_indices)
            await event.answer(f"Starting batch ({total_sel} files)...")
            status_msg_id = await state.bot_api.edit_or_send(
                event.chat_id,
                f"📁 <b>Batch (0/{total_sel})</b>...",
                message_id=event.message_id,
            )
            if status_msg_id is None:
                return

            state.active_user_tasks.add(event.sender_id)
            sent_count = 0
            try:
                for step_num, f_idx in enumerate(selected_indices, start=1):
                    tb_file = batch.files[f_idx]
                    latest_user = await state.db.get_user(event.sender_id)
                    assert latest_user is not None
                    latest_settings = await state.db.get_settings()
                    daily_limit, _ = _plan_limits(latest_settings, latest_user)
                    if daily_limit is not None and latest_user.daily_count >= daily_limit:
                        lim_text, lim_buttons = await _build_limit_reached_response(
                            state, latest_settings, latest_user, tb_file
                        )
                        await state.bot_api.edit_or_send(
                            event.chat_id,
                            f"<b>Stopped at {step_num}/{total_sel}</b>\n\n{lim_text}",
                            message_id=status_msg_id,
                            buttons=lim_buttons,
                        )
                        return

                    await state.bot_api.edit_or_send(
                        event.chat_id,
                        f"📁 <b>Batch [{step_num}/{total_sel}]</b>\n"
                        f"📄 <code>{escape(tb_file.name)}</code>",
                        message_id=status_msg_id,
                    )
                    ok = await _process_single_file(
                        client,
                        state,
                        event.chat_id,
                        None,
                        event.sender_id,
                        tb_file,
                        status_msg_id,
                        terabox_url=batch.terabox_url,
                        video_id=state.db.make_video_id(batch.terabox_url, tb_file.name)
                        if batch.terabox_url
                        else "",
                    )
                    if ok:
                        sent_count += 1

                await state.bot_api.edit_or_send(
                    event.chat_id,
                    f"✅ <b>Batch Complete:</b> {sent_count}/{total_sel} file(s) sent.",
                    message_id=status_msg_id,
                )
            finally:
                state.active_user_tasks.discard(event.sender_id)

    @client.on(events.NewMessage(incoming=True))
    async def handle_nightheast_message(event: Any) -> None:
        if not event.is_private:
            return
        if event.sender_id in state.admin_prompts or event.sender_id in state.user_prompts:
            return
        text = (event.raw_text or "").strip()
        if not text or text.startswith("/"):
            return

        settings = await state.db.get_settings()
        nh_url, access_code = extract_nightheast_input(
            text, default_code=settings.nightheast_access_code
        )
        if not nh_url:
            return

        sender = await event.get_sender()
        user = await state.db.upsert_user(
            event.sender_id,
            username=getattr(sender, "username", None),
            first_name=getattr(sender, "first_name", None),
        )
        lang = user.language
        if user.is_banned:
            await state.bot_api.send_message(
                event.chat_id, t(lang, "banned"), reply_to_message_id=event.id
            )
            return

        if settings.maintenance_mode and event.sender_id not in state.config.admin_ids:
            await state.bot_api.send_message(
                event.chat_id, t(lang, "maintenance"), reply_to_message_id=event.id
            )
            return

        missing = await get_missing_channels(
            client, event.sender_id, settings.force_join_channels
        )
        if missing:
            fj_text, fj_buttons = build_force_join_prompt(missing, lang=lang)
            await state.bot_api.send_message(
                event.chat_id, fj_text, buttons=fj_buttons, reply_to_message_id=event.id
            )
            return

        if event.sender_id in state.active_user_tasks:
            await state.bot_api.send_message(
                event.chat_id,
                t(lang, "already_downloading"),
                reply_to_message_id=event.id,
            )
            return

        if not access_code:
            await state.bot_api.send_message(
                event.chat_id,
                t(lang, "access_code_missing"),
                reply_to_message_id=event.id,
            )
            return

        active_key = await state.db.get_active_api_key()
        if active_key is None:
            await state.bot_api.send_message(
                event.chat_id, t(lang, "no_active_key"), reply_to_message_id=event.id
            )
            return

        status_msg_id = await state.bot_api.send_message(
            event.chat_id,
            t(lang, "fetching_link", title=small_caps(t(lang, "fetching_title"))),
            reply_to_message_id=event.id,
        )
        if status_msg_id is None:
            return

        try:
            tb_resp = await fetch_nightheast_with_rotation(
                state.db,
                state.config.nightheast_api_url,
                nh_url,
                access_code,
                auto_rotate=settings.auto_rotate_keys,
            )
        except NightheastApiError as exc:
            await state.bot_api.edit_or_send(
                event.chat_id,
                f"❌ <b>API Error</b>\n<code>{escape(str(exc))}</code>",
                message_id=status_msg_id,
            )
            return
        except Exception as exc:
            logger.exception("Unexpected API call failure")
            await state.bot_api.edit_or_send(
                event.chat_id,
                f"❌ <b>Request Failed</b>\n<code>{escape(str(exc))}</code>",
                message_id=status_msg_id,
            )
            return

        if not tb_resp.files:
            await state.bot_api.edit_or_send(
                event.chat_id, t(lang, "no_files_found"), message_id=status_msg_id
            )
            return

        state.prune_batches()
        token = uuid4().hex[:10]
        batch = PendingBatch(
            user_id=event.sender_id,
            files=tb_resp.files,
            terabox_url=nh_url,
            access_code=access_code,
        )
        state.pending_batches[token] = batch

        # Save all video items with permanent JPEG thumbnail + optional archive channel backup
        first_thumb_jpg: bytes | None = None
        for f_idx, f_item in enumerate(tb_resp.files):
            if f_item.file_type == "video" or is_video_file(Path(f_item.name), f_item.file_type):
                thumb_jpg = await _fetch_thumb_jpeg(f_item.thumbnail)
                if f_idx == 0:
                    first_thumb_jpg = thumb_jpg
                saved_rec = await state.db.save_video_entry(
                    terabox_url=nh_url,
                    file_index=f_idx,
                    name=f_item.name,
                    size=f_item.size,
                    size_formatted=f_item.size_formatted,
                    quality=f_item.quality or "HD",
                    duration=f_item.duration,
                    thumbnail=f_item.thumbnail,
                    streams=f_item.fast_stream_url,
                    subtitle_url=f_item.subtitle_url,
                    submitted_by=event.sender_id,
                    thumb_bytes=thumb_jpg,
                    access_code=access_code,
                )
                if settings.log_channel_id:
                    asyncio.create_task(
                        _archive_video_to_channel(
                            state,
                            settings.log_channel_id,
                            saved_rec.id,
                            nh_url,
                            f_item,
                            event.sender_id,
                            thumb_jpg=thumb_jpg,
                        )
                    )

        # Show rich file preview first (never auto-download immediately)
        if len(tb_resp.files) == 1:
            await _send_file_preview(
                state,
                event.chat_id,
                user,
                settings,
                token,
                0,
                tb_resp.files[0],
                terabox_url=nh_url,
                replace_message_id=status_msg_id,
                show_back_to_folder=False,
                pre_fetched_thumb=first_thumb_jpg,
            )
            return

        batch_text, batch_buttons = _build_batch_view(
            settings,
            user,
            token,
            batch,
            public_base_url=state.config.public_base_url,
            page=0,
        )
        await state.bot_api.edit_or_send(
            event.chat_id, batch_text, message_id=status_msg_id, buttons=batch_buttons
        )
