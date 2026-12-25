"""High-speed async file downloader (aria2c, parallel HTTP Range, & HLS) with progress."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import logging
import os
from pathlib import Path
import re
import shutil
import time
from urllib.parse import urljoin

try:
    import aiohttp
except ImportError:  # pragma: no cover
    aiohttp = None

logger = logging.getLogger(__name__)

CHUNK_SIZE = 512 * 1024  # 512 KB
DEFAULT_PARALLEL_CONNECTIONS = 16
HLS_PARALLEL_SEGMENTS = 12
MIN_PARALLEL_SIZE_BYTES = 2 * 1024 * 1024  # 2 MB
RANGE_SEGMENT_SIZE = 4 * 1024 * 1024  # 4 MB work-stealing segments

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "*/*",
    "Connection": "keep-alive",
}

ProgressCallback = Callable[[int, int], Awaitable[None]]

_ARIA2_PROGRESS_RE = re.compile(
    r"([0-9]+(?:\.[0-9]+)?)\s*(GiB|MiB|KiB|B)/([0-9]+(?:\.[0-9]+)?)\s*(GiB|MiB|KiB|B)",
    re.IGNORECASE,
)
_UNIT_MULTIPLIERS = {
    "b": 1,
    "kib": 1024,
    "mib": 1024 * 1024,
    "gib": 1024 * 1024 * 1024,
}


class DownloadError(Exception):
    """Raised when downloading a file fails."""


class SlowDownloadError(DownloadError):
    """Raised when sustained download speed falls below `min_speed_bps`."""


def sanitize_filename(name: str, fallback: str = "nightheast_file") -> str:
    """Strip unsafe path characters while preserving extension."""
    cleaned = Path(name).name.strip()
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", cleaned)
    cleaned = cleaned.strip(". ")
    if not cleaned:
        return fallback
    if len(cleaned) > 180:
        stem = Path(cleaned).stem[:150]
        suffix = Path(cleaned).suffix[:25]
        cleaned = f"{stem}{suffix}"
    return cleaned


def parse_aria2_progress(line: str) -> tuple[int, int] | None:
    """Extract `(downloaded_bytes, total_bytes)` from an aria2c readout/summary line."""
    match = _ARIA2_PROGRESS_RE.search(line)
    if not match:
        return None
    done_val, done_unit, total_val, total_unit = match.groups()
    done_bytes = int(float(done_val) * _UNIT_MULTIPLIERS[done_unit.lower()])
    total_bytes = int(float(total_val) * _UNIT_MULTIPLIERS[total_unit.lower()])
    return done_bytes, total_bytes


def _check_speed_guard(
    *,
    started_at: float,
    downloaded: int,
    total: int,
    min_speed_bps: int,
    grace_seconds: float,
) -> None:
    """Abort if sustained speed after grace window is too low and plenty remains."""
    if min_speed_bps <= 0 or downloaded <= 0:
        return
    elapsed = time.monotonic() - started_at
    if elapsed < grace_seconds:
        return
    if total > 0 and (total - downloaded) < 5 * 1024 * 1024:
        return
    avg_speed = downloaded / max(0.001, elapsed)
    if avg_speed < min_speed_bps:
        raise SlowDownloadError(
            f"Speed too slow ({int(avg_speed / 1024)} KB/s < {int(min_speed_bps / 1024)} KB/s)"
        )


def _pwrite_all(fd: int, data: bytes, offset: int) -> None:
    """Write all bytes at exact file offset using POSIX pwrite."""
    view = memoryview(data)
    written = 0
    while written < len(view):
        n = os.pwrite(fd, view[written:], offset + written)
        if n <= 0:
            raise OSError("Short pwrite to disk.")
        written += n


async def _download_with_aria2(
    url: str,
    dest_dir: Path,
    temp_name: str,
    expected_size: int,
    progress_cb: ProgressCallback | None,
    timeout_seconds: int,
    connections: int,
    min_speed_bps: int,
    speed_grace_seconds: float,
) -> bool:
    """Download using multi-connection `aria2c`; return False if unavailable/unusable."""
    aria2_bin = shutil.which("aria2c")
    if not aria2_bin:
        return False

    temp_path = dest_dir / temp_name
    control_path = dest_dir / f"{temp_name}.aria2"
    conns = max(1, min(16, connections))

    cmd = [
        aria2_bin,
        f"--max-connection-per-server={conns}",
        f"--split={conns}",
        "--min-split-size=1M",
        "--file-allocation=none",
        "--max-tries=5",
        "--retry-wait=2",
        "--connect-timeout=15",
        "--timeout=60",
        "--allow-overwrite=true",
        "--auto-file-renaming=false",
        "--summary-interval=1",
        "--human-readable=false",
        "--console-log-level=notice",
        f"--user-agent={DEFAULT_HEADERS['User-Agent']}",
        "--header=Accept: */*",
        f"--dir={dest_dir}",
        f"--out={temp_name}",
        url,
    ]

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )

    started_at = time.monotonic()
    last_done = 0
    last_total = expected_size
    buf = ""

    try:
        assert proc.stdout is not None
        while True:
            remaining_timeout = timeout_seconds - (time.monotonic() - started_at)
            if remaining_timeout <= 0:
                raise TimeoutError("aria2c download timed out.")

            chunk = await asyncio.wait_for(
                proc.stdout.read(4096),
                timeout=min(remaining_timeout, 120.0),
            )
            if not chunk:
                break

            buf += chunk.decode("utf-8", errors="ignore")
            parts = re.split(r"[\r\n]+", buf)
            buf = parts.pop()

            for line in parts:
                parsed = parse_aria2_progress(line)
                if parsed is None:
                    continue
                done, total = parsed
                last_done = max(last_done, done)
                if total > 0:
                    last_total = total
                _check_speed_guard(
                    started_at=started_at,
                    downloaded=last_done,
                    total=last_total,
                    min_speed_bps=min_speed_bps,
                    grace_seconds=speed_grace_seconds,
                )
                if progress_cb is not None:
                    await progress_cb(last_done, last_total)

        rc = await asyncio.wait_for(proc.wait(), timeout=30)
        if rc != 0 or not temp_path.exists() or temp_path.stat().st_size <= 0:
            raise DownloadError(f"aria2c exited with code {rc}")

        final_size = temp_path.stat().st_size
        if progress_cb is not None:
            await progress_cb(final_size, last_total or final_size)
        return True
    except SlowDownloadError:
        proc.kill()
        await proc.wait()
        temp_path.unlink(missing_ok=True)
        control_path.unlink(missing_ok=True)
        raise
    except Exception as exc:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        temp_path.unlink(missing_ok=True)
        control_path.unlink(missing_ok=True)
        logger.warning("aria2c failed, falling back to aiohttp: %s", exc)
        return False
    finally:
        control_path.unlink(missing_ok=True)


async def _probe_url(
    session: aiohttp.ClientSession, url: str
) -> tuple[str, int, bool]:
    """Return `(final_url, content_length, supports_byte_ranges)`."""
    final_url = url
    total = 0
    supports_ranges = False

    try:
        async with session.head(url, allow_redirects=True) as resp:
            final_url = str(resp.url)
            if resp.status < 400:
                total = int(resp.content_length or 0)
                accept_ranges = resp.headers.get("Accept-Ranges", "").lower()
                supports_ranges = "bytes" in accept_ranges
                if total > 0 and supports_ranges:
                    return final_url, total, True
    except Exception:
        pass

    try:
        async with session.get(
            final_url,
            headers={"Range": "bytes=0-0"},
            allow_redirects=True,
        ) as resp:
            final_url = str(resp.url)
            if resp.status == 206:
                supports_ranges = True
                cr = resp.headers.get("Content-Range", "")
                if "/" in cr:
                    tail = cr.rsplit("/", maxsplit=1)[-1].strip()
                    if tail.isdigit():
                        total = int(tail)
            elif resp.status < 400:
                total = int(resp.content_length or total or 0)
                accept_ranges = resp.headers.get("Accept-Ranges", "").lower()
                supports_ranges = "bytes" in accept_ranges
    except Exception:
        pass

    return final_url, total, supports_ranges


async def _download_single_stream(
    session: aiohttp.ClientSession,
    url: str,
    temp_path: Path,
    expected_size: int,
    progress_cb: ProgressCallback | None,
    min_speed_bps: int,
    speed_grace_seconds: float,
) -> int:
    """Stream remote URL over a single HTTP connection."""
    downloaded = 0
    started_at = time.monotonic()

    async with session.get(url, allow_redirects=True) as resp:
        if resp.status >= 400:
            raise DownloadError(f"Download failed with HTTP {resp.status}")

        total = resp.content_length or expected_size or 0
        with temp_path.open("wb") as fp:
            async for chunk in resp.content.iter_chunked(CHUNK_SIZE):
                if not chunk:
                    continue
                fp.write(chunk)
                downloaded += len(chunk)
                _check_speed_guard(
                    started_at=started_at,
                    downloaded=downloaded,
                    total=total,
                    min_speed_bps=min_speed_bps,
                    grace_seconds=speed_grace_seconds,
                )
                if progress_cb is not None:
                    await progress_cb(downloaded, total)

        if progress_cb is not None:
            await progress_cb(downloaded, total or downloaded)
    return downloaded


async def _download_parallel_ranges(
    session: aiohttp.ClientSession,
    url: str,
    temp_path: Path,
    total_size: int,
    connections: int,
    progress_cb: ProgressCallback | None,
    min_speed_bps: int,
    speed_grace_seconds: float,
) -> int:
    """Download `total_size` bytes concurrently using HTTP Range work-stealing."""
    with temp_path.open("wb") as fp:
        fp.truncate(total_size)

    queue: asyncio.Queue[tuple[int, int]] = asyncio.Queue()
    for start in range(0, total_size, RANGE_SEGMENT_SIZE):
        end = min(total_size - 1, start + RANGE_SEGMENT_SIZE - 1)
        queue.put_nowait((start, end))

    worker_count = max(1, min(connections, queue.qsize()))
    downloaded = 0
    started_at = time.monotonic()
    has_pwrite = hasattr(os, "pwrite")
    write_lock = asyncio.Lock() if not has_pwrite else None

    fd = os.open(str(temp_path), os.O_RDWR)
    try:

        async def _write_at(data: bytes, offset: int) -> None:
            if has_pwrite:
                _pwrite_all(fd, data, offset)
            else:
                assert write_lock is not None
                async with write_lock:
                    os.lseek(fd, offset, os.SEEK_SET)
                    os.write(fd, data)

        async def _worker() -> None:
            nonlocal downloaded
            while True:
                try:
                    start, end = queue.get_nowait()
                except asyncio.QueueEmpty:
                    return

                try:
                    expected_len = end - start + 1
                    seg_done = 0
                    for attempt in range(4):
                        cur_start = start + seg_done
                        if cur_start > end:
                            break
                        try:
                            headers = {"Range": f"bytes={cur_start}-{end}"}
                            async with session.get(
                                url, headers=headers, allow_redirects=True
                            ) as resp:
                                if resp.status not in (200, 206):
                                    raise DownloadError(
                                        f"Range request failed with HTTP {resp.status}"
                                    )
                                if resp.status == 200 and cur_start > 0:
                                    raise DownloadError(
                                        "Server ignored Range header (returned HTTP 200)."
                                    )

                                offset = cur_start
                                async for chunk in resp.content.iter_chunked(CHUNK_SIZE):
                                    if not chunk:
                                        continue
                                    remaining = (end - offset) + 1
                                    if remaining <= 0:
                                        break
                                    piece = chunk[:remaining]
                                    await _write_at(piece, offset)
                                    piece_len = len(piece)
                                    offset += piece_len
                                    seg_done += piece_len
                                    downloaded += piece_len
                                    _check_speed_guard(
                                        started_at=started_at,
                                        downloaded=downloaded,
                                        total=total_size,
                                        min_speed_bps=min_speed_bps,
                                        grace_seconds=speed_grace_seconds,
                                    )
                                    if progress_cb is not None:
                                        await progress_cb(downloaded, total_size)

                            if seg_done >= expected_len:
                                break
                        except SlowDownloadError:
                            raise
                        except Exception as exc:
                            if attempt >= 3:
                                raise DownloadError(
                                    f"Segment {start}-{end} failed: {exc}"
                                ) from exc
                            await asyncio.sleep(0.5 * (attempt + 1))

                    if seg_done < expected_len:
                        raise DownloadError(
                            f"Incomplete segment {start}-{end} ({seg_done}/{expected_len} bytes)"
                        )
                finally:
                    queue.task_done()

        tasks = [asyncio.create_task(_worker()) for _ in range(worker_count)]
        try:
            await asyncio.gather(*tasks)
        except BaseException:
            for t in tasks:
                if not t.done():
                    t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
    finally:
        os.close(fd)

    if progress_cb is not None:
        await progress_cb(downloaded, total_size)
    return downloaded


async def download_file(
    url: str,
    dest_dir: Path,
    filename: str,
    expected_size: int = 0,
    progress_cb: ProgressCallback | None = None,
    timeout_seconds: int = 3600,
    connections: int = DEFAULT_PARALLEL_CONNECTIONS,
    min_speed_bps: int = 0,
    speed_grace_seconds: float = 18.0,
    allow_aria2: bool = True,
) -> Path:
    """Download a remote file using aria2c, parallel HTTP ranges, or single stream."""
    if aiohttp is None:
        raise RuntimeError("aiohttp is not installed.")

    dest_dir.mkdir(parents=True, exist_ok=True)
    safe_name = sanitize_filename(filename)
    dest_path = dest_dir / safe_name
    temp_name = f"{safe_name}.part"
    temp_path = dest_dir / temp_name

    try:
        used_aria2 = False
        if allow_aria2:
            used_aria2 = await _download_with_aria2(
                url=url,
                dest_dir=dest_dir,
                temp_name=temp_name,
                expected_size=expected_size,
                progress_cb=progress_cb,
                timeout_seconds=timeout_seconds,
                connections=connections,
                min_speed_bps=min_speed_bps,
                speed_grace_seconds=speed_grace_seconds,
            )
        if used_aria2:
            downloaded = temp_path.stat().st_size
            if downloaded <= 0:
                raise DownloadError("Downloaded file is empty (0 bytes).")
            temp_path.replace(dest_path)
            return dest_path

        timeout = aiohttp.ClientTimeout(total=timeout_seconds, sock_read=120)
        connector = aiohttp.TCPConnector(limit=max(32, connections + 8), ttl_dns_cache=300)
        async with aiohttp.ClientSession(
            timeout=timeout, headers=DEFAULT_HEADERS, connector=connector
        ) as session:
            if connections > 1:
                final_url, probed_total, supports_ranges = await _probe_url(session, url)
                total_size = probed_total or expected_size
            else:
                final_url, total_size, supports_ranges = url, expected_size, False

            if (
                supports_ranges
                and total_size >= MIN_PARALLEL_SIZE_BYTES
                and connections > 1
            ):
                downloaded = await _download_parallel_ranges(
                    session=session,
                    url=final_url,
                    temp_path=temp_path,
                    total_size=total_size,
                    connections=connections,
                    progress_cb=progress_cb,
                    min_speed_bps=min_speed_bps,
                    speed_grace_seconds=speed_grace_seconds,
                )
            else:
                downloaded = await _download_single_stream(
                    session=session,
                    url=final_url,
                    temp_path=temp_path,
                    expected_size=expected_size,
                    progress_cb=progress_cb,
                    min_speed_bps=min_speed_bps,
                    speed_grace_seconds=speed_grace_seconds,
                )
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise

    if downloaded <= 0 or not temp_path.exists():
        temp_path.unlink(missing_ok=True)
        raise DownloadError("Downloaded file is empty (0 bytes).")

    temp_path.replace(dest_path)
    return dest_path


def _parse_hls_playlist(
    playlist_text: str, base_url: str
) -> tuple[str | None, list[str], bool]:
    """Return `(best_variant_url, segment_urls, needs_ffmpeg_direct)`."""
    lines = [ln.strip() for ln in playlist_text.splitlines() if ln.strip()]
    best_bw = -1
    best_variant: str | None = None
    segments: list[str] = []
    needs_ffmpeg_direct = False

    idx = 0
    while idx < len(lines):
        line = lines[idx]
        if line.startswith("#EXT-X-KEY") or line.startswith("#EXT-X-MAP"):
            needs_ffmpeg_direct = True
        elif line.startswith("#EXT-X-STREAM-INF"):
            bw_match = re.search(r"BANDWIDTH=(\d+)", line)
            bw = int(bw_match.group(1)) if bw_match else 0
            if idx + 1 < len(lines) and not lines[idx + 1].startswith("#"):
                candidate = urljoin(base_url, lines[idx + 1])
                if bw >= best_bw:
                    best_bw = bw
                    best_variant = candidate
                idx += 1
        elif not line.startswith("#"):
            segments.append(urljoin(base_url, line))
        idx += 1

    return best_variant, segments, needs_ffmpeg_direct


async def _ffmpeg_download_hls(m3u8_url: str, out_mp4: Path, timeout_seconds: int) -> None:
    """Fallback direct HLS download via ffmpeg."""
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-y",
        "-user_agent",
        DEFAULT_HEADERS["User-Agent"],
        "-i",
        m3u8_url,
        "-c",
        "copy",
        "-movflags",
        "+faststart",
        str(out_mp4),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout_seconds)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise DownloadError("HLS download via ffmpeg timed out.")
    if proc.returncode != 0 or not out_mp4.exists() or out_mp4.stat().st_size <= 0:
        err = stderr.decode("utf-8", errors="ignore")[-200:]
        raise DownloadError(f"HLS ffmpeg failed: {err}")


async def download_hls_video(
    m3u8_url: str,
    dest_dir: Path,
    filename: str,
    expected_size: int = 0,
    progress_cb: ProgressCallback | None = None,
    timeout_seconds: int = 3600,
    connections: int = HLS_PARALLEL_SEGMENTS,
) -> Path:
    """Download an HLS `.m3u8` stream using parallel `.ts` fetches + fast MP4 remux."""
    if aiohttp is None:
        raise RuntimeError("aiohttp is not installed.")

    dest_dir.mkdir(parents=True, exist_ok=True)
    stem = Path(sanitize_filename(filename)).stem or "nightheast_video"
    out_mp4 = dest_dir / f"{stem}.mp4"
    seg_dir = dest_dir / "_hls_segs"
    seg_dir.mkdir(parents=True, exist_ok=True)

    timeout = aiohttp.ClientTimeout(total=timeout_seconds, sock_read=60)
    connector = aiohttp.TCPConnector(limit=max(24, connections + 4), ttl_dns_cache=300)

    try:
        async with aiohttp.ClientSession(
            timeout=timeout, headers=DEFAULT_HEADERS, connector=connector
        ) as session:
            cur_url = m3u8_url
            segments: list[str] = []
            needs_ffmpeg_direct = False

            for _ in range(3):
                async with session.get(cur_url, allow_redirects=True) as resp:
                    if resp.status >= 400:
                        raise DownloadError(f"HLS playlist failed with HTTP {resp.status}")
                    cur_url = str(resp.url)
                    text = await resp.text(errors="ignore")
                best_variant, segments, needs_ffmpeg_direct = _parse_hls_playlist(
                    text, cur_url
                )
                if segments or needs_ffmpeg_direct or not best_variant:
                    break
                cur_url = best_variant

            if needs_ffmpeg_direct or not segments:
                await _ffmpeg_download_hls(cur_url, out_mp4, timeout_seconds)
                if progress_cb is not None:
                    size = out_mp4.stat().st_size
                    await progress_cb(size, size)
                return out_mp4

            queue: asyncio.Queue[tuple[int, str]] = asyncio.Queue()
            for idx, seg_url in enumerate(segments):
                queue.put_nowait((idx, seg_url))

            total_segs = len(segments)
            completed_segs = 0
            downloaded_bytes = 0
            seg_paths: list[Path | None] = [None] * total_segs

            async def _seg_worker() -> None:
                nonlocal completed_segs, downloaded_bytes
                while True:
                    try:
                        idx, seg_url = queue.get_nowait()
                    except asyncio.QueueEmpty:
                        return
                    try:
                        seg_path = seg_dir / f"seg_{idx:06d}.ts"
                        for attempt in range(4):
                            try:
                                async with session.get(
                                    seg_url, allow_redirects=True
                                ) as resp:
                                    if resp.status >= 400:
                                        raise DownloadError(
                                            f"Segment HTTP {resp.status}"
                                        )
                                    data = await resp.read()
                                    if not data:
                                        raise DownloadError("Empty HLS segment")
                                    seg_path.write_bytes(data)
                                    seg_paths[idx] = seg_path
                                    downloaded_bytes += len(data)
                                    completed_segs += 1
                                    if progress_cb is not None:
                                        est_total = (
                                            expected_size
                                            if expected_size > downloaded_bytes
                                            else int(
                                                downloaded_bytes
                                                * (total_segs / max(1, completed_segs))
                                            )
                                        )
                                        await progress_cb(downloaded_bytes, est_total)
                                    break
                            except Exception as exc:
                                if attempt >= 3:
                                    raise DownloadError(
                                        f"HLS segment {idx} failed: {exc}"
                                    ) from exc
                                await asyncio.sleep(0.4 * (attempt + 1))
                    finally:
                        queue.task_done()

            workers = [
                asyncio.create_task(_seg_worker())
                for _ in range(max(1, min(connections, total_segs)))
            ]
            try:
                await asyncio.gather(*workers)
            except BaseException:
                for w in workers:
                    if not w.done():
                        w.cancel()
                await asyncio.gather(*workers, return_exceptions=True)
                raise

        concat_list = seg_dir / "concat.txt"
        lines = []
        for p in seg_paths:
            if p is None or not p.exists():
                raise DownloadError("Missing HLS segment during remux.")
            escaped = str(p).replace("'", "'\\''")
            lines.append(f"file '{escaped}'")
        concat_list.write_text("\n".join(lines) + "\n", encoding="utf-8")

        tmp_mp4 = dest_dir / f"{stem}_hls.part.mp4"
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_list),
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            str(tmp_mp4),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, stderr = await asyncio.wait_for(proc.communicate(), timeout=600)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise DownloadError("HLS remux timed out.")

        if proc.returncode != 0 or not tmp_mp4.exists() or tmp_mp4.stat().st_size <= 0:
            err = stderr.decode("utf-8", errors="ignore")[-200:]
            raise DownloadError(f"HLS remux failed: {err}")

        tmp_mp4.replace(out_mp4)
        if progress_cb is not None:
            final_size = out_mp4.stat().st_size
            await progress_cb(final_size, final_size)
        return out_mp4
    finally:
        shutil.rmtree(seg_dir, ignore_errors=True)


async def download_thumbnail(
    url: str,
    dest_path: Path,
    timeout_seconds: int = 20,
) -> Path | None:
    """Download a thumbnail image; return None instead of raising on minor errors."""
    data = await fetch_bytes(url, timeout_seconds=timeout_seconds)
    if not data:
        return None
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    dest_path.write_bytes(data)
    return dest_path


async def fetch_bytes(
    url: str,
    timeout_seconds: int = 20,
    max_bytes: int = 5 * 1024 * 1024,
) -> bytes | None:
    """Fetch small binary assets (like thumbnails) into memory."""
    if aiohttp is None or not url:
        return None
    timeout = aiohttp.ClientTimeout(total=timeout_seconds)
    try:
        async with aiohttp.ClientSession(
            timeout=timeout, headers=DEFAULT_HEADERS
        ) as session:
            async with session.get(url, allow_redirects=True) as resp:
                if resp.status >= 400:
                    return None
                if resp.content_length and resp.content_length > max_bytes:
                    return None
                data = await resp.read()
                if not data or len(data) > max_bytes:
                    return None
                return data
    except Exception:
        return None
