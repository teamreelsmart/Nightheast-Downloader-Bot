"""Nightheast API client, URL/code extractor, and response parser."""

from __future__ import annotations

from dataclasses import dataclass
import logging
import re
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlparse

from bot.progress import format_bytes, format_duration

if TYPE_CHECKING:  # pragma: no cover
    from bot.database import Database

logger = logging.getLogger(__name__)

try:
    import aiohttp
except ImportError:  # pragma: no cover - allows offline unit testing without aiohttp
    aiohttp = None

DEFAULT_NIGHTHEAST_API_URL = "https://api.apipanel.in/nightheast"

_UUID_PATTERN = (
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
)
NIGHTHEAST_URL_RE = re.compile(
    rf"https?://(?:www\.)?nightheast\.com/(?:video|v)/({_UUID_PATTERN})(?:[/?#][^\s<>\"']*)?",
    re.IGNORECASE,
)
NIGHTHEAST_UUID_RE = re.compile(rf"\b({_UUID_PATTERN})\b", re.IGNORECASE)
_CODE_KV_RE = re.compile(r"\bcode\s*[:=]\s*([A-Za-z0-9]{2,64})\b", re.IGNORECASE)
_ALNUM_CODE_RE = re.compile(r"^[A-Za-z0-9]{2,64}$")


class NightheastApiError(Exception):
    """Raised when the Nightheast API returns an error or invalid response."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class NightheastFile:
    name: str
    file_path: str
    size: int
    size_formatted: str
    file_type: str
    duration: str | None
    quality: str | None
    normal_dlink: str
    fast_stream_url: dict[str, str]
    subtitle_url: str | None
    thumbnail: str | None
    folder: str
    access_code: str = ""
    download_filename: str = ""
    expires_at: int | None = None
    expires_in: int | None = None


@dataclass(frozen=True)
class NightheastResponse:
    total_files: int
    total_folders: int
    files: list[NightheastFile]
    free_credits_remaining: str | None = None


def normalize_extract_url(api_url: str) -> str:
    """Return the full `/extract` endpoint URL from either a base or full URL."""
    cleaned = (api_url or DEFAULT_NIGHTHEAST_API_URL).strip().rstrip("/")
    if not cleaned:
        cleaned = DEFAULT_NIGHTHEAST_API_URL
    if cleaned.lower().endswith("/extract"):
        return cleaned
    return f"{cleaned}/extract"


def _extract_code_from_url(raw_url: str) -> str:
    try:
        qs = parse_qs(urlparse(raw_url).query)
        vals = qs.get("code") or []
        if vals:
            candidate = vals[0].strip()
            if _ALNUM_CODE_RE.match(candidate):
                return candidate
    except Exception:
        pass
    return ""


def extract_nightheast_input(
    text: str, default_code: str = ""
) -> tuple[str | None, str]:
    """Extract `(canonical_video_url, access_code)` from user text.

    Supports:
    - `https://nightheast.com/video/<UUID>` (or `/v/<UUID>`)
    - bare `<UUID>`
    - access code inline (`<url> CODE`, `<url> | CODE`, `code: CODE`, `code=CODE`,
      or `?code=CODE` query param)
    """
    if not text:
        return None, ""

    video_id: str | None = None
    matched_span: tuple[int, int] | None = None
    url_code = ""

    url_match = NIGHTHEAST_URL_RE.search(text)
    if url_match:
        video_id = url_match.group(1).lower()
        matched_span = url_match.span()
        raw_matched_url = url_match.group(0).rstrip(".,);!?")
        url_code = _extract_code_from_url(raw_matched_url)
    else:
        uuid_match = NIGHTHEAST_UUID_RE.search(text)
        if uuid_match:
            video_id = uuid_match.group(1).lower()
            matched_span = uuid_match.span()

    if not video_id or matched_span is None:
        return None, ""

    canonical_url = f"https://nightheast.com/video/{video_id}"

    # Remove the matched URL/UUID to inspect the remainder for an access code
    remainder = (text[: matched_span[0]] + " " + text[matched_span[1] :]).strip()

    code = ""
    kv_match = _CODE_KV_RE.search(remainder)
    if kv_match:
        code = kv_match.group(1).strip()
    elif url_code:
        code = url_code
    elif "|" in text:
        parts = [p.strip() for p in text.split("|") if p.strip()]
        for part in parts:
            if video_id in part.lower():
                continue
            cleaned_part = part.strip(".,);!? ")
            if _ALNUM_CODE_RE.match(cleaned_part):
                code = cleaned_part
                break
    else:
        cleaned_rem = remainder.strip(" \t\r\n.,);!?|-:")
        if _ALNUM_CODE_RE.match(cleaned_rem):
            code = cleaned_rem

    if not code:
        code = (default_code or "").strip()

    return canonical_url, code


def extract_nightheast_url(text: str) -> str | None:
    """Return the canonical Nightheast URL found in text, if any."""
    url, _ = extract_nightheast_input(text)
    return url


def sort_stream_qualities(
    fast_stream_url: dict[str, str] | None,
) -> list[tuple[str, str]]:
    """Return (quality_label, stream_url) pairs sorted from lowest to highest quality."""
    if not fast_stream_url:
        return []

    valid_items = [
        (str(k).strip(), str(v).strip())
        for k, v in fast_stream_url.items()
        if isinstance(v, str) and v.strip()
    ]

    def _sort_key(item: tuple[str, str]) -> tuple[int, str]:
        digits = "".join(ch for ch in item[0] if ch.isdigit())
        return (int(digits) if digits else 99999, item[0].lower())

    return sorted(valid_items, key=_sort_key)


def pick_lowest_quality_stream(
    fast_stream_url: dict[str, str] | None,
) -> tuple[str, str] | None:
    """Return (quality_label, stream_url) for the lowest available stream quality."""
    items = sort_stream_qualities(fast_stream_url)
    return items[0] if items else None


def _ensure_ts_filename(title: str) -> str:
    """Ensure the download filename carries `.ts` since Nightheast returns MPEG-TS."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", title).strip(". ")
    if not cleaned:
        cleaned = "nightheast_video"
    lower = cleaned.lower()
    if lower.endswith((".ts", ".mp4", ".mkv", ".mov", ".webm", ".m4v")):
        return cleaned
    return f"{cleaned}.ts"


def parse_nightheast_response(
    data: dict[str, Any],
    *,
    access_code: str = "",
) -> NightheastResponse:
    """Parse and validate JSON payload from Nightheast `GET /extract`."""
    if not isinstance(data, dict):
        raise NightheastApiError("Unexpected API response format.")

    if not data.get("ok"):
        detail = data.get("error") or data.get("message") or str(data)
        raise NightheastApiError(f"API error: {detail}")

    title = str(data.get("title") or "nightheast_video").strip() or "nightheast_video"

    raw_size = data.get("size") or 0
    try:
        size_int = max(0, int(raw_size))
    except (TypeError, ValueError):
        size_int = 0
    size_formatted = format_bytes(size_int) if size_int > 0 else "Unknown"

    raw_duration = data.get("duration")
    duration_str: str | None = None
    if isinstance(raw_duration, (int, float)) and raw_duration > 0:
        duration_str = format_duration(int(raw_duration))
    elif isinstance(raw_duration, str) and raw_duration.strip():
        s = raw_duration.strip()
        duration_str = format_duration(int(float(s))) if s.replace(".", "", 1).isdigit() else s

    m3u8_url = str(data.get("m3u8_url") or "").strip()
    download_url = str(data.get("download_url") or "").strip()
    thumbnail_raw = data.get("thumbnail")
    thumbnail = str(thumbnail_raw).strip() if isinstance(thumbnail_raw, str) and thumbnail_raw.strip() else None

    if not m3u8_url and not download_url:
        raise NightheastApiError("No stream or download link returned by API.")

    streams: dict[str, str] = {}
    if m3u8_url:
        streams["HLS"] = m3u8_url

    expires_at_raw = data.get("expires_at")
    expires_in_raw = data.get("expires_in")
    expires_at = int(expires_at_raw) if isinstance(expires_at_raw, (int, float)) else None
    expires_in = int(expires_in_raw) if isinstance(expires_in_raw, (int, float)) else None

    file_item = NightheastFile(
        name=title,
        file_path=f"/{title}",
        size=size_int,
        size_formatted=size_formatted,
        file_type="video",
        duration=duration_str,
        quality="HD",
        normal_dlink=download_url,
        fast_stream_url=streams,
        subtitle_url=None,
        thumbnail=thumbnail,
        folder="root",
        access_code=access_code,
        download_filename=_ensure_ts_filename(title),
        expires_at=expires_at,
        expires_in=expires_in,
    )

    return NightheastResponse(
        total_files=1,
        total_folders=0,
        files=[file_item],
        free_credits_remaining=None,
    )


async def fetch_nightheast_video(
    api_url: str,
    api_token: str,
    video_url: str,
    access_code: str,
    timeout_seconds: int = 60,
) -> NightheastResponse:
    """Call Nightheast `GET /extract?url=...&code=...` and return parsed metadata."""
    if aiohttp is None:
        raise RuntimeError("aiohttp is not installed.")

    cleaned_url = (video_url or "").strip()
    cleaned_code = (access_code or "").strip()
    if not cleaned_url:
        raise NightheastApiError("Missing Nightheast video URL or ID.", status_code=400)
    if not cleaned_code:
        raise NightheastApiError("Missing Nightheast access code.", status_code=400)

    endpoint = normalize_extract_url(api_url)
    params = {"url": cleaned_url, "code": cleaned_code}
    headers = {"Authorization": f"Bearer {api_token.strip()}"}
    timeout = aiohttp.ClientTimeout(total=timeout_seconds)

    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(endpoint, params=params, headers=headers) as resp:
            try:
                data = await resp.json(content_type=None)
            except Exception as exc:
                text = await resp.text()
                raise NightheastApiError(
                    f"HTTP {resp.status} invalid JSON: {text[:200]}",
                    status_code=resp.status,
                ) from exc

            if resp.status >= 400:
                msg = (
                    data.get("error") or data.get("message") or str(data)
                    if isinstance(data, dict)
                    else str(data)
                )
                raise NightheastApiError(f"HTTP {resp.status}: {msg}", status_code=resp.status)

    return parse_nightheast_response(data, access_code=cleaned_code)


def _looks_like_quota_exhausted(msg: str, status_code: int | None = None) -> bool:
    """Return True when the error indicates API token/quota exhaustion (not bad access code)."""
    if status_code in (401, 402, 429):
        return True
    if status_code in (400, 403, 404):
        return False
    low = msg.lower()
    if "access code" in low or "video not found" in low:
        return False
    return any(
        kw in low
        for kw in (
            "401",
            "402",
            "429",
            "invalid api token",
            "credit",
            "quota",
            "rate limit",
            "plan quota",
            "exhausted",
            "insufficient",
        )
    )


async def fetch_nightheast_with_rotation(
    db: Database,
    api_url: str,
    video_url: str,
    access_code: str,
    *,
    auto_rotate: bool = True,
) -> NightheastResponse:
    """Call Nightheast API using the active token, auto-rotating on token/quota errors."""
    active_key = await db.get_active_api_key()
    if active_key is None:
        raise NightheastApiError("No active API token configured.")

    try:
        resp = await fetch_nightheast_video(
            api_url=api_url,
            api_token=active_key.api_key,
            video_url=video_url,
            access_code=access_code,
        )
        await db.record_api_key_usage(
            active_key.id, credits_remaining=resp.free_credits_remaining
        )
        return resp
    except NightheastApiError as exc:
        await db.record_api_key_usage(active_key.id)
        if auto_rotate and _looks_like_quota_exhausted(str(exc), exc.status_code):
            next_key = await db.find_next_available_api_key(active_key.id)
            if next_key is not None:
                await db.set_active_api_key(next_key.id)
                logger.info(
                    "Auto-rotated Nightheast API token %s -> %s after error: %s",
                    active_key.label,
                    next_key.label,
                    exc,
                )
                resp = await fetch_nightheast_video(
                    api_url=api_url,
                    api_token=next_key.api_key,
                    video_url=video_url,
                    access_code=access_code,
                )
                await db.record_api_key_usage(
                    next_key.id, credits_remaining=resp.free_credits_remaining
                )
                return resp
        raise
