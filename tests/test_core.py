"""Unit tests for TeraBox bot core modules."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import sys
import types
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import urlencode

from pathlib import Path
import tempfile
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
from bot.progress import format_bytes, format_duration, render_progress_bar
from bot.qr_payment import build_upi_uri
from bot.terabox_api import (
    TeraBoxApiError,
    _looks_like_quota_exhausted,
    extract_terabox_url,
    parse_terabox_response,
    pick_lowest_quality_stream,
    sort_stream_qualities,
)
from bot.webapp import (
    _render_browse_html,
    _render_miniapp_home_html,
    verify_telegram_init_data,
)

SAMPLE_RESPONSE = {
    "status": "success",
    "total_files": 2,
    "total_folders": 0,
    "list": [
        {
            "name": "sample_1080p.mp4",
            "file_path": "/sample_1080p.mp4",
            "size": 26258507,
            "size_formatted": "25.04 MB",
            "type": "video",
            "is_dir": "0",
            "duration": "01:11",
            "quality": "1080p",
            "normal_dlink": "https://example.workers.dev/dlink-fetch?token=abc",
            "fast_stream_url": {
                "480p": "https://example.workers.dev/480.m3u8",
                "360p": "https://example.workers.dev/360.m3u8",
                "720p": "https://example.workers.dev/720.m3u8",
            },
            "subtitle_url": "https://example.workers.dev/sub.srt",
            "thumbnail": "https://example.workers.dev/thumb.webp",
            "folder": "root",
        },
        {
            "name": "folder_item",
            "is_dir": "1",
            "normal_dlink": "",
        },
        {
            "name": "sample_720p.mp4",
            "file_path": "/sample_720p.mp4",
            "size": 9038037,
            "size_formatted": "8.62 MB",
            "type": "video",
            "is_dir": "0",
            "duration": "00:39",
            "quality": "720p",
            "normal_dlink": "https://example.workers.dev/dlink-fetch?token=def",
            "fast_stream_url": {},
            "thumbnail": "https://example.workers.dev/thumb2.webp",
            "folder": "root",
        },
    ],
    "free_credits_remaining": "99/100",
    "used_free_credit": True,
    "charged": "0.000000",
}


class TestCoreLogic(unittest.TestCase):
    def test_extract_terabox_url(self) -> None:
        msg = "Ye link download karo: https://1024terabox.com/s/1jV4tzRwAj_9sTwW7b30sXQ."
        self.assertEqual(
            extract_terabox_url(msg),
            "https://1024terabox.com/s/1jV4tzRwAj_9sTwW7b30sXQ",
        )
        self.assertIsNone(extract_terabox_url("https://example.com/file.mp4"))

    def test_parse_terabox_response_and_lowest_stream(self) -> None:
        parsed = parse_terabox_response(SAMPLE_RESPONSE)
        self.assertEqual(parsed.total_files, 2)
        self.assertEqual(parsed.free_credits_remaining, "99/100")
        self.assertEqual(len(parsed.files), 2)

        lowest = pick_lowest_quality_stream(parsed.files[0].fast_stream_url)
        self.assertEqual(lowest, ("360p", "https://example.workers.dev/360.m3u8"))
        self.assertIsNone(pick_lowest_quality_stream(parsed.files[1].fast_stream_url))

    def test_parse_terabox_error(self) -> None:
        with self.assertRaises(TeraBoxApiError):
            parse_terabox_response({"status": "error", "message": "Invalid link"})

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
            payee_name="TeraBox Bot",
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

    def test_load_config(self) -> None:
        env = {
            "BOT_TOKEN": "123456:ABCDEF",
            "API_ID": "998877",
            "API_HASH": "abcdef123456",
            "MONGODB_URI": "mongodb+srv://u:p@cluster.mongodb.net/",
            "ADMIN_IDS": "111, 222",
            "PUBLIC_BASE_URL": "https://mybot.onrender.com/",
            "PORT": "8080",
            "LOG_CHANNEL_ID": "-1001234567890",
        }
        with patch.dict(os.environ, env, clear=True):
            cfg = load_config()
        self.assertEqual(cfg.api_id, 998877)
        self.assertEqual(cfg.admin_ids, frozenset({111, 222}))
        self.assertEqual(cfg.public_base_url, "https://mybot.onrender.com")
        self.assertEqual(cfg.port, 8080)
        self.assertEqual(cfg.log_channel_id, "-1001234567890")

    def test_i18n_and_quality_sorting(self) -> None:
        self.assertEqual(normalize_lang("en"), "en")
        self.assertEqual(normalize_lang("unknown"), "hinglish")
        self.assertIn("Profile", t("en", "btn_profile"))
        self.assertIn("Profile", t("hinglish", "btn_profile"))
        self.assertIn("English", t("hinglish", "btn_switch_lang"))
        self.assertIn("Hinglish", t("en", "btn_switch_lang"))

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

    def test_browse_html_renders(self) -> None:
        html = _render_browse_html()
        self.assertIn("/miniapp/api/videos", html)
        self.assertIn("/miniapp/api/play-saved", html)
        self.assertIn("Watch More Videos", html)

        hub = _render_miniapp_home_html("TeraboxDownloaderZRBot")
        self.assertIn("TeraBox Video Hub", hub)
        self.assertIn("/miniapp/api/resolve-link", hub)
        self.assertIn("/miniapp/api/history", hub)
        self.assertIn("tabHistory", hub)
        self.assertIn("shareVideoLink", hub)
        self.assertIn("Search saved videos", hub)
        self.assertIn("TeraboxDownloaderZRBot", hub)
        self.assertIn("https://libtl.com/sdk.js", hub)
        self.assertIn('data-zone="12472272"', hub)
        self.assertIn('data-sdk="show_12472272"', hub)
        self.assertNotIn("adsgram", hub.lower())
        self.assertNotIn("sad.min.js", hub)

    def test_quota_exhausted_detection(self) -> None:
        self.assertTrue(_looks_like_quota_exhausted("HTTP 402: Credits exhausted"))
        self.assertTrue(_looks_like_quota_exhausted("HTTP 429: Monthly limit reached"))
        self.assertFalse(_looks_like_quota_exhausted("Invalid TeraBox URL"))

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

    def test_new_user_admin_notification_and_settings_toggle(self) -> None:
        with self._mocked_bot_modules():
            from bot.database import BotSettings, UserRecord
            from bot.handlers_admin import _format_user_info_text, _render_settings_view
            from bot.handlers_user import _notify_admins_new_user

            settings_on = BotSettings(
                upi_id="",
                upi_name="TeraBox Premium",
                premium_price_inr=50,
                premium_days=30,
                free_daily_limit=5,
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
            s_text, s_buttons = _render_settings_view(settings_on)
            self.assertIn("New User Alert", s_text)
            self.assertIn("🟢 ON", s_text)
            cb_ids = [b.get("callback_data") for row in s_buttons for b in row]
            self.assertIn("adm:toggle_new_user", cb_ids)

            user = UserRecord(
                user_id=987654,
                username="rahul_dev",
                first_name="Rahul",
                is_banned=False,
                is_premium=False,
                premium_until=None,
                daily_count=0,
                last_reset_date="2026-12-12",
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
                    settings_on,
                    full_name="Rahul Sharma",
                    start_arg="vid_abc123",
                )
            )
            self.assertEqual({cid for cid, _ in sent_calls}, {111, 222})
            self.assertIn("Rahul Sharma", sent_calls[0][1])
            self.assertIn("@rahul_dev", sent_calls[0][1])
            self.assertIn("vid_abc123", sent_calls[0][1])
            self.assertIn("42", sent_calls[0][1])

            sent_calls.clear()
            settings_off = BotSettings(**{**settings_on.__dict__, "notify_new_users": False})
            asyncio.run(
                _notify_admins_new_user(
                    fake_state,
                    user,
                    settings_off,
                    full_name="Rahul Sharma",
                )
            )
            self.assertEqual(sent_calls, [])

    def test_batch_ad_credits_cache_history_share_and_expiry(self) -> None:
        from datetime import datetime, timedelta, timezone

        with self._mocked_bot_modules():
            from bot.database import BotSettings, CachedFileRecord, HistoryRecord, UserRecord
            from bot.handlers_user import (
                _build_batch_view,
                _build_history_view,
                _process_single_file,
                _video_special_link,
                _video_telegram_share_url,
                run_premium_expiry_check,
            )
            from bot.state import PendingBatch

            # 1. Special share link
            link = _video_special_link("@TestBot", "vid123")
            self.assertEqual(link, "https://t.me/TestBot?start=vid_vid123")
            share = _video_telegram_share_url(link, "Demo Movie")
            self.assertIn("https://t.me/share/url?", share)
            self.assertIn("vid_vid123", share)

            # 2. Selective batch view + shortfall Watch Ad URL
            settings = BotSettings(
                upi_id="ok@upi",
                upi_name="Pay",
                premium_price_inr=50,
                premium_days=30,
                free_daily_limit=5,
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
            user_low = UserRecord(
                user_id=10,
                username="u10",
                first_name="U",
                is_banned=False,
                is_premium=False,
                premium_until=None,
                daily_count=4,  # 1 credit left
                last_reset_date="2026-12-12",
                total_downloads=4,
                total_bytes=1000,
            )
            tb_files = parse_terabox_response(SAMPLE_RESPONSE).files  # 2 files
            batch = PendingBatch(user_id=10, files=tb_files, terabox_url="https://1024terabox.com/s/xyz")
            b_text, b_buttons = _build_batch_view(
                settings, user_low, "tok1", batch, public_base_url="https://app.example.com"
            )
            self.assertIn("Selected:</b> 2/2", b_text)
            self.assertIn("1</b> aur credit(s)", b_text)
            flat_btns = [b for row in b_buttons for b in row]
            self.assertTrue(
                any(
                    b.get("web_app", {}).get("url") == "https://app.example.com/miniapp?tab=account&need=1"
                    for b in flat_btns
                )
            )
            self.assertTrue(any(b.get("callback_data") == "dl:refresh:tok1:0" for b in flat_btns))

            # Deselecting 1 file brings selected down to 1 -> matches 1 credit -> unlocks download button
            batch.selected.remove(1)
            b_text2, b_buttons2 = _build_batch_view(
                settings, user_low, "tok1", batch, public_base_url="https://app.example.com"
            )
            self.assertNotIn("Credits Kam Hain", b_text2)
            self.assertTrue(
                any(b.get("callback_data") == "dl:batch:tok1" for row in b_buttons2 for b in row)
            )

            # 3. Instant Telegram file_id cache hit in _process_single_file (never hits download_file)
            cached_rec = CachedFileRecord(
                id="vid01",
                terabox_url="https://1024terabox.com/s/xyz",
                name=tb_files[0].name,
                size=tb_files[0].size,
                quality="1080p",
                duration="01:11",
                tg_file_id="BAACAgIAAxkDAA",
                is_video=True,
            )
            fake_cache_state = SimpleNamespace(
                bot_username="TestBot",
                config=SimpleNamespace(download_dir=os.path.join(".", "tmp_dl"), xapiverse_api_url=""),
                download_semaphore=asyncio.Semaphore(1),
                bot_api=SimpleNamespace(
                    send_cached_media=AsyncMock(return_value=777),
                    edit_or_send=AsyncMock(),
                ),
                db=SimpleNamespace(
                    get_settings=AsyncMock(return_value=settings),
                    get_user=AsyncMock(return_value=user_low),
                    get_cached_file=AsyncMock(return_value=cached_rec),
                    make_video_id=MagicMock(return_value="vid01"),
                    record_download=AsyncMock(),
                    record_user_history=AsyncMock(),
                ),
            )
            with patch("bot.handlers_user.download_file", side_effect=AssertionError("Must not download!")):
                ok = asyncio.run(
                    _process_single_file(
                        MagicMock(),
                        fake_cache_state,
                        10,
                        None,
                        10,
                        tb_files[0],
                        99,
                        terabox_url="https://1024terabox.com/s/xyz",
                        video_id="vid01",
                    )
                )
            self.assertTrue(ok)
            fake_cache_state.bot_api.send_cached_media.assert_awaited_once()
            fake_cache_state.db.record_user_history.assert_awaited_once()

            # 4. User History renderer
            hist_item = HistoryRecord(
                id="10:vid01",
                user_id=10,
                video_id="vid01",
                terabox_url="https://1024terabox.com/s/xyz",
                name="demo_video.mp4",
                size=1024,
                size_formatted="1 KB",
                quality="1080p",
                duration="01:11",
                thumbnail=None,
                action="download",
                updated_at=datetime.now(timezone.utc),
            )
            fake_hist_state = SimpleNamespace(
                db=SimpleNamespace(list_user_history=AsyncMock(return_value=([hist_item], 1)))
            )
            h_text, h_buttons = asyncio.run(_build_history_view(fake_hist_state, user_low, page=1))
            self.assertIn("demo_video.mp4", h_text)
            self.assertTrue(
                any(b.get("callback_data") == "usr:hopen:vid01" for row in h_buttons for b in row)
            )

            # 5. Premium Expiry Reminder + Expired notification
            soon_user = UserRecord(
                user_id=20,
                username="u20",
                first_name="Soon",
                is_banned=False,
                is_premium=True,
                premium_until=datetime.now(timezone.utc) + timedelta(hours=20),
                daily_count=0,
                last_reset_date="2026-12-12",
                total_downloads=1,
                total_bytes=100,
            )
            expired_user = UserRecord(
                user_id=21,
                username="u21",
                first_name="Exp",
                is_banned=False,
                is_premium=False,
                premium_until=None,
                daily_count=0,
                last_reset_date="2026-12-12",
                total_downloads=1,
                total_bytes=100,
                language="en",
            )
            fake_exp_state = SimpleNamespace(
                bot_api=SimpleNamespace(send_message=AsyncMock(return_value=500)),
                db=SimpleNamespace(
                    get_settings=AsyncMock(return_value=settings),
                    find_users_needing_expiry_reminder=AsyncMock(return_value=[soon_user]),
                    mark_expiry_reminded=AsyncMock(),
                    expire_due_premium_users=AsyncMock(return_value=[expired_user]),
                ),
            )
            reminded_cnt, exp_cnt = asyncio.run(run_premium_expiry_check(fake_exp_state))
            self.assertEqual((reminded_cnt, exp_cnt), (1, 1))
            self.assertEqual(fake_exp_state.bot_api.send_message.await_count, 2)
            fake_exp_state.db.mark_expiry_reminded.assert_awaited_once()

    def test_aria2_progress_parser_and_mp4_faststart(self) -> None:
        self.assertEqual(
            parse_aria2_progress("[#abc123 12.5MiB/100MiB(12%) CN:16 DL:6.2MiB ETA:14s]"),
            (int(12.5 * 1024 * 1024), 100 * 1024 * 1024),
        )
        self.assertEqual(
            parse_aria2_progress("1048576B/10485760B(10%) CN:16"),
            (1048576, 10485760),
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

    def test_parallel_range_and_single_stream_download(self) -> None:
        import bot.downloader as dl_mod

        payload = os.urandom(6 * 1024 * 1024 + 12345)  # ~6 MB
        range_requests = 0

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
                self.content_length = int(headers.get("Content-Length", len(body))) if (headers.get("Content-Length") or body) else None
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
                        end = min(int(end_s) if end_s else len(payload) - 1, len(payload) - 1)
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
                        {"Content-Length": str(len(payload)), "Accept-Ranges": "bytes"},
                        payload,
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
                progress_events: list[tuple[int, int]] = []

                async def cb(done: int, total: int) -> None:
                    progress_events.append((done, total))

                with (
                    patch.object(dl_mod, "aiohttp", fake_aiohttp),
                    patch("bot.downloader.shutil.which", return_value=None),
                ):
                    out1 = await download_file(
                        "https://cdn.example/range.bin",
                        tmp_dir,
                        "range.bin",
                        connections=4,
                        progress_cb=cb,
                    )
                    self.assertEqual(out1.read_bytes(), payload)
                    self.assertGreaterEqual(range_requests, 2)
                    self.assertEqual(progress_events[-1], (len(payload), len(payload)))

                    out2 = await download_file(
                        "https://cdn.example/single.bin",
                        tmp_dir,
                        "single.bin",
                        connections=4,
                    )
                    self.assertEqual(out2.read_bytes(), payload[:102400])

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

    def test_slow_download_fallback_to_hls_and_fast_button(self) -> None:
        with self._mocked_bot_modules():
            from bot.database import BotSettings, UserRecord
            from bot.handlers_user import _process_single_file, _send_file_preview

            settings = BotSettings(
                upi_id="",
                upi_name="Pay",
                premium_price_inr=50,
                premium_days=30,
                free_daily_limit=5,
                free_max_file_size_mb=500,
                premium_max_file_size_mb=2000,
                force_join_channels=[],
                file_caption="{file_name}",
                auto_delete_seconds=0,
                welcome_text="",
                support_url="",
                maintenance_mode=False,
            )
            user = UserRecord(
                user_id=77,
                username="u77",
                first_name="U",
                is_banned=False,
                is_premium=False,
                premium_until=None,
                daily_count=0,
                last_reset_date="2026-12-12",
                total_downloads=0,
                total_bytes=0,
            )
            tb_file = parse_terabox_response(SAMPLE_RESPONSE).files[0]

            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                hls_out = tmp_path / "sample_1080p.mp4"
                hls_out.write_bytes(b"fake_mp4_data")

                sent_buttons: list[list[dict]] = []

                async def fake_edit_or_send(
                    chat_id, text, message_id=None, buttons=None
                ):
                    if buttons:
                        sent_buttons.extend(buttons)
                    return 101

                fake_state = SimpleNamespace(
                    bot_username="TestBot",
                    config=SimpleNamespace(
                        download_dir=tmp_path,
                        xapiverse_api_url="",
                        public_base_url="",
                    ),
                    download_semaphore=asyncio.Semaphore(1),
                    bot_api=SimpleNamespace(
                        edit_or_send=AsyncMock(side_effect=fake_edit_or_send),
                        edit_message_text=AsyncMock(),
                        edit_message_reply_markup=AsyncMock(),
                        send_photo=AsyncMock(return_value=None),
                    ),
                    db=SimpleNamespace(
                        get_settings=AsyncMock(return_value=settings),
                        get_user=AsyncMock(return_value=user),
                        get_cached_file=AsyncMock(return_value=None),
                        delete_cached_file=AsyncMock(),
                        save_cached_file=AsyncMock(),
                        make_video_id=MagicMock(return_value="vid_fast"),
                        record_download=AsyncMock(),
                        record_user_history=AsyncMock(),
                    ),
                )

                asyncio.run(
                    _send_file_preview(
                        fake_state,
                        77,
                        user,
                        settings,
                        "tok_fast",
                        0,
                        tb_file,
                        terabox_url="https://1024terabox.com/s/xyz",
                    )
                )
                flat_cbs = [
                    b.get("callback_data") for row in sent_buttons for b in row
                ]
                self.assertIn("dl:one:tok_fast:0", flat_cbs)
                self.assertIn("dl:fast:tok_fast:0", flat_cbs)

                fake_client = SimpleNamespace(
                    send_file=AsyncMock(return_value=SimpleNamespace(id=555, media=None))
                )
                with (
                    patch(
                        "bot.handlers_user.download_file",
                        side_effect=SlowDownloadError("too slow"),
                    ),
                    patch(
                        "bot.handlers_user.download_hls_video",
                        new=AsyncMock(return_value=hls_out),
                    ) as mock_hls,
                    patch(
                        "bot.handlers_user.probe_video",
                        new=AsyncMock(
                            return_value=SimpleNamespace(
                                duration=71,
                                width=1280,
                                height=720,
                                video_codec="h264",
                                audio_codec="aac",
                            )
                        ),
                    ),
                    patch(
                        "bot.handlers_user.prepare_streamable_video",
                        new=AsyncMock(return_value=hls_out),
                    ),
                    patch(
                        "bot.handlers_user.prepare_thumbnail",
                        new=AsyncMock(return_value=None),
                    ),
                    patch(
                        "bot.handlers_user.download_thumbnail",
                        new=AsyncMock(return_value=None),
                    ),
                ):
                    ok = asyncio.run(
                        _process_single_file(
                            fake_client,
                            fake_state,
                            77,
                            None,
                            77,
                            tb_file,
                            99,
                            terabox_url="https://1024terabox.com/s/xyz",
                            video_id="vid_fast",
                        )
                    )
                self.assertTrue(ok)
                mock_hls.assert_awaited_once()
                self.assertEqual(
                    mock_hls.call_args.kwargs["m3u8_url"],
                    "https://example.workers.dev/720.m3u8",
                )
                fake_client.send_file.assert_awaited_once()
                fake_state.db.save_cached_file.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
