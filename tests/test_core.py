"""Unit tests for Nightheast bot core modules."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import sys
import tempfile
import types
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import urlencode

from bot.bot_api import btn_cb, btn_webapp, strip_button_styles
from bot.config import load_config
from bot.downloader import (
    SlowDownloadError,
    download_file,
    parse_aria2_progress,
    sanitize_filename,
)
from bot.fonts import render_file_caption, small_caps
from bot.i18n import normalize_lang, t
from bot.media import is_mp4_faststart
from bot.nightheast_api import (
    NightheastApiError,
    _looks_like_quota_exhausted,
    extract_nightheast_input,
    extract_nightheast_url,
    normalize_extract_url,
    parse_nightheast_response,
    pick_lowest_quality_stream,
    sort_stream_qualities,
)
from bot.progress import format_bytes, format_duration, render_progress_bar
from bot.qr_payment import build_upi_uri
from bot.webapp import (
    _render_browse_html,
    _render_miniapp_home_html,
    _render_player_html,
    verify_telegram_init_data,
)

SAMPLE_UUID = "00000000-0000-0000-0000-000000000000"
SAMPLE_VIDEO_URL = f"https://nightheast.com/video/{SAMPLE_UUID}"

SAMPLE_NIGHTHEAST_RESPONSE = {
    "ok": True,
    "title": "sample clip",
    "duration": 17,
    "size": 1631265,
    "thumbnail": "https://nightheast-api.dxsdl.workers.dev/thumb?token=abc",
    "m3u8_url": "https://nightheast-api.dxsdl.workers.dev/m?token=abc",
    "download_url": "https://nightheast-api.dxsdl.workers.dev/dl?token=abc",
    "expires_at": 1796000000,
    "expires_in": 21600,
}


class TestCoreLogic(unittest.TestCase):
    def _mocked_bot_modules(self):
        fake_pymongo = types.ModuleType("pymongo")
        fake_pymongo.AsyncMongoClient = MagicMock()
        fake_pymongo.ReturnDocument = SimpleNamespace(BEFORE="before", AFTER="after")

        fake_telethon = types.ModuleType("telethon")
        fake_telethon.__path__ = []
        fake_telethon.events = MagicMock()
        fake_errors = types.ModuleType("telethon.errors")
        fake_errors.ChatAdminRequiredError = Exception
        fake_errors.UserNotParticipantError = Exception
        fake_tl = types.ModuleType("telethon.tl")
        fake_tl.__path__ = []
        fake_tl_types = types.ModuleType("telethon.tl.types")
        fake_tl_types.DocumentAttributeVideo = MagicMock()
        fake_tl_funcs = types.ModuleType("telethon.tl.functions")
        fake_tl_funcs.__path__ = []
        fake_tl_channels = types.ModuleType("telethon.tl.functions.channels")
        fake_tl_channels.GetParticipantRequest = MagicMock()
        fake_tl_messages = types.ModuleType("telethon.tl.functions.messages")
        fake_tl_messages.ExportChatInviteRequest = MagicMock()
        fake_utils = types.ModuleType("telethon.utils")
        fake_utils.pack_bot_file_id = MagicMock(return_value="BAAC_TEST")

        return patch.dict(
            sys.modules,
            {
                "pymongo": fake_pymongo,
                "telethon": fake_telethon,
                "telethon.errors": fake_errors,
                "telethon.tl": fake_tl,
                "telethon.tl.types": fake_tl_types,
                "telethon.tl.functions": fake_tl_funcs,
                "telethon.tl.functions.channels": fake_tl_channels,
                "telethon.tl.functions.messages": fake_tl_messages,
                "telethon.utils": fake_utils,
            },
        )

    def test_extract_nightheast_input(self) -> None:
        self.assertEqual(
            normalize_extract_url("https://api.apipanel.in/nightheast"),
            "https://api.apipanel.in/nightheast/extract",
        )
        self.assertEqual(
            normalize_extract_url("https://api.apipanel.in/nightheast/extract/"),
            "https://api.apipanel.in/nightheast/extract",
        )

        # Full /video/ URL with inline code
        self.assertEqual(
            extract_nightheast_input(f"{SAMPLE_VIDEO_URL} ABC123"),
            (SAMPLE_VIDEO_URL, "ABC123"),
        )
        # /v/ short URL with pipe code
        self.assertEqual(
            extract_nightheast_input(f"https://nightheast.com/v/{SAMPLE_UUID} | XYZ789"),
            (SAMPLE_VIDEO_URL, "XYZ789"),
        )
        # Bare UUID with code: KV
        self.assertEqual(
            extract_nightheast_input(f"{SAMPLE_UUID} code: CODE42"),
            (SAMPLE_VIDEO_URL, "CODE42"),
        )
        # Query param code
        self.assertEqual(
            extract_nightheast_input(f"{SAMPLE_VIDEO_URL}?code=QPARAM1"),
            (SAMPLE_VIDEO_URL, "QPARAM1"),
        )
        # Fallback to default code
        self.assertEqual(
            extract_nightheast_input(SAMPLE_VIDEO_URL, default_code="DEF999"),
            (SAMPLE_VIDEO_URL, "DEF999"),
        )
        # No code anywhere
        self.assertEqual(
            extract_nightheast_input(SAMPLE_VIDEO_URL),
            (SAMPLE_VIDEO_URL, ""),
        )
        # Unrelated URL
        self.assertIsNone(extract_nightheast_url("https://example.com/file.mp4"))

    def test_parse_nightheast_response(self) -> None:
        parsed = parse_nightheast_response(
            SAMPLE_NIGHTHEAST_RESPONSE, access_code="ACCESS123"
        )
        self.assertEqual(parsed.total_files, 1)
        self.assertEqual(len(parsed.files), 1)
        item = parsed.files[0]
        self.assertEqual(item.name, "sample clip")
        self.assertEqual(item.duration, "00:17")
        self.assertEqual(item.size, 1631265)
        self.assertEqual(item.download_filename, "sample clip.ts")
        self.assertEqual(item.access_code, "ACCESS123")
        self.assertEqual(
            item.normal_dlink,
            "https://nightheast-api.dxsdl.workers.dev/dl?token=abc",
        )
        self.assertEqual(
            item.fast_stream_url,
            {"HLS": "https://nightheast-api.dxsdl.workers.dev/m?token=abc"},
        )
        self.assertEqual(
            pick_lowest_quality_stream(item.fast_stream_url),
            ("HLS", "https://nightheast-api.dxsdl.workers.dev/m?token=abc"),
        )
        self.assertEqual(item.expires_in, 21600)

    def test_parse_nightheast_error_and_quota_detection(self) -> None:
        with self.assertRaises(NightheastApiError):
            parse_nightheast_response(
                {"ok": False, "error": "Invalid or inactive access code"}
            )

        self.assertTrue(_looks_like_quota_exhausted("HTTP 429: Rate limit reached", 429))
        self.assertTrue(_looks_like_quota_exhausted("HTTP 401: Invalid token", 401))
        self.assertFalse(
            _looks_like_quota_exhausted("HTTP 403: Invalid or inactive access code", 403)
        )
        self.assertFalse(_looks_like_quota_exhausted("HTTP 404: Video not found", 404))
        self.assertFalse(_looks_like_quota_exhausted("HTTP 400: Missing url", 400))

    def test_coloured_buttons_and_strip(self) -> None:
        rows = [
            [
                btn_cb("Buy", "prem:buy", style="success"),
                btn_webapp("Play", "https://app.example.com/player", style="primary"),
            ]
        ]
        self.assertEqual(rows[0][0]["style"], "success")
        self.assertEqual(rows[0][1]["style"], "primary")
        stripped = strip_button_styles(rows)
        assert stripped is not None
        self.assertNotIn("style", stripped[0][0])
        self.assertNotIn("style", stripped[0][1])

    def test_upi_uri_builder(self) -> None:
        uri = build_upi_uri(
            upi_id="merchant@okicici",
            payee_name="Nightheast Bot",
            amount_inr=50,
            user_id=987654321,
        )
        self.assertIn("pa=merchant@okicici", uri)
        self.assertIn("am=50", uri)
        self.assertIn("cu=INR", uri)
        self.assertIn("tn=987654321", uri)

    def test_caption_and_fonts(self) -> None:
        self.assertEqual(small_caps("Admin"), "ᴀᴅᴍɪɴ")
        cap = render_file_caption(
            "<b>{file_name}</b> | {size} | {unknown}",
            file_name="<test>.mp4",
            size="25.04 MB",
        )
        self.assertEqual(cap, "<b>&lt;test&gt;.mp4</b> | 25.04 MB | {unknown}")

    def test_progress_and_sanitize(self) -> None:
        self.assertEqual(format_bytes(0), "0 B")
        self.assertEqual(format_bytes(1024 * 1024), "1.00 MB")
        self.assertEqual(format_duration(71), "01:11")
        self.assertEqual(render_progress_bar(50, 100, width=10), "[█████░░░░░]")
        self.assertEqual(
            sanitize_filename("../../evil<file>:name?.mp4"),
            "evil_file_name_.mp4",
        )

    def test_load_config_allows_zero_daily_limit(self) -> None:
        env = {
            "BOT_TOKEN": "123456:ABCDEF",
            "API_ID": "998877",
            "API_HASH": "abcdef123456",
            "MONGODB_URI": "mongodb+srv://u:p@cluster.mongodb.net/",
            "ADMIN_IDS": "111, 222",
            "PUBLIC_BASE_URL": "https://mybot.onrender.com/",
            "PORT": "8080",
            "FREE_DAILY_LIMIT": "0",
            "NIGHTHEAST_API_URL": "https://api.apipanel.in/nightheast",
            "DEFAULT_NIGHTHEAST_API_TOKEN": "nh_tok_123",
            "NIGHTHEAST_ACCESS_CODE": "CODE99",
            "LOG_CHANNEL_ID": "-1001234567890",
        }
        with patch.dict(os.environ, env, clear=True):
            cfg = load_config()
        self.assertEqual(cfg.api_id, 998877)
        self.assertEqual(cfg.admin_ids, frozenset({111, 222}))
        self.assertEqual(cfg.public_base_url, "https://mybot.onrender.com")
        self.assertEqual(cfg.port, 8080)
        self.assertEqual(cfg.free_daily_limit, 0)
        self.assertEqual(cfg.nightheast_api_url, "https://api.apipanel.in/nightheast")
        self.assertEqual(cfg.default_nightheast_token, "nh_tok_123")
        self.assertEqual(cfg.nightheast_access_code, "CODE99")
        self.assertEqual(cfg.mongodb_db_name, "nightheast_bot")

    def test_database_get_settings_preserves_zero_daily_limit(self) -> None:
        with self._mocked_bot_modules():
            from bot.database import Database

            db = Database("mongodb://unused", "nightheast_bot")
            fake_settings_col = SimpleNamespace(
                find_one=AsyncMock(
                    return_value={
                        "_id": "bot_config",
                        "free_daily_limit": 0,
                        "nightheast_access_code": "MYCODE",
                    }
                )
            )
            db._db = SimpleNamespace(settings=fake_settings_col)
            settings = asyncio.run(db.get_settings())
            self.assertEqual(settings.free_daily_limit, 0)
            self.assertEqual(settings.nightheast_access_code, "MYCODE")

    def test_i18n_and_quality_sorting(self) -> None:
        self.assertEqual(normalize_lang("en"), "en")
        self.assertEqual(normalize_lang("unknown"), "hinglish")
        self.assertIn("Profile", t("en", "btn_profile"))
        self.assertIn("Nightheast", t("en", "welcome_default"))
        self.assertIn("Nightheast", t("hinglish", "welcome_default"))
        self.assertIn("Watch Ad", t("en", "btn_watch_ad_play"))
        self.assertIn("Watch Ad", t("hinglish", "btn_watch_ad_download", bonus=1))

        sorted_qs = sort_stream_qualities(
            {"1080p": "u3", "360p": "u1", "720p": "u2"}
        )
        self.assertEqual([q for q, _ in sorted_qs], ["360p", "720p", "1080p"])

    def test_verify_telegram_init_data(self) -> None:
        bot_token = "123456:TEST_TOKEN"
        user_json = json.dumps({"id": 999111, "first_name": "Amit"})
        fields = {"auth_date": "1700000000", "query_id": "AAE", "user": user_json}
        data_check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
        secret = hmac.new(
            b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256
        ).digest()
        sig = hmac.new(secret, data_check.encode("utf-8"), hashlib.sha256).hexdigest()
        init_data = urlencode({**fields, "hash": sig})

        verified = verify_telegram_init_data(init_data, bot_token)
        self.assertIsNotNone(verified)
        assert verified is not None
        self.assertEqual(verified["id"], 999111)

        self.assertIsNone(verify_telegram_init_data(init_data + "tamper", bot_token))
        self.assertIsNone(verify_telegram_init_data(init_data, "wrong:token"))

    def test_miniapp_html_and_strict_ad_gate_player(self) -> None:
        html = _render_browse_html()
        self.assertIn("/miniapp/api/videos", html)
        self.assertIn("/miniapp/api/play-saved", html)

        hub = _render_miniapp_home_html("NightheastTestBot")
        self.assertIn("Nightheast Video Hub", hub)
        self.assertIn("codeInput", hub)
        self.assertIn("/miniapp/api/resolve-link", hub)
        self.assertIn("https://libtl.com/sdk.js", hub)

        with self._mocked_bot_modules():
            from bot.database import BotSettings, StreamTokenRecord

            settings_zero = BotSettings(
                upi_id="",
                upi_name="Nightheast Premium",
                premium_price_inr=50,
                premium_days=30,
                free_daily_limit=0,
                free_max_file_size_mb=500,
                premium_max_file_size_mb=2000,
                force_join_channels=[],
                file_caption="{file_name}",
                auto_delete_seconds=0,
                welcome_text="",
                support_url="",
                maintenance_mode=False,
                ads_enabled=True,
                monetag_zone_id="12472272",
            )
            record = StreamTokenRecord(
                token="tok123",
                user_id=42,
                title="sample clip",
                quality="HLS",
                stream_url="https://nightheast-api.dxsdl.workers.dev/m?token=abc",
                streams={"HLS": "https://nightheast-api.dxsdl.workers.dev/m?token=abc"},
                subtitle_url=None,
                size_label="1.56 MB",
                duration="00:17",
                is_limit_stream=False,
                thumbnail=None,
                expires_at=datetime.now(timezone.utc) + timedelta(hours=6),
                ad_unlocked=False,
                video_id="vid1",
                require_ad=True,
            )
            player_html = _render_player_html(record, settings_zero, "NightheastTestBot")
            self.assertIn("Nightheast Player", player_html)
            self.assertIn("let lockedByAd = true;", player_html)
            self.assertIn("const strictAdGate = true;", player_html)
            self.assertIn("Watch Ad to Play Video", player_html)

    def test_zero_daily_limit_forces_ads_for_watch_and_download(self) -> None:
        with self._mocked_bot_modules():
            from bot.database import BotSettings, UserRecord
            from bot.handlers_user import (
                _build_home_view,
                _build_limit_reached_response,
                _send_file_preview,
            )

            settings_zero = BotSettings(
                upi_id="ok@upi",
                upi_name="Nightheast",
                premium_price_inr=50,
                premium_days=30,
                free_daily_limit=0,
                free_max_file_size_mb=500,
                premium_max_file_size_mb=2000,
                force_join_channels=[],
                file_caption="{file_name}",
                auto_delete_seconds=0,
                welcome_text="",
                support_url="",
                maintenance_mode=False,
                ads_enabled=True,
                monetag_zone_id="12472272",
                bonus_per_ad=1,
            )
            user_no_credits = UserRecord(
                user_id=10,
                username="u10",
                first_name="U",
                is_banned=False,
                is_premium=False,
                premium_until=None,
                daily_count=0,
                last_reset_date="2026-12-25",
                total_downloads=0,
                total_bytes=0,
                bonus_downloads=0,
            )
            tb_file = parse_nightheast_response(SAMPLE_NIGHTHEAST_RESPONSE).files[0]

            home_text, _ = _build_home_view(
                settings_zero, user_no_credits, "https://app.example.com"
            )
            self.assertIn("Ad-Supported", home_text)

            created_tokens: list[dict] = []

            async def fake_create_token(**kwargs):
                created_tokens.append(kwargs)
                return f"tok_{len(created_tokens)}"

            sent_buttons: list[list[dict]] = []

            async def fake_edit_or_send(chat_id, text, message_id=None, buttons=None):
                if buttons:
                    sent_buttons.clear()
                    sent_buttons.extend(buttons)
                return 101

            fake_state = SimpleNamespace(
                bot_username="NightheastTestBot",
                config=SimpleNamespace(public_base_url="https://app.example.com"),
                bot_api=SimpleNamespace(
                    send_photo=AsyncMock(return_value=None),
                    edit_or_send=AsyncMock(side_effect=fake_edit_or_send),
                ),
                db=SimpleNamespace(
                    create_stream_token=AsyncMock(side_effect=fake_create_token),
                    make_video_id=MagicMock(return_value="vid_nh"),
                ),
            )

            # Case 1: 0 bonus credits -> both download & watch require ads
            asyncio.run(
                _send_file_preview(
                    fake_state,
                    10,
                    user_no_credits,
                    settings_zero,
                    "btok",
                    0,
                    tb_file,
                    terabox_url=SAMPLE_VIDEO_URL,
                )
            )
            flat_btns = [b for row in sent_buttons for b in row]
            self.assertFalse(any(b.get("callback_data") == "dl:one:btok:0" for b in flat_btns))
            self.assertTrue(
                any(
                    b.get("web_app", {}).get("url")
                    == "https://app.example.com/miniapp?tab=account&need=1"
                    for b in flat_btns
                )
            )
            self.assertTrue(any(b.get("callback_data") == "dl:preview:btok:0" for b in flat_btns))
            self.assertTrue(created_tokens[-1]["require_ad"])

            # Case 2: User earned 1 ad credit for download -> download allowed, watch STILL requires ad!
            user_with_credit = UserRecord(
                **{**user_no_credits.__dict__, "bonus_downloads": 1}
            )
            asyncio.run(
                _send_file_preview(
                    fake_state,
                    10,
                    user_with_credit,
                    settings_zero,
                    "btok2",
                    0,
                    tb_file,
                    terabox_url=SAMPLE_VIDEO_URL,
                )
            )
            flat_btns2 = [b for row in sent_buttons for b in row]
            self.assertTrue(any(b.get("callback_data") == "dl:one:btok2:0" for b in flat_btns2))
            self.assertTrue(created_tokens[-1]["require_ad"])

            # Case 3: Limit-reached fallback card also requires ad & links to account reward tab
            lim_text, lim_btns = asyncio.run(
                _build_limit_reached_response(
                    fake_state,
                    settings_zero,
                    user_no_credits,
                    tb_file,
                    refresh_cb="dl:preview:btok:0",
                )
            )
            self.assertIn("0", lim_text)
            self.assertTrue(created_tokens[-1]["require_ad"])
            flat_lim = [b for row in lim_btns for b in row]
            self.assertTrue(any(b.get("callback_data") == "dl:preview:btok:0" for b in flat_lim))

    def test_new_user_admin_notification_and_settings_toggle(self) -> None:
        with self._mocked_bot_modules():
            from bot.database import BotSettings, UserRecord
            from bot.handlers_admin import _format_user_info_text, _render_settings_view
            from bot.handlers_user import _notify_admins_new_user

            settings_zero = BotSettings(
                upi_id="",
                upi_name="Nightheast Premium",
                premium_price_inr=50,
                premium_days=30,
                free_daily_limit=0,
                free_max_file_size_mb=500,
                premium_max_file_size_mb=2000,
                force_join_channels=[],
                file_caption="{file_name}",
                auto_delete_seconds=0,
                welcome_text="",
                support_url="",
                maintenance_mode=False,
                notify_new_users=True,
            )
            s_text, s_buttons = _render_settings_view(settings_zero)
            self.assertIn("0/day (Ads Required)", s_text)
            self.assertIn("New User Alert", s_text)
            cb_ids = [b.get("callback_data") for row in s_buttons for b in row]
            self.assertIn("adm:toggle_new_user", cb_ids)
            self.assertIn("adm:set_access_code", cb_ids)

            user = UserRecord(
                user_id=987654,
                username="rahul_dev",
                first_name="Rahul",
                is_banned=False,
                is_premium=False,
                premium_until=None,
                daily_count=0,
                last_reset_date="2026-12-25",
                total_downloads=0,
                total_bytes=0,
            )
            info_text = _format_user_info_text(user)
            self.assertIn("987654", info_text)
            self.assertIn("@rahul_dev", info_text)

            sent_calls: list[tuple[int, str]] = []

            async def fake_send(chat_id: int, text: str, buttons=None) -> None:
                sent_calls.append((chat_id, text))

            fake_state = SimpleNamespace(
                config=SimpleNamespace(admin_ids=frozenset({111, 222})),
                db=SimpleNamespace(count_users=AsyncMock(return_value=42)),
                bot_api=SimpleNamespace(send_message=AsyncMock(side_effect=fake_send)),
            )

            asyncio.run(
                _notify_admins_new_user(
                    fake_state,
                    user,
                    settings_zero,
                    full_name="Rahul Sharma",
                    start_arg="vid_abc123",
                )
            )
            self.assertEqual({cid for cid, _ in sent_calls}, {111, 222})

    def test_aria2_progress_parser_and_mp4_faststart(self) -> None:
        self.assertEqual(
            parse_aria2_progress("[#abc123 12.5MiB/100MiB(12%) CN:16 DL:6.2MiB ETA:14s]"),
            (int(12.5 * 1024 * 1024), 100 * 1024 * 1024),
        )
        self.assertIsNone(parse_aria2_progress("Download complete"))

        with tempfile.TemporaryDirectory() as tmp:
            fast_mp4 = Path(tmp) / "fast.mp4"
            fast_mp4.write_bytes(
                b"\x00\x00\x00\x10ftypisom\x00\x00\x00\x00"
                b"\x00\x00\x00\x0cmoovabcd"
                b"\x00\x00\x00\x0cmdat1234"
            )
            self.assertTrue(is_mp4_faststart(fast_mp4))

            slow_mp4 = Path(tmp) / "slow.mp4"
            slow_mp4.write_bytes(
                b"\x00\x00\x00\x10ftypisom\x00\x00\x00\x00"
                b"\x00\x00\x00\x0cmdat1234"
                b"\x00\x00\x00\x0cmoovabcd"
            )
            self.assertFalse(is_mp4_faststart(slow_mp4))

    def test_non_resumable_single_stream_and_parallel_range(self) -> None:
        import bot.downloader as dl_mod

        payload = os.urandom(6 * 1024 * 1024 + 12345)
        range_requests = 0
        head_calls = 0

        class _FakeContent:
            def __init__(self, data: bytes) -> None:
                self._data = data

            async def iter_chunked(self, size: int):
                for i in range(0, len(self._data), size):
                    yield self._data[i : i + size]

        class _FakeResp:
            def __init__(
                self, status: int, url: str, headers: dict[str, str], body: bytes = b""
            ) -> None:
                self.status = status
                self.url = url
                self.headers = headers
                self.content_length = (
                    int(headers.get("Content-Length", len(body)))
                    if (headers.get("Content-Length") or body)
                    else None
                )
                self.content = _FakeContent(body)

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        class _FakeSession:
            def __init__(self, *args, **kwargs) -> None:
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            def head(self, url: str, **kwargs):
                nonlocal head_calls
                head_calls += 1
                if url.endswith("/range.bin"):
                    return _FakeResp(
                        200,
                        url,
                        {"Content-Length": str(len(payload)), "Accept-Ranges": "bytes"},
                    )
                return _FakeResp(405, url, {})

            def get(self, url: str, headers: dict[str, str] | None = None, **kwargs):
                nonlocal range_requests
                hdrs = headers or {}
                if url.endswith("/range.bin"):
                    range_hdr = hdrs.get("Range", "")
                    if range_hdr.startswith("bytes="):
                        range_requests += 1
                        start_s, end_s = range_hdr[6:].split("-", maxsplit=1)
                        start = int(start_s)
                        end = min(
                            int(end_s) if end_s else len(payload) - 1, len(payload) - 1
                        )
                        chunk = payload[start : end + 1]
                        return _FakeResp(
                            206,
                            url,
                            {
                                "Content-Length": str(len(chunk)),
                                "Content-Range": f"bytes {start}-{end}/{len(payload)}",
                                "Accept-Ranges": "bytes",
                            },
                            chunk,
                        )
                return _FakeResp(
                    200,
                    url,
                    {"Content-Length": "102400"},
                    payload[:102400],
                )

        fake_aiohttp = SimpleNamespace(
            ClientSession=_FakeSession,
            ClientTimeout=lambda **kw: kw,
            TCPConnector=lambda **kw: kw,
        )

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_dir = Path(tmp)
                with (
                    patch.object(dl_mod, "aiohttp", fake_aiohttp),
                    patch("bot.downloader.shutil.which", return_value="/usr/bin/aria2c"),
                    patch.object(
                        dl_mod,
                        "_download_with_aria2",
                        side_effect=AssertionError("aria2c must be skipped when allow_aria2=False"),
                    ),
                ):
                    out_ts = await download_file(
                        "https://nightheast-api.dxsdl.workers.dev/dl?token=abc",
                        tmp_dir,
                        "sample clip.ts",
                        connections=1,
                        allow_aria2=False,
                    )
                    self.assertEqual(out_ts.read_bytes(), payload[:102400])
                    self.assertEqual(head_calls, 0)

                with (
                    patch.object(dl_mod, "aiohttp", fake_aiohttp),
                    patch("bot.downloader.shutil.which", return_value=None),
                ):
                    out1 = await download_file(
                        "https://cdn.example/range.bin",
                        tmp_dir,
                        "range.bin",
                        connections=4,
                    )
                    self.assertEqual(out1.read_bytes(), payload)
                    self.assertGreaterEqual(range_requests, 2)

                    with self.assertRaises(SlowDownloadError):
                        await download_file(
                            "https://cdn.example/range.bin",
                            tmp_dir,
                            "slow_check.bin",
                            connections=2,
                            min_speed_bps=10**12,
                            speed_grace_seconds=0.0,
                        )

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
