"""Async MongoDB persistence via PyMongo's native AsyncMongoClient."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import re
from typing import Any
from uuid import uuid4

from pymongo import AsyncMongoClient, ReturnDocument


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _today_str() -> str:
    return _utc_now().strftime("%Y-%m-%d")


def _month_str() -> str:
    return _utc_now().strftime("%Y-%m")


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def mask_api_key(key: str) -> str:
    """Return a safely masked representation of an API key for UI display."""
    if len(key) <= 10:
        return "*" * len(key)
    return f"{key[:7]}...{key[-4:]}"


DEFAULT_FILE_CAPTION = (
    "🎬 <b>{file_name}</b>\n\n"
    "📦 <b>ꜱɪᴢᴇ:</b> {size}\n"
    "🎞 <b>ǫᴜᴀʟɪᴛʏ:</b> {quality} | ⏱ {duration}"
)


@dataclass
class BotSettings:
    upi_id: str
    upi_name: str
    premium_price_inr: int
    premium_days: int
    free_daily_limit: int
    free_max_file_size_mb: int
    premium_max_file_size_mb: int
    force_join_channels: list[str]
    file_caption: str
    auto_delete_seconds: int
    welcome_text: str
    support_url: str
    maintenance_mode: bool
    ads_enabled: bool = True
    monetag_zone_id: str = "12472272"
    monetag_format: str = "interstitial"
    bonus_per_ad: int = 1
    max_bonus_ads_per_day: int = 5
    log_channel_id: str = ""
    stream_cache_minutes: int = 60
    auto_rotate_keys: bool = True
    notify_new_users: bool = True
    nightheast_access_code: str = ""

    @property
    def free_max_file_size_bytes(self) -> int:
        return self.free_max_file_size_mb * 1024 * 1024

    @property
    def premium_max_file_size_bytes(self) -> int:
        return self.premium_max_file_size_mb * 1024 * 1024


@dataclass
class UserRecord:
    user_id: int
    username: str | None
    first_name: str | None
    is_banned: bool
    is_premium: bool
    premium_until: datetime | None
    daily_count: int
    last_reset_date: str
    total_downloads: int
    total_bytes: int
    language: str = "hinglish"
    bonus_downloads: int = 0
    ads_watched_today: int = 0
    expiry_reminded_until: str = ""


@dataclass
class ApiKeyRecord:
    id: str
    api_key: str
    label: str
    is_active: bool
    monthly_requests: int
    last_credits_remaining: str | None
    last_used_at: datetime | None
    created_at: datetime


@dataclass
class StreamTokenRecord:
    token: str
    user_id: int
    title: str
    quality: str
    stream_url: str
    streams: dict[str, str]
    subtitle_url: str | None
    size_label: str
    duration: str | None
    is_limit_stream: bool
    thumbnail: str | None
    expires_at: datetime
    ad_unlocked: bool = False
    video_id: str = ""
    require_ad: bool = False


@dataclass
class SavedVideoRecord:
    id: str
    terabox_url: str
    file_index: int
    name: str
    size: int
    size_formatted: str
    quality: str
    duration: str | None
    thumbnail: str | None
    streams: dict[str, str]
    subtitle_url: str | None
    submitted_by: int
    stream_updated_at: datetime
    created_at: datetime
    has_thumb: bool = False
    access_code: str = ""


@dataclass
class PaymentRequestRecord:
    id: str
    user_id: int
    username: str | None
    first_name: str | None
    amount_inr: int
    days: int
    status: str
    created_at: datetime
    reviewed_by: int | None = None
    reviewed_at: datetime | None = None


@dataclass
class CachedFileRecord:
    id: str
    terabox_url: str
    name: str
    size: int
    quality: str
    duration: str | None
    tg_file_id: str
    is_video: bool
    backup_chat_id: int | str | None = None
    backup_message_id: int | None = None
    created_at: datetime | None = None


@dataclass
class HistoryRecord:
    id: str
    user_id: int
    video_id: str
    terabox_url: str
    name: str
    size: int
    size_formatted: str
    quality: str
    duration: str | None
    thumbnail: str | None
    action: str
    updated_at: datetime


@dataclass
class BotStats:
    total_users: int
    active_today: int
    premium_users: int
    banned_users: int
    pending_payments: int
    total_downloads: int
    total_bytes: int
    total_api_keys: int
    active_key_label: str | None
    active_key_monthly_requests: int
    active_key_credits: str | None
    total_saved_videos: int = 0


class Database:
    """Async MongoDB data layer."""

    def __init__(self, mongodb_uri: str, db_name: str) -> None:
        self._uri = mongodb_uri
        self._db_name = db_name
        self._client: AsyncMongoClient | None = None
        self._db: Any = None

    async def connect(
        self,
        *,
        default_free_daily_limit: int = 5,
        default_free_max_mb: int = 500,
        default_premium_max_mb: int = 2000,
        default_force_join: tuple[str, ...] = (),
        default_monetag_zone_id: str = "12472272",
        default_log_channel_id: str = "",
        default_nightheast_access_code: str = "",
    ) -> None:
        self._client = AsyncMongoClient(self._uri)
        self._db = self._client[self._db_name]

        await self._db.api_keys.create_index("api_key", unique=True)
        await self._db.stream_tokens.create_index("expires_at", expireAfterSeconds=0)
        await self._db.payment_requests.create_index([("user_id", 1), ("status", 1)])
        await self._db.saved_videos.create_index([("created_at", -1)])
        await self._db.saved_videos.create_index("terabox_url")
        await self._db.cached_files.create_index("terabox_url")
        await self._db.user_history.create_index([("user_id", 1), ("updated_at", -1)])
        await self._db.users.create_index([("is_premium", 1), ("premium_until", 1)])

        await self._db.settings.update_one(
            {"_id": "bot_config"},
            {
                "$setOnInsert": {
                    "upi_id": "",
                    "upi_name": "Nightheast Premium",
                    "premium_price_inr": 50,
                    "premium_days": 30,
                    "free_daily_limit": default_free_daily_limit,
                    "free_max_file_size_mb": default_free_max_mb,
                    "premium_max_file_size_mb": default_premium_max_mb,
                    "force_join_channels": list(default_force_join),
                    "file_caption": DEFAULT_FILE_CAPTION,
                    "auto_delete_seconds": 0,
                    "welcome_text": "",
                    "support_url": "",
                    "maintenance_mode": False,
                    "ads_enabled": bool(default_monetag_zone_id),
                    "monetag_zone_id": default_monetag_zone_id,
                    "monetag_format": "interstitial",
                    "bonus_per_ad": 1,
                    "max_bonus_ads_per_day": 20,
                    "log_channel_id": default_log_channel_id,
                    "stream_cache_minutes": 60,
                    "auto_rotate_keys": True,
                    "notify_new_users": True,
                    "nightheast_access_code": default_nightheast_access_code,
                }
            },
            upsert=True,
        )
        if default_monetag_zone_id:
            await self._db.settings.update_one(
                {"_id": "bot_config", "monetag_zone_id": {"$exists": False}},
                {
                    "$set": {
                        "monetag_zone_id": default_monetag_zone_id,
                        "monetag_format": "interstitial",
                        "ads_enabled": True,
                    }
                },
            )

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None
            self._db = None

    @property
    def db(self) -> Any:
        if self._db is None:
            raise RuntimeError("MongoDB is not connected.")
        return self._db

    # ------------------------------------------------------------------
    # Live Customizable Settings
    # ------------------------------------------------------------------

    async def get_settings(self) -> BotSettings:
        doc = await self.db.settings.find_one({"_id": "bot_config"}) or {}
        return BotSettings(
            upi_id=str(doc.get("upi_id") or ""),
            upi_name=str(doc.get("upi_name") or "Nightheast Premium"),
            premium_price_inr=int(doc.get("premium_price_inr") or 50),
            premium_days=int(doc.get("premium_days") or 30),
            free_daily_limit=(
                max(0, int(doc["free_daily_limit"]))
                if doc.get("free_daily_limit") is not None
                else 5
            ),
            free_max_file_size_mb=int(doc.get("free_max_file_size_mb") or 500),
            premium_max_file_size_mb=int(doc.get("premium_max_file_size_mb") or 2000),
            force_join_channels=list(doc.get("force_join_channels") or []),
            file_caption=str(doc.get("file_caption") or DEFAULT_FILE_CAPTION),
            auto_delete_seconds=int(doc.get("auto_delete_seconds") or 0),
            welcome_text=str(doc.get("welcome_text") or ""),
            support_url=str(doc.get("support_url") or ""),
            maintenance_mode=bool(doc.get("maintenance_mode", False)),
            ads_enabled=bool(doc.get("ads_enabled", True)),
            monetag_zone_id=str(doc.get("monetag_zone_id") or "12472272"),
            monetag_format=str(doc.get("monetag_format") or "interstitial"),
            bonus_per_ad=max(1, int(doc.get("bonus_per_ad") or 1)),
            max_bonus_ads_per_day=(
                max(0, int(doc["max_bonus_ads_per_day"]))
                if doc.get("max_bonus_ads_per_day") is not None
                else 20
            ),
            log_channel_id=str(doc.get("log_channel_id") or ""),
            stream_cache_minutes=max(0, int(doc.get("stream_cache_minutes", 60))),
            auto_rotate_keys=bool(doc.get("auto_rotate_keys", True)),
            notify_new_users=bool(doc.get("notify_new_users", True)),
            nightheast_access_code=str(doc.get("nightheast_access_code") or ""),
        )

    async def update_settings(self, **fields: Any) -> BotSettings:
        if fields:
            await self.db.settings.update_one(
                {"_id": "bot_config"},
                {"$set": fields},
                upsert=True,
            )
        return await self.get_settings()

    # ------------------------------------------------------------------
    # Users, Daily Quotas & Premium Plans
    # ------------------------------------------------------------------

    def _doc_to_user(self, doc: dict[str, Any]) -> UserRecord:
        lang = str(doc.get("language") or "hinglish")
        if lang not in ("hinglish", "en"):
            lang = "hinglish"
        return UserRecord(
            user_id=int(doc["_id"]),
            username=doc.get("username"),
            first_name=doc.get("first_name"),
            is_banned=bool(doc.get("is_banned", False)),
            is_premium=bool(doc.get("is_premium", False)),
            premium_until=_ensure_utc(doc.get("premium_until")),
            daily_count=int(doc.get("daily_count", 0)),
            last_reset_date=str(doc.get("last_reset_date") or _today_str()),
            total_downloads=int(doc.get("total_downloads", 0)),
            total_bytes=int(doc.get("total_bytes", 0)),
            language=lang,
            bonus_downloads=int(doc.get("bonus_downloads", 0)),
            ads_watched_today=int(doc.get("ads_watched_today", 0)),
            expiry_reminded_until=str(doc.get("expiry_reminded_until") or ""),
        )

    async def _refresh_user_doc(self, doc: dict[str, Any]) -> UserRecord:
        now = _utc_now()
        today = now.strftime("%Y-%m-%d")
        updates: dict[str, Any] = {}

        if doc.get("last_reset_date") != today:
            updates["daily_count"] = 0
            updates["bonus_downloads"] = 0
            updates["ads_watched_today"] = 0
            updates["last_reset_date"] = today

        premium_until = _ensure_utc(doc.get("premium_until"))
        if doc.get("is_premium") and premium_until is not None and premium_until <= now:
            updates["is_premium"] = False
            updates["premium_until"] = None

        if updates:
            updates["updated_at"] = now
            doc = await self.db.users.find_one_and_update(
                {"_id": doc["_id"]},
                {"$set": updates},
                return_document=ReturnDocument.AFTER,
            )
        return self._doc_to_user(doc)

    async def upsert_user_with_status(
        self,
        user_id: int,
        username: str | None = None,
        first_name: str | None = None,
    ) -> tuple[UserRecord, bool]:
        """Upsert a user atomically and return `(UserRecord, is_new_user)`."""
        now = _utc_now()
        today = now.strftime("%Y-%m-%d")
        set_fields: dict[str, Any] = {"updated_at": now}
        if username is not None:
            set_fields["username"] = username
        if first_name is not None:
            set_fields["first_name"] = first_name

        before = await self.db.users.find_one_and_update(
            {"_id": user_id},
            {
                "$set": set_fields,
                "$setOnInsert": {
                    "is_banned": False,
                    "is_premium": False,
                    "premium_until": None,
                    "daily_count": 0,
                    "last_reset_date": today,
                    "total_downloads": 0,
                    "total_bytes": 0,
                    "bonus_downloads": 0,
                    "ads_watched_today": 0,
                    "language": "hinglish",
                    "created_at": now,
                },
            },
            upsert=True,
            return_document=ReturnDocument.BEFORE,
        )
        doc = await self.db.users.find_one({"_id": user_id})
        return await self._refresh_user_doc(doc), (before is None)

    async def upsert_user(
        self,
        user_id: int,
        username: str | None = None,
        first_name: str | None = None,
    ) -> UserRecord:
        user, _ = await self.upsert_user_with_status(
            user_id, username=username, first_name=first_name
        )
        return user

    async def count_users(self) -> int:
        return int(await self.db.users.count_documents({}))

    async def get_user(self, user_id: int) -> UserRecord | None:
        doc = await self.db.users.find_one({"_id": user_id})
        if doc is None:
            return None
        return await self._refresh_user_doc(doc)

    async def record_download(self, user_id: int, file_size_bytes: int) -> None:
        user = await self.get_user(user_id)
        if user is None:
            return
        now = _utc_now()
        await self.db.users.update_one(
            {"_id": user_id},
            {
                "$inc": {
                    "daily_count": 1,
                    "total_downloads": 1,
                    "total_bytes": max(0, int(file_size_bytes)),
                },
                "$set": {
                    "last_reset_date": now.strftime("%Y-%m-%d"),
                    "updated_at": now,
                },
            },
        )

    async def set_premium(self, user_id: int, days: int) -> UserRecord:
        await self.upsert_user(user_id)
        now = _utc_now()
        premium_until = (now + timedelta(days=days)) if days > 0 else None
        doc = await self.db.users.find_one_and_update(
            {"_id": user_id},
            {
                "$set": {
                    "is_premium": True,
                    "premium_until": premium_until,
                    "updated_at": now,
                }
            },
            return_document=ReturnDocument.AFTER,
        )
        return self._doc_to_user(doc)

    async def remove_premium(self, user_id: int) -> bool:
        res = await self.db.users.update_one(
            {"_id": user_id},
            {
                "$set": {
                    "is_premium": False,
                    "premium_until": None,
                    "updated_at": _utc_now(),
                }
            },
        )
        return res.matched_count > 0

    async def set_ban(self, user_id: int, banned: bool) -> None:
        await self.upsert_user(user_id)
        await self.db.users.update_one(
            {"_id": user_id},
            {"$set": {"is_banned": bool(banned), "updated_at": _utc_now()}},
        )

    async def set_user_language(self, user_id: int, language: str) -> UserRecord:
        lang = language if language in ("hinglish", "en") else "hinglish"
        await self.upsert_user(user_id)
        doc = await self.db.users.find_one_and_update(
            {"_id": user_id},
            {"$set": {"language": lang, "updated_at": _utc_now()}},
            return_document=ReturnDocument.AFTER,
        )
        return self._doc_to_user(doc)

    async def grant_ad_bonus(
        self, user_id: int, bonus_amount: int, max_ads_per_day: int
    ) -> tuple[bool, UserRecord]:
        """Grant bonus download credits after watching a rewarded ad (`0` = unlimited)."""
        user = await self.upsert_user(user_id)
        unlimited = max_ads_per_day <= 0
        if (not unlimited) and user.ads_watched_today >= max_ads_per_day:
            return False, user
        now = _utc_now()
        query: dict[str, Any] = {"_id": user_id}
        if not unlimited:
            query["ads_watched_today"] = {"$lt": max_ads_per_day}
        doc = await self.db.users.find_one_and_update(
            query,
            {
                "$inc": {
                    "bonus_downloads": max(1, bonus_amount),
                    "ads_watched_today": 1,
                },
                "$set": {"updated_at": now},
            },
            return_document=ReturnDocument.AFTER,
        )
        if doc is None:
            latest = await self.get_user(user_id)
            assert latest is not None
            return False, latest
        return True, self._doc_to_user(doc)

    async def find_users_needing_expiry_reminder(
        self, within_hours: int = 48
    ) -> list[UserRecord]:
        """Return premium users whose plan expires within `within_hours` and haven't been reminded yet."""
        now = _utc_now()
        horizon = now + timedelta(hours=within_hours)
        cursor = self.db.users.find(
            {
                "is_premium": True,
                "is_banned": {"$ne": True},
                "premium_until": {"$gt": now, "$lte": horizon},
            }
        )
        docs = await cursor.to_list(length=None)
        results: list[UserRecord] = []
        for doc in docs:
            user = self._doc_to_user(doc)
            if user.premium_until is None:
                continue
            until_key = user.premium_until.strftime("%Y-%m-%d")
            if user.expiry_reminded_until != until_key:
                results.append(user)
        return results

    async def mark_expiry_reminded(self, user_id: int, until_key: str) -> None:
        await self.db.users.update_one(
            {"_id": user_id},
            {"$set": {"expiry_reminded_until": until_key, "updated_at": _utc_now()}},
        )

    async def expire_due_premium_users(self) -> list[UserRecord]:
        """Downgrade users whose `premium_until` has passed and return them for notification."""
        now = _utc_now()
        cursor = self.db.users.find(
            {
                "is_premium": True,
                "premium_until": {"$ne": None, "$lte": now},
            }
        )
        docs = await cursor.to_list(length=None)
        expired_users: list[UserRecord] = []
        for doc in docs:
            updated = await self.db.users.find_one_and_update(
                {
                    "_id": doc["_id"],
                    "is_premium": True,
                    "premium_until": {"$ne": None, "$lte": now},
                },
                {
                    "$set": {
                        "is_premium": False,
                        "premium_until": None,
                        "updated_at": now,
                    }
                },
                return_document=ReturnDocument.AFTER,
            )
            if updated is not None:
                expired_users.append(self._doc_to_user(updated))
        return expired_users

    async def get_all_non_banned_user_ids(self) -> list[int]:
        cursor = self.db.users.find({"is_banned": {"$ne": True}}, {"_id": 1})
        docs = await cursor.to_list(length=None)
        return [int(d["_id"]) for d in docs]

    # ------------------------------------------------------------------
    # Multi-API Key Management (One Active Key at a Time + Monthly Usage)
    # ------------------------------------------------------------------

    def _doc_to_api_key(
        self, doc: dict[str, Any], month_key: str
    ) -> ApiKeyRecord:
        usage_map = doc.get("monthly_usage") or {}
        return ApiKeyRecord(
            id=str(doc["_id"]),
            api_key=str(doc["api_key"]),
            label=str(doc.get("label") or ""),
            is_active=bool(doc.get("is_active", False)),
            monthly_requests=int(usage_map.get(month_key, 0)),
            last_credits_remaining=doc.get("last_credits_remaining"),
            last_used_at=_ensure_utc(doc.get("last_used_at")),
            created_at=_ensure_utc(doc.get("created_at")) or _utc_now(),
        )

    async def add_api_key(
        self, api_key: str, label: str = "", activate: bool | None = None
    ) -> ApiKeyRecord:
        cleaned_key = api_key.strip()
        cleaned_label = label.strip() or f"Key-{cleaned_key[-4:]}"
        existing_count = await self.db.api_keys.count_documents({})
        should_activate = (existing_count == 0) if activate is None else activate

        if should_activate:
            await self.db.api_keys.update_many({}, {"$set": {"is_active": False}})

        key_id = uuid4().hex[:8]
        doc = {
            "_id": key_id,
            "api_key": cleaned_key,
            "label": cleaned_label,
            "is_active": bool(should_activate),
            "monthly_usage": {},
            "last_credits_remaining": None,
            "last_used_at": None,
            "created_at": _utc_now(),
        }
        await self.db.api_keys.insert_one(doc)
        return self._doc_to_api_key(doc, _month_str())

    async def list_api_keys(
        self, month_key: str | None = None
    ) -> list[ApiKeyRecord]:
        target_month = month_key or _month_str()
        cursor = self.db.api_keys.find().sort(
            [("is_active", -1), ("created_at", 1)]
        )
        docs = await cursor.to_list(length=None)
        return [self._doc_to_api_key(d, target_month) for d in docs]

    async def get_api_key_by_id(
        self, key_id: str, month_key: str | None = None
    ) -> ApiKeyRecord | None:
        doc = await self.db.api_keys.find_one({"_id": key_id})
        if doc is None:
            return None
        return self._doc_to_api_key(doc, month_key or _month_str())

    async def get_active_api_key(
        self, month_key: str | None = None
    ) -> ApiKeyRecord | None:
        doc = await self.db.api_keys.find_one({"is_active": True})
        if doc is None:
            return None
        return self._doc_to_api_key(doc, month_key or _month_str())

    async def set_active_api_key(self, key_id: str) -> bool:
        target = await self.db.api_keys.find_one({"_id": key_id})
        if target is None:
            return False
        await self.db.api_keys.update_many({}, {"$set": {"is_active": False}})
        await self.db.api_keys.update_one(
            {"_id": key_id}, {"$set": {"is_active": True}}
        )
        return True

    async def deactivate_all_api_keys(self) -> None:
        await self.db.api_keys.update_many({}, {"$set": {"is_active": False}})

    async def delete_api_key(self, key_id: str) -> bool:
        res = await self.db.api_keys.delete_one({"_id": key_id})
        return res.deleted_count > 0

    async def record_api_key_usage(
        self,
        key_id: str,
        credits_remaining: str | None = None,
        month_key: str | None = None,
    ) -> None:
        target_month = month_key or _month_str()
        update_doc: dict[str, Any] = {
            "$inc": {f"monthly_usage.{target_month}": 1},
            "$set": {"last_used_at": _utc_now()},
        }
        if credits_remaining is not None:
            update_doc["$set"]["last_credits_remaining"] = credits_remaining

        await self.db.api_keys.update_one({"_id": key_id}, update_doc)

    async def find_next_available_api_key(
        self, exclude_key_id: str, month_key: str | None = None
    ) -> ApiKeyRecord | None:
        """Find another key with remaining monthly quota (<100 reqs and not 0/...)."""
        target_month = month_key or _month_str()
        keys = await self.list_api_keys(target_month)
        for item in keys:
            if item.id == exclude_key_id:
                continue
            credits = (item.last_credits_remaining or "").strip()
            if credits.startswith("0/"):
                continue
            if item.monthly_requests >= 100:
                continue
            return item
        return None

    # ------------------------------------------------------------------
    # Mini App Stream Tokens (TTL auto-cleanup)
    # ------------------------------------------------------------------

    async def create_stream_token(
        self,
        *,
        user_id: int,
        title: str,
        quality: str,
        stream_url: str,
        streams: dict[str, str] | None = None,
        subtitle_url: str | None = None,
        size_label: str = "",
        duration: str | None = None,
        is_limit_stream: bool = True,
        thumbnail: str | None = None,
        video_id: str = "",
        require_ad: bool = False,
        ttl_hours: int = 6,
    ) -> str:
        token = uuid4().hex[:16]
        stream_map = streams if streams else {quality: stream_url}
        await self.db.stream_tokens.insert_one(
            {
                "_id": token,
                "user_id": user_id,
                "title": title,
                "quality": quality,
                "stream_url": stream_url,
                "streams": stream_map,
                "subtitle_url": subtitle_url,
                "size_label": size_label,
                "duration": duration,
                "is_limit_stream": is_limit_stream,
                "thumbnail": thumbnail,
                "ad_unlocked": False,
                "require_ad": bool(require_ad),
                "video_id": video_id,
                "expires_at": _utc_now() + timedelta(hours=ttl_hours),
            }
        )
        return token

    async def get_stream_token(self, token: str) -> StreamTokenRecord | None:
        doc = await self.db.stream_tokens.find_one({"_id": token})
        if doc is None:
            return None
        expires_at = _ensure_utc(doc.get("expires_at")) or _utc_now()
        if expires_at <= _utc_now():
            return None
        quality = str(doc["quality"])
        stream_url = str(doc["stream_url"])
        raw_streams = doc.get("streams")
        streams = (
            {str(k): str(v) for k, v in raw_streams.items() if isinstance(v, str)}
            if isinstance(raw_streams, dict) and raw_streams
            else {quality: stream_url}
        )
        return StreamTokenRecord(
            token=str(doc["_id"]),
            user_id=int(doc["user_id"]),
            title=str(doc["title"]),
            quality=quality,
            stream_url=stream_url,
            streams=streams,
            subtitle_url=doc.get("subtitle_url"),
            size_label=str(doc.get("size_label") or ""),
            duration=doc.get("duration"),
            is_limit_stream=bool(doc.get("is_limit_stream", True)),
            thumbnail=doc.get("thumbnail"),
            expires_at=expires_at,
            ad_unlocked=bool(doc.get("ad_unlocked", False)),
            video_id=str(doc.get("video_id") or ""),
            require_ad=bool(doc.get("require_ad", False)),
        )

    async def mark_stream_unlocked(self, token: str) -> bool:
        res = await self.db.stream_tokens.update_one(
            {"_id": token},
            {"$set": {"ad_unlocked": True}},
        )
        return res.matched_count > 0

    async def update_stream_token_urls(
        self,
        token: str,
        *,
        quality: str,
        stream_url: str,
        streams: dict[str, str],
        subtitle_url: str | None,
        thumbnail: str | None,
    ) -> None:
        await self.db.stream_tokens.update_one(
            {"_id": token},
            {
                "$set": {
                    "quality": quality,
                    "stream_url": stream_url,
                    "streams": streams,
                    "subtitle_url": subtitle_url,
                    "thumbnail": thumbnail,
                }
            },
        )

    # ------------------------------------------------------------------
    # UPI Payment Requests
    # ------------------------------------------------------------------

    def _doc_to_payment(self, doc: dict[str, Any]) -> PaymentRequestRecord:
        return PaymentRequestRecord(
            id=str(doc["_id"]),
            user_id=int(doc["user_id"]),
            username=doc.get("username"),
            first_name=doc.get("first_name"),
            amount_inr=int(doc["amount_inr"]),
            days=int(doc["days"]),
            status=str(doc["status"]),
            created_at=_ensure_utc(doc.get("created_at")) or _utc_now(),
            reviewed_by=doc.get("reviewed_by"),
            reviewed_at=_ensure_utc(doc.get("reviewed_at")),
        )

    async def create_payment_request(
        self,
        *,
        user_id: int,
        username: str | None,
        first_name: str | None,
        amount_inr: int,
        days: int,
    ) -> PaymentRequestRecord:
        req_id = uuid4().hex[:10]
        doc = {
            "_id": req_id,
            "user_id": user_id,
            "username": username,
            "first_name": first_name,
            "amount_inr": amount_inr,
            "days": days,
            "status": "pending",
            "created_at": _utc_now(),
            "reviewed_by": None,
            "reviewed_at": None,
        }
        await self.db.payment_requests.insert_one(doc)
        return self._doc_to_payment(doc)

    async def get_payment_request(self, req_id: str) -> PaymentRequestRecord | None:
        doc = await self.db.payment_requests.find_one({"_id": req_id})
        return self._doc_to_payment(doc) if doc else None

    async def resolve_payment_request(
        self, req_id: str, status: str, admin_id: int
    ) -> PaymentRequestRecord | None:
        doc = await self.db.payment_requests.find_one_and_update(
            {"_id": req_id, "status": "pending"},
            {
                "$set": {
                    "status": status,
                    "reviewed_by": admin_id,
                    "reviewed_at": _utc_now(),
                }
            },
            return_document=ReturnDocument.AFTER,
        )
        return self._doc_to_payment(doc) if doc else None

    # ------------------------------------------------------------------
    # Telethon StringSession Persistence (survives Render/Koyeb restarts)
    # ------------------------------------------------------------------

    async def get_telethon_session(self) -> str:
        doc = await self.db.sessions.find_one({"_id": "telethon_bot"})
        return str(doc.get("session") or "") if doc else ""

    async def save_telethon_session(self, session_str: str) -> None:
        if not session_str:
            return
        await self.db.sessions.update_one(
            {"_id": "telethon_bot"},
            {"$set": {"session": session_str, "updated_at": _utc_now()}},
            upsert=True,
        )

    # ------------------------------------------------------------------
    # Saved Videos Catalog (Watch More Feed — Latest First)
    # ------------------------------------------------------------------

    @staticmethod
    def make_video_id(terabox_url: str, name: str) -> str:
        raw = f"{terabox_url.strip()}::{name.strip()}".encode("utf-8")
        return hashlib.sha1(raw).hexdigest()[:12]

    def _doc_to_saved_video(self, doc: dict[str, Any]) -> SavedVideoRecord:
        raw_streams = doc.get("streams")
        streams = (
            {str(k): str(v) for k, v in raw_streams.items() if isinstance(v, str)}
            if isinstance(raw_streams, dict)
            else {}
        )
        return SavedVideoRecord(
            id=str(doc["_id"]),
            terabox_url=str(doc["terabox_url"]),
            file_index=int(doc.get("file_index", 0)),
            name=str(doc["name"]),
            size=int(doc.get("size", 0)),
            size_formatted=str(doc.get("size_formatted") or ""),
            quality=str(doc.get("quality") or "HD"),
            duration=doc.get("duration"),
            thumbnail=doc.get("thumbnail"),
            streams=streams,
            subtitle_url=doc.get("subtitle_url"),
            submitted_by=int(doc.get("submitted_by", 0)),
            stream_updated_at=_ensure_utc(doc.get("stream_updated_at")) or _utc_now(),
            created_at=_ensure_utc(doc.get("created_at")) or _utc_now(),
            has_thumb=bool(doc.get("has_thumb", False)),
            access_code=str(doc.get("access_code") or ""),
        )

    async def save_video_entry(
        self,
        *,
        terabox_url: str,
        file_index: int,
        name: str,
        size: int,
        size_formatted: str,
        quality: str,
        duration: str | None,
        thumbnail: str | None,
        streams: dict[str, str],
        subtitle_url: str | None,
        submitted_by: int,
        thumb_bytes: bytes | None = None,
        access_code: str = "",
    ) -> SavedVideoRecord:
        video_id = self.make_video_id(terabox_url, name)
        now = _utc_now()
        set_doc: dict[str, Any] = {
            "terabox_url": terabox_url,
            "file_index": file_index,
            "name": name,
            "size": int(size),
            "size_formatted": size_formatted,
            "quality": quality or "HD",
            "duration": duration,
            "thumbnail": thumbnail,
            "streams": streams,
            "subtitle_url": subtitle_url,
            "submitted_by": submitted_by,
            "stream_updated_at": now,
            "created_at": now,
        }
        if access_code:
            set_doc["access_code"] = access_code.strip()
        if thumb_bytes and len(thumb_bytes) <= 200_000:
            set_doc["thumb_b64"] = base64.b64encode(thumb_bytes).decode("ascii")
            set_doc["has_thumb"] = True

        doc = await self.db.saved_videos.find_one_and_update(
            {"_id": video_id},
            {"$set": set_doc},
            upsert=True,
            return_document=ReturnDocument.AFTER,
            projection={"thumb_b64": 0},
        )
        return self._doc_to_saved_video(doc)

    async def list_saved_videos(
        self, page: int = 1, per_page: int = 10, query: str = ""
    ) -> tuple[list[SavedVideoRecord], int]:
        page = max(1, page)
        per_page = max(1, min(50, per_page))
        cleaned_q = query.strip()
        filt: dict[str, Any] = (
            {"name": {"$regex": re.escape(cleaned_q), "$options": "i"}}
            if cleaned_q
            else {}
        )
        total = await self.db.saved_videos.count_documents(filt)
        skip = (page - 1) * per_page
        cursor = (
            self.db.saved_videos.find(filt, {"thumb_b64": 0})
            .sort([("created_at", -1)])
            .skip(skip)
            .limit(per_page)
        )
        docs = await cursor.to_list(length=per_page)
        return [self._doc_to_saved_video(d) for d in docs], total

    async def get_saved_video(self, video_id: str) -> SavedVideoRecord | None:
        doc = await self.db.saved_videos.find_one(
            {"_id": video_id}, {"thumb_b64": 0}
        )
        return self._doc_to_saved_video(doc) if doc else None

    async def get_saved_video_thumb(self, video_id: str) -> bytes | None:
        doc = await self.db.saved_videos.find_one(
            {"_id": video_id}, {"thumb_b64": 1}
        )
        raw = doc.get("thumb_b64") if doc else None
        if not raw:
            return None
        try:
            return base64.b64decode(raw)
        except Exception:
            return None

    async def update_saved_video_streams(
        self,
        video_id: str,
        *,
        streams: dict[str, str],
        thumbnail: str | None,
        subtitle_url: str | None,
        thumb_bytes: bytes | None = None,
    ) -> SavedVideoRecord | None:
        now = _utc_now()
        set_doc: dict[str, Any] = {
            "streams": streams,
            "thumbnail": thumbnail,
            "subtitle_url": subtitle_url,
            "stream_updated_at": now,
        }
        if thumb_bytes and len(thumb_bytes) <= 200_000:
            set_doc["thumb_b64"] = base64.b64encode(thumb_bytes).decode("ascii")
            set_doc["has_thumb"] = True

        doc = await self.db.saved_videos.find_one_and_update(
            {"_id": video_id},
            {"$set": set_doc},
            return_document=ReturnDocument.AFTER,
            projection={"thumb_b64": 0},
        )
        return self._doc_to_saved_video(doc) if doc else None

    # ------------------------------------------------------------------
    # Instant Telegram File Cache (file_id / archive copy reuse)
    # ------------------------------------------------------------------

    @staticmethod
    def _cached_file_key(terabox_url: str, name: str, size: int = 0) -> str:
        if terabox_url:
            return Database.make_video_id(terabox_url, name)
        return hashlib.sha1(f"{name}|{size}".encode("utf-8")).hexdigest()[:16]

    def _doc_to_cached_file(self, doc: dict[str, Any]) -> CachedFileRecord:
        return CachedFileRecord(
            id=str(doc["_id"]),
            terabox_url=str(doc.get("terabox_url") or ""),
            name=str(doc.get("name") or ""),
            size=int(doc.get("size") or 0),
            quality=str(doc.get("quality") or ""),
            duration=doc.get("duration"),
            tg_file_id=str(doc.get("tg_file_id") or ""),
            is_video=bool(doc.get("is_video", True)),
            backup_chat_id=doc.get("backup_chat_id"),
            backup_message_id=doc.get("backup_message_id"),
            created_at=_ensure_utc(doc.get("created_at")),
        )

    async def save_cached_file(
        self,
        *,
        terabox_url: str,
        name: str,
        size: int,
        quality: str,
        duration: str | None,
        tg_file_id: str,
        is_video: bool,
        backup_chat_id: int | str | None = None,
        backup_message_id: int | None = None,
    ) -> CachedFileRecord:
        key = self._cached_file_key(terabox_url, name, size)
        now = _utc_now()
        set_doc: dict[str, Any] = {
            "terabox_url": terabox_url,
            "name": name,
            "size": int(size),
            "quality": quality,
            "duration": duration,
            "tg_file_id": tg_file_id,
            "is_video": bool(is_video),
            "created_at": now,
        }
        if backup_chat_id is not None and backup_message_id is not None:
            set_doc["backup_chat_id"] = backup_chat_id
            set_doc["backup_message_id"] = int(backup_message_id)

        doc = await self.db.cached_files.find_one_and_update(
            {"_id": key},
            {"$set": set_doc},
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
        return self._doc_to_cached_file(doc)

    async def get_cached_file(
        self, terabox_url: str, name: str, size: int = 0
    ) -> CachedFileRecord | None:
        key = self._cached_file_key(terabox_url, name, size)
        doc = await self.db.cached_files.find_one({"_id": key})
        if doc is None:
            return None
        return self._doc_to_cached_file(doc)

    async def delete_cached_file(
        self, terabox_url: str, name: str, size: int = 0
    ) -> None:
        key = self._cached_file_key(terabox_url, name, size)
        await self.db.cached_files.delete_one({"_id": key})

    # ------------------------------------------------------------------
    # Per-User Watch & Download History
    # ------------------------------------------------------------------

    def _doc_to_history(self, doc: dict[str, Any]) -> HistoryRecord:
        return HistoryRecord(
            id=str(doc["_id"]),
            user_id=int(doc["user_id"]),
            video_id=str(doc["video_id"]),
            terabox_url=str(doc.get("terabox_url") or ""),
            name=str(doc.get("name") or ""),
            size=int(doc.get("size") or 0),
            size_formatted=str(doc.get("size_formatted") or ""),
            quality=str(doc.get("quality") or "HD"),
            duration=doc.get("duration"),
            thumbnail=doc.get("thumbnail"),
            action=str(doc.get("action") or "watch"),
            updated_at=_ensure_utc(doc.get("updated_at")) or _utc_now(),
        )

    async def record_user_history(
        self,
        *,
        user_id: int,
        video_id: str,
        terabox_url: str,
        name: str,
        size: int,
        size_formatted: str,
        quality: str,
        duration: str | None,
        thumbnail: str | None,
        action: str = "watch",
    ) -> None:
        if user_id <= 0 or not video_id:
            return
        hist_id = f"{user_id}:{video_id}"
        now = _utc_now()
        await self.db.user_history.update_one(
            {"_id": hist_id},
            {
                "$set": {
                    "user_id": user_id,
                    "video_id": video_id,
                    "terabox_url": terabox_url,
                    "name": name,
                    "size": int(size),
                    "size_formatted": size_formatted,
                    "quality": quality or "HD",
                    "duration": duration,
                    "thumbnail": thumbnail,
                    "action": action,
                    "updated_at": now,
                }
            },
            upsert=True,
        )

    async def list_user_history(
        self, user_id: int, page: int = 1, per_page: int = 8
    ) -> tuple[list[HistoryRecord], int]:
        page = max(1, page)
        per_page = max(1, min(30, per_page))
        filt = {"user_id": user_id}
        total = await self.db.user_history.count_documents(filt)
        skip = (page - 1) * per_page
        cursor = (
            self.db.user_history.find(filt)
            .sort([("updated_at", -1)])
            .skip(skip)
            .limit(per_page)
        )
        docs = await cursor.to_list(length=per_page)
        return [self._doc_to_history(d) for d in docs], total

    async def clear_user_history(self, user_id: int) -> int:
        res = await self.db.user_history.delete_many({"user_id": user_id})
        return int(res.deleted_count)

    # ------------------------------------------------------------------
    # Aggregated Statistics
    # ------------------------------------------------------------------

    async def get_stats(self) -> BotStats:
        today = _today_str()
        total_users = await self.db.users.count_documents({})
        active_today = await self.db.users.count_documents(
            {"last_reset_date": today, "daily_count": {"$gt": 0}}
        )
        premium_users = await self.db.users.count_documents({"is_premium": True})
        banned_users = await self.db.users.count_documents({"is_banned": True})
        pending_payments = await self.db.payment_requests.count_documents(
            {"status": "pending"}
        )

        agg = await self.db.users.aggregate(
            [
                {
                    "$group": {
                        "_id": None,
                        "total_downloads": {"$sum": "$total_downloads"},
                        "total_bytes": {"$sum": "$total_bytes"},
                    }
                }
            ]
        )
        agg_list = await agg.to_list(length=1)
        total_downloads = int(agg_list[0]["total_downloads"]) if agg_list else 0
        total_bytes = int(agg_list[0]["total_bytes"]) if agg_list else 0

        total_api_keys = await self.db.api_keys.count_documents({})
        total_saved_videos = await self.db.saved_videos.count_documents({})
        active_key = await self.get_active_api_key()

        return BotStats(
            total_users=total_users,
            active_today=active_today,
            premium_users=premium_users,
            banned_users=banned_users,
            pending_payments=pending_payments,
            total_downloads=total_downloads,
            total_bytes=total_bytes,
            total_api_keys=total_api_keys,
            active_key_label=active_key.label if active_key else None,
            active_key_monthly_requests=(
                active_key.monthly_requests if active_key else 0
            ),
            active_key_credits=(
                active_key.last_credits_remaining if active_key else None
            ),
            total_saved_videos=total_saved_videos,
        )
