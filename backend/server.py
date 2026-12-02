from __future__ import annotations

import argparse
import asyncio
import io
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any

# Guard against pythonw.exe (windowless mode) where sys.stdout / sys.stderr are None
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

import numpy as np
import yt_dlp
from aiohttp import web

from .config import (
    CACHE_DIR,
    CACHE_MAX_AGE_HOURS,
    DEFAULT_HOST,
    DEFAULT_PORT,
    MAX_CACHED_VIDEOS,
    MAX_PLAYLIST_ITEMS,
    WEB_DIR,
    is_forbidden_path,
    load_settings,
    save_settings,
)
from .exporter import export_single_track, export_tracks, prepare_square_cover, sanitize_filename
from .metadata import (
    canonical_playlist_url,
    canonical_yt_url,
    clean_channel_name,
    clean_playlist_title,
    clean_track_title,
    extract_metadata_and_initial_chapters,
    extract_playlist_id,
    extract_video_id,
    is_pure_playlist_url,
    is_radio_mix_playlist,
    parse_timestamps_from_text,
)
from .ocr_cards import carry_over_ocr_info, cleanup_orphan_ocr_temp, save_stream_cache, scan_segments_screen_cards
from .ytdl_opts import base_ydl_opts
from .segmenter import (
    analyze_audio_file,
    build_visual_timeline,
    compute_segments_from_analysis,
)

JOBS: dict[str, dict[str, Any]] = {}
VIDEO_ACTIVE_JOB: dict[str, str] = {}
PLAYLIST_ACTIVE_JOB: dict[str, str] = {}


@web.middleware
async def cors_middleware(request: web.Request, handler):
    if request.method == "OPTIONS":
        resp = web.Response(status=204)
    else:
        try:
            resp = await handler(request)
        except web.HTTPException as ex:
            resp = ex
        except Exception as exc:
            resp = web.json_response({"ok": False, "error": str(exc)}, status=500)

    origin = request.headers.get("Origin", "*")
    resp.headers["Access-Control-Allow-Origin"] = origin if origin else "*"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
    resp.headers["Access-Control-Allow-Private-Network"] = "true"
    return resp


def _video_cache_dir(video_id: str) -> Path:
    safe_id = sanitize_filename(video_id, max_len=32)
    return CACHE_DIR / safe_id


def _find_cached_audio(vdir: Path) -> Path | None:
    if not vdir.exists():
        return None
    for p in vdir.glob("source.*"):
        if p.suffix.lower() not in (".part", ".ytdl", ".json", ".npz", ".jpg"):
            if p.stat().st_size > 1024:
                return p
    return None


def _load_video_state(video_id: str) -> dict[str, Any] | None:
    st_file = _video_cache_dir(video_id) / "state.json"
    if not st_file.exists():
        return None
    try:
        data = json.loads(st_file.read_text(encoding="utf-8"))
        vdir = _video_cache_dir(video_id)
        data["has_cached_audio"] = _find_cached_audio(vdir) is not None
        data["has_ai_analysis"] = (vdir / "analysis.npz").exists()
        return data
    except Exception:
        return None


def _save_video_state(video_id: str, state: dict[str, Any]) -> None:
    vdir = _video_cache_dir(video_id)
    vdir.mkdir(parents=True, exist_ok=True)
    state["updated_at"] = time.time()
    (vdir / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    _prune_old_caches()


def _prune_old_caches() -> None:
    cleanup_orphan_ocr_temp()
    if not CACHE_DIR.exists():
        return
    now = time.time()
    max_age_sec = CACHE_MAX_AGE_HOURS * 3600.0
    dirs = [d for d in CACHE_DIR.iterdir() if d.is_dir()]
    kept: list[Path] = []
    for d in dirs:
        try:
            # Never touch active scratch directories (_ocr_tmp_*, _pl_tmp_*) unless stale > 2h
            if d.name.startswith("_"):
                if d.name.startswith("_pl_tmp_") and now - d.stat().st_mtime > 7200.0:
                    shutil.rmtree(d, ignore_errors=True)
                continue
            if now - d.stat().st_mtime > max_age_sec:
                shutil.rmtree(d, ignore_errors=True)
            else:
                kept.append(d)
        except Exception:
            continue
    if len(kept) <= MAX_CACHED_VIDEOS:
        return
    kept.sort(key=lambda d: d.stat().st_mtime, reverse=True)
    for old_dir in kept[MAX_CACHED_VIDEOS:]:
        shutil.rmtree(old_dir, ignore_errors=True)


def _calc_cache_size_mb() -> float:
    if not CACHE_DIR.exists():
        return 0.0
    total = 0
    for p in CACHE_DIR.rglob("*"):
        if p.is_file():
            try:
                total += p.stat().st_size
            except Exception:
                pass
    return round(total / 1048576.0, 1)


def _download_or_reuse_youtube(
    url: str,
    clean_titles: bool,
    progress_cb,
) -> tuple[str, Path, dict[str, Any], Path | None]:
    vid_hint = extract_video_id(url)
    if vid_hint:
        vdir = _video_cache_dir(vid_hint)
        cached_audio = _find_cached_audio(vdir)
        info_file = vdir / "info.json"
        if cached_audio and info_file.exists():
            progress_cb("cache", 100.0, "已命中本機快取音軌，免重新下載")
            info = json.loads(info_file.read_text(encoding="utf-8"))
            meta = extract_metadata_and_initial_chapters(info, clean_titles=clean_titles)
            cover = prepare_square_cover(meta.get("thumbnail"), vdir / "cover.jpg")
            return vid_hint, cached_audio, meta, cover

    progress_cb("metadata", 5.0, "正在讀取 YouTube 影片資訊...")
    temp_id = vid_hint or f"tmp_{uuid.uuid4().hex[:8]}"
    vdir = _video_cache_dir(temp_id)
    vdir.mkdir(parents=True, exist_ok=True)

    def ydl_hook(d: dict[str, Any]):
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            downloaded = d.get("downloaded_bytes") or 0
            pct = (downloaded / total * 100.0) if total > 0 else 25.0
            speed = d.get("speed") or 0
            spd_str = f" ({speed / 1048576:.1f} MB/s)" if speed else ""
            progress_cb("downloading", round(pct, 1), f"下載原生音軌中 {pct:.0f}%{spd_str}...")
        elif d.get("status") == "finished":
            progress_cb("downloaded", 100.0, "音軌下載完成，準備處理...")

    ydl_opts: dict[str, Any] = {
        **base_ydl_opts(),
        "format": "bestaudio/best",
        "noprogress": True,
        "outtmpl": str(vdir / "source.%(ext)s"),
        "progress_hooks": [ydl_hook],
    }

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(canonical_yt_url(url), download=True)

    real_vid = info.get("id") or temp_id
    real_vdir = _video_cache_dir(real_vid)
    if real_vdir != vdir:
        if real_vdir.exists():
            shutil.rmtree(real_vdir, ignore_errors=True)
        vdir.rename(real_vdir)
        vdir = real_vdir

    # Keep the stream URLs from this one extractor call so OCR scans need no second YouTube lookup
    try:
        save_stream_cache(vdir, info)
    except Exception:
        pass

    # Save stripped info.json for instant reuse
    slim_info = {
        k: info.get(k)
        for k in ("id", "title", "artist", "album", "channel", "uploader", "duration", "upload_date", "thumbnail", "description", "chapters", "webpage_url")
    }
    (vdir / "info.json").write_text(json.dumps(slim_info, ensure_ascii=False, indent=2), encoding="utf-8")

    audio_path = _find_cached_audio(vdir)
    if not audio_path:
        raise RuntimeError("搵唔到下載後嘅音軌檔案")

    meta = extract_metadata_and_initial_chapters(slim_info, clean_titles=clean_titles)
    cover = prepare_square_cover(meta.get("thumbnail"), vdir / "cover.jpg")
    return real_vid, audio_path, meta, cover


def _resolve_target_folder(base_output_dir: str, album_title: str, enabled_count: int, subfolder_for_multi: bool) -> Path:
    blocked, reason = is_forbidden_path(base_output_dir)
    if blocked:
        raise ValueError(reason)
    out = Path(base_output_dir).expanduser().resolve()
    if subfolder_for_multi and enabled_count > 1 and album_title:
        out = out / sanitize_filename(album_title, max_len=80)
    return out


def _run_one_click_pipeline(job_id: str, payload: dict[str, Any]) -> None:
    job = JOBS[job_id]
    settings = load_settings()

    url = str(payload.get("url") or "").strip()
    quality = str(payload.get("quality") or settings.get("quality", "320k"))
    split_mode = str(payload.get("split_mode") or settings.get("split_mode", "auto"))
    base_output_dir = str(payload.get("output_dir") or settings.get("output_dir"))
    subfolder_for_multi = bool(payload.get("subfolder_for_multi", settings.get("subfolder_for_multi", True)))
    ocr_screen_cards = bool(payload.get("ocr_screen_cards", settings.get("ocr_screen_cards", True)))
    fade_edges = bool(payload.get("fade_edges", settings.get("fade_edges", True)))
    clean_titles = bool(payload.get("clean_titles", settings.get("clean_titles", True)))
    split_params = dict(settings.get("split_params", {}))
    if isinstance(payload.get("split_params"), dict):
        split_params.update(payload["split_params"])

    def update(stage: str, pct: float, msg: str):
        job["stage"] = stage
        job["progress"] = round(float(pct), 1)
        job["message"] = msg

    try:
        vid, audio_path, meta, cover_jpg = _download_or_reuse_youtube(url, clean_titles, update)
        job["video_id"] = vid
        VIDEO_ACTIVE_JOB[vid] = job_id
        vdir = _video_cache_dir(vid)
        prev_state = _load_video_state(vid) or {}

        duration = float(meta.get("duration") or 0.0)
        timeline: list[dict[str, Any]] = prev_state.get("timeline") or []
        ocr_analysis: dict[str, Any] | None = None
        used_strategy = "single"

        if split_mode == "single":
            segments = [{
                "start": 0.0,
                "end": round(duration, 1),
                "title": meta["title"],
                "artist": meta["artist"],
                "enabled": True,
                "kind": "song",
                "source": "single",
            }]
            used_strategy = "single"
        elif split_mode == "auto" and meta.get("has_chapters") and len(meta["segments"]) >= 2:
            segments = meta["segments"]
            used_strategy = meta.get("chapters_source") or "chapters"
            # Still generate AI timeline in background if requested later; skip now for maximum speed!
        else:
            # Run YAMNet CPU singing/music vs speech/ranking segmentation
            update("analyzing", 5.0, "正在用 CPU 聲音模型分辨唱歌與講嘢／排行榜...")
            analysis = analyze_audio_file(
                audio_path,
                vdir / "analysis.npz",
                duration,
                progress_cb=lambda p, m: update("analyzing", p, m),
            )
            timeline = build_visual_timeline(analysis)
            segments = compute_segments_from_analysis(
                analysis,
                duration,
                default_artist=meta["artist"],
                base_title=meta["title"],
                params=split_params,
            )
            used_strategy = "ai"
            ocr_analysis = analysis

        enabled_count = sum(1 for s in segments if s.get("enabled", True))
        raw_t_low = str(meta.get("raw_title") or "").lower()
        should_auto_ocr = (
            ocr_screen_cards
            and used_strategy == "ai"
            and (enabled_count >= 2 or "崇拜" in raw_t_low or "chill club" in raw_t_low or "live" in raw_t_low)
        )
        if should_auto_ocr:
            update("ocr", 10.0, "正在從影片畫面辨識歌名、曲詞與版權資訊...")
            scan_segments_screen_cards(
                youtube_url=meta["url"],
                segments=segments,
                channel_name=meta.get("artist") or "",
                progress_cb=lambda p, m: update("ocr", p, m),
                analysis=ocr_analysis,
                cache_dir=vdir,
                video_id=vid,
                video_title=str(meta.get("raw_title") or meta.get("title") or ""),
            )

        target_dir = _resolve_target_folder(base_output_dir, meta.get("album") or meta["title"], enabled_count, subfolder_for_multi)

        update("exporting", 10.0, f"正在輸出 {enabled_count} 首 MP3 ({quality})...")
        exported_files = export_tracks(
            source_audio=audio_path,
            output_dir=target_dir,
            segments=segments,
            meta=meta,
            quality=quality,
            fade_edges=fade_edges,
            cover_jpg=cover_jpg,
            previous_files=prev_state.get("exported_files"),
            replace_previous=True,
            progress_cb=lambda done, tot, m: update("exporting", done / tot * 100.0, m),
        )

        state = {
            "video_id": vid,
            "meta": meta,
            "segments": segments,
            "timeline": timeline,
            "used_strategy": used_strategy,
            "quality": quality,
            "split_mode": split_mode,
            "split_params": split_params,
            "fade_edges": fade_edges,
            "subfolder_for_multi": subfolder_for_multi,
            "base_output_dir": base_output_dir,
            "actual_output_dir": str(target_dir),
            "exported_files": exported_files,
        }
        _save_video_state(vid, state)
        state["has_cached_audio"] = True
        state["has_ai_analysis"] = (vdir / "analysis.npz").exists()

        job["status"] = "done"
        job["stage"] = "done"
        job["progress"] = 100.0
        job["message"] = f"完成！已輸出 {len(exported_files)} 首 MP3 到 {target_dir}"
        job["result"] = state
    except Exception as exc:
        job["status"] = "error"
        job["stage"] = "error"
        job["message"] = str(exc)
        job["error"] = str(exc)


# ---------------- HTTP Route Handlers ---------------- #

async def handle_status(request: web.Request) -> web.Response:
    _prune_old_caches()
    settings = load_settings()
    cached_list: list[dict[str, Any]] = []
    if CACHE_DIR.exists():
        dirs = sorted(
            [d for d in CACHE_DIR.iterdir() if d.is_dir() and (d / "state.json").exists()],
            key=lambda d: d.stat().st_mtime,
            reverse=True,
        )
        for d in dirs[:MAX_CACHED_VIDEOS]:
            st = _load_video_state(d.name)
            if st and st.get("meta"):
                cached_list.append({
                    "video_id": st["video_id"],
                    "title": st["meta"].get("title"),
                    "artist": st["meta"].get("artist"),
                    "thumbnail": st["meta"].get("thumbnail"),
                    "duration": st["meta"].get("duration"),
                    "exported_count": len(st.get("exported_files") or []),
                    "actual_output_dir": st.get("actual_output_dir"),
                    "updated_at": st.get("updated_at"),
                })

    return web.json_response({
        "ok": True,
        "service": "yt-mp3-studio",
        "version": "1.3.0",
        "settings": settings,
        "cached_videos": cached_list,
        "cache_size_mb": _calc_cache_size_mb(),
    })


async def handle_shutdown(request: web.Request) -> web.Response:
    if request.remote not in ("127.0.0.1", "::1", "localhost"):
        return web.json_response({"ok": False, "error": "只允許本機關閉服務"}, status=403)
    asyncio.get_running_loop().call_later(0.15, lambda: os._exit(0))
    return web.json_response({"ok": True, "message": "背景引擎正在關閉..."})


async def handle_clear_cache(request: web.Request) -> web.Response:
    cleanup_orphan_ocr_temp()
    if CACHE_DIR.exists():
        for p in CACHE_DIR.iterdir():
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
            else:
                try:
                    p.unlink()
                except Exception:
                    pass
    return web.json_response({"ok": True, "cache_size_mb": 0.0, "message": "已清空所有快取與暫存檔"})


async def handle_save_settings(request: web.Request) -> web.Response:
    body = await request.json()
    try:
        updated = save_settings(body)
        return web.json_response({"ok": True, "settings": updated})
    except ValueError as ve:
        return web.json_response({"ok": False, "error": str(ve)}, status=400)


def _pick_folder_subprocess(initial_dir: str) -> str:
    script = (
        "import sys, tkinter as tk\n"
        "from tkinter import filedialog\n"
        "root = tk.Tk()\n"
        "root.withdraw()\n"
        "root.attributes('-topmost', True)\n"
        "p = filedialog.askdirectory(initialdir=sys.argv[1] if len(sys.argv)>1 else '', title='揀選 MP3 輸出資料夾')\n"
        "sys.stdout.buffer.write((p or '').encode('utf-8'))\n"
        "root.destroy()\n"
    )
    res = subprocess.run(
        [sys.executable, "-c", script, initial_dir],
        capture_output=True,
        timeout=180,
    )
    return res.stdout.decode("utf-8", errors="replace").strip()


async def handle_pick_folder(request: web.Request) -> web.Response:
    settings = load_settings()
    init_dir = settings.get("output_dir") or str(Path.home())
    if not Path(init_dir).exists():
        init_dir = str(Path.home())

    chosen = await asyncio.to_thread(_pick_folder_subprocess, init_dir)
    if not chosen:
        return web.json_response({"ok": True, "cancelled": True})

    try:
        updated = save_settings({"output_dir": chosen})
        return web.json_response({"ok": True, "cancelled": False, "output_dir": updated["output_dir"], "settings": updated})
    except ValueError as ve:
        return web.json_response({"ok": False, "error": str(ve)}, status=400)


async def handle_open_folder(request: web.Request) -> web.Response:
    body = await request.json()
    folder = str(body.get("path") or load_settings().get("output_dir") or "").strip()
    blocked, reason = is_forbidden_path(folder)
    if blocked:
        return web.json_response({"ok": False, "error": reason}, status=400)

    target = Path(folder).expanduser().resolve()
    target.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        subprocess.Popen(["explorer.exe", str(target)])
    return web.json_response({"ok": True, "path": str(target)})


async def handle_one_click(request: web.Request) -> web.Response:
    body = await request.json()
    url = str(body.get("url") or "").strip()
    if not url:
        return web.json_response({"ok": False, "error": "請提供 YouTube 網址"}, status=400)

    out_dir = body.get("output_dir")
    if out_dir:
        try:
            save_settings({
                "output_dir": out_dir,
                "quality": body.get("quality") or load_settings()["quality"],
                "split_mode": body.get("split_mode") or load_settings()["split_mode"],
            })
        except ValueError as ve:
            return web.json_response({"ok": False, "error": str(ve)}, status=400)

    # 1A rule: pure playlist URLs always run playlist mode; watch?v=...&list=... only runs playlist mode when explicitly requested
    playlist_mode = bool(body.get("playlist_mode")) or is_pure_playlist_url(url)
    if playlist_mode:
        pid = extract_playlist_id(url)
        if not pid:
            return web.json_response({"ok": False, "error": "搵唔到有效嘅 YouTube 歌單 ID (list=...)"}, status=400)
        if pid in ("WL", "LL", "LM"):
            return web.json_response({"ok": False, "error": "無法讀取私人系統歌單（Watch Later / Liked Videos 需要登入權限），請改用公開或『不公開』歌單網址"}, status=400)
        if is_radio_mix_playlist(pid):
            return web.json_response({"ok": False, "error": "YouTube 自動混合電台 (Mix / RD...) 無固定曲目上限，請改用一般歌單或專輯網址"}, status=400)

        # Reuse active full-playlist job if identical playlist is already downloading
        existing_jid = PLAYLIST_ACTIVE_JOB.get(pid)
        if (
            existing_jid
            and existing_jid in JOBS
            and JOBS[existing_jid]["status"] == "running"
            and body.get("selected_video_ids") is None
        ):
            return web.json_response({"ok": True, "job_id": existing_jid, "playlist_id": pid, "is_playlist": True})

        job_id = uuid.uuid4().hex[:12]
        JOBS[job_id] = {
            "job_id": job_id,
            "playlist_id": pid,
            "is_playlist": True,
            "url": url,
            "status": "running",
            "stage": "playlist_meta",
            "progress": 1.0,
            "message": "正在讀取 YouTube 歌單曲目清單...",
            "created_at": time.time(),
        }
        PLAYLIST_ACTIVE_JOB[pid] = job_id
        asyncio.get_running_loop().run_in_executor(None, _run_playlist_pipeline, job_id, body)
        return web.json_response({"ok": True, "job_id": job_id, "playlist_id": pid, "is_playlist": True})

    job_id = uuid.uuid4().hex[:12]
    vid_hint = extract_video_id(url)
    JOBS[job_id] = {
        "job_id": job_id,
        "video_id": vid_hint,
        "url": url,
        "status": "running",
        "stage": "queued",
        "progress": 0.0,
        "message": "任務已啟動...",
        "created_at": time.time(),
    }
    if vid_hint:
        VIDEO_ACTIVE_JOB[vid_hint] = job_id

    asyncio.get_running_loop().run_in_executor(None, _run_one_click_pipeline, job_id, body)
    return web.json_response({"ok": True, "job_id": job_id, "video_id": vid_hint})


def _is_flat_entry_available(entry: dict[str, Any] | None, vid: str | None) -> bool:
    if not entry or not vid:
        return False
    raw_t = str(entry.get("title") or "").strip()
    low_t = raw_t.lower()
    if low_t in ("[private video]", "[deleted video]", "[unavailable video]", "private video", "deleted video"):
        return False
    if raw_t in ("[私人影片]", "[已刪除的影片]", "[無法播放的影片]"):
        return False
    avail = str(entry.get("availability") or "").lower()
    if avail in ("private", "needs_auth", "subscriber_only", "premium_only", "unavailable"):
        return False
    if entry.get("live_status") == "is_upcoming":
        return False
    return True


def _inspect_playlist_sync(
    url: str,
    clean_titles: bool = True,
    max_items: int = MAX_PLAYLIST_ITEMS,
) -> dict[str, Any]:
    pid = extract_playlist_id(url)
    if not pid:
        raise ValueError("搵唔到有效嘅 YouTube 歌單 ID (list=...)")
    if pid in ("WL", "LL", "LM"):
        raise ValueError("無法讀取私人系統歌單（Watch Later / Liked Videos 需要登入權限），請改用公開或『不公開』歌單網址")
    if is_radio_mix_playlist(pid):
        raise ValueError("YouTube 自動混合電台 (Mix / RD...) 無固定曲目上限，請改用一般歌單或專輯網址")

    cap = min(200, max(1, int(max_items or MAX_PLAYLIST_ITEMS)))
    ydl_opts: dict[str, Any] = {
        **base_ydl_opts(allow_playlist=True),
        "extract_flat": "in_playlist",
        "skip_download": True,
        "ignoreerrors": True,
        "playlistend": cap,
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(canonical_playlist_url(pid), download=False)

    if not info:
        raise ValueError("無法讀取此歌單（可能係私人歌單或網址無效）")

    raw_pl_title = str(info.get("title") or f"Playlist {pid}").strip()
    pl_title = clean_playlist_title(raw_pl_title)
    pl_channel = clean_channel_name(str(info.get("uploader") or info.get("channel") or ""))
    is_ytm_album = bool(re.match(r"^Album\s*[-–—:]", raw_pl_title, flags=re.IGNORECASE)) or pid.startswith("OLAK")

    raw_entries = list(info.get("entries") or [])
    items: list[dict[str, Any]] = []
    avail_count = 0
    unavail_count = 0

    for idx, entry in enumerate(raw_entries, start=1):
        if not isinstance(entry, dict):
            unavail_count += 1
            continue
        vid = extract_video_id(str(entry.get("id") or entry.get("url") or ""))
        avail = _is_flat_entry_available(entry, vid)
        if not avail:
            unavail_count += 1
        else:
            avail_count += 1

        raw_t = str(entry.get("title") or f"Track {idx:02d}").strip()
        ch = clean_channel_name(str(entry.get("channel") or entry.get("uploader") or pl_channel or ""))
        if avail and clean_titles:
            clean_t, det_artist = clean_track_title(raw_t, ch)
        else:
            clean_t, det_artist = raw_t, ch

        thumbs = entry.get("thumbnails")
        thumb = entry.get("thumbnail") or (
            thumbs[-1].get("url") if isinstance(thumbs, list) and thumbs and isinstance(thumbs[-1], dict) else ""
        )
        if not thumb and vid:
            thumb = f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"

        items.append({
            "index": idx,
            "video_id": vid or "",
            "url": canonical_yt_url(vid) if vid else "",
            "raw_title": raw_t,
            "title": clean_t,
            "artist": det_artist,
            "duration": round(float(entry.get("duration") or 0.0), 1),
            "thumbnail": thumb,
            "available": avail,
        })

    reported_total = int(info.get("playlist_count") or len(raw_entries))
    return {
        "playlist_id": pid,
        "url": canonical_playlist_url(pid),
        "raw_title": raw_pl_title,
        "title": pl_title,
        "channel": pl_channel,
        "is_album": is_ytm_album,
        "available_count": avail_count,
        "unavailable_count": unavail_count,
        "playlist_count": reported_total,
        "max_items": cap,
        "truncated": reported_total > cap,
        "items": items,
    }


def _scan_existing_playlist_mp3s(target_dir: Path) -> dict[str, Path]:
    """Map YouTube video_id -> existing MP3 Path inside target_dir by reading ID3v2 comment header."""
    found: dict[str, Path] = {}
    if not target_dir.exists():
        return found
    for mp3 in target_dir.glob("*.mp3"):
        try:
            if mp3.stat().st_size < 8192:
                continue
            with mp3.open("rb") as fh:
                head = fh.read(32768)
            for m in re.findall(rb"watch\?v=([A-Za-z0-9_-]{11})", head):
                found[m.decode("ascii")] = mp3
            u16_txt = head.decode("utf-16-le", errors="ignore")
            for m_u in re.findall(r"watch\?v=([A-Za-z0-9_-]{11})", u16_txt):
                found[m_u] = mp3
        except Exception:
            continue
    return found


def _run_playlist_pipeline(job_id: str, payload: dict[str, Any]) -> None:
    job = JOBS[job_id]
    settings = load_settings()

    url = str(payload.get("url") or "").strip()
    quality = str(payload.get("quality") or settings.get("quality", "320k"))
    base_output_dir = str(payload.get("output_dir") or settings.get("output_dir"))
    clean_titles = bool(payload.get("clean_titles", settings.get("clean_titles", True)))
    skip_existing = bool(payload.get("skip_existing", True))
    max_items = min(200, max(1, int(payload.get("max_items") or MAX_PLAYLIST_ITEMS)))

    raw_selected = payload.get("selected_video_ids")
    selected_ids: set[str] | None = None
    if isinstance(raw_selected, list):
        selected_ids = {str(v).strip() for v in raw_selected if str(v).strip()}
        if not selected_ids:
            job["status"] = "error"
            job["stage"] = "error"
            job["message"] = "最少要勾選一首歌曲先可以下載"
            job["error"] = job["message"]
            return

    def update(stage: str, pct: float, msg: str) -> None:
        job["stage"] = stage
        job["progress"] = round(float(pct), 1)
        job["message"] = msg

    try:
        blocked, reason = is_forbidden_path(base_output_dir)
        if blocked:
            raise ValueError(reason)

        update("playlist_meta", 2.0, "正在讀取 YouTube 歌單曲目清單...")
        pl_info = _inspect_playlist_sync(url, clean_titles=clean_titles, max_items=max_items)
        pid = pl_info["playlist_id"]
        pl_title = pl_info["title"]
        pl_channel = pl_info["channel"]
        job["playlist_id"] = pid
        job["playlist_title"] = pl_title
        PLAYLIST_ACTIVE_JOB[pid] = job_id

        target_items = [
            it for it in pl_info["items"]
            if it.get("available") and it.get("video_id")
            and (selected_ids is None or it["video_id"] in selected_ids)
        ]
        total_tracks = len(target_items)
        if total_tracks == 0:
            raise ValueError("歌單入面搵唔到可下載嘅公開單曲")

        job["playlist_total"] = total_tracks
        job["playlist_done"] = 0

        target_dir = Path(base_output_dir).expanduser().resolve() / sanitize_filename(pl_title, max_len=80)
        target_dir.mkdir(parents=True, exist_ok=True)

        # Decide Album Artist: single artist if uniform or YTM album, otherwise Various Artists
        distinct_artists = {it.get("artist", "").strip() for it in target_items if it.get("artist", "").strip()}
        if len(distinct_artists) == 1:
            album_artist = next(iter(distinct_artists))
        elif pl_info.get("is_album") and pl_channel:
            album_artist = pl_channel
        else:
            album_artist = pl_channel or "Various Artists"

        existing_by_vid = _scan_existing_playlist_mp3s(target_dir) if skip_existing else {}
        pad_w = max(2, len(str(total_tracks)))
        used_names: set[str] = {p.stem.lower() for p in existing_by_vid.values()}

        exported_files: list[str] = []
        newly_exported_count = 0
        skipped_existing_count = 0
        failed_items: list[dict[str, Any]] = []
        bot_blocked = False

        for seq_idx, item in enumerate(target_items, start=1):
            vid = item["video_id"]
            flat_title = str(item.get("title") or f"Track {seq_idx:02d}").strip()
            flat_artist = str(item.get("artist") or pl_channel or "").strip()
            flat_name_body = f"{flat_artist} - {flat_title}" if flat_artist else flat_title
            pred_stem = sanitize_filename(f"{seq_idx:0{pad_w}d}. {flat_name_body}")
            pred_mp3 = target_dir / f"{pred_stem}.mp3"

            # 1. Fast skip if already downloaded in target playlist folder
            if skip_existing:
                existing_mp3 = existing_by_vid.get(vid) or (
                    pred_mp3 if pred_mp3.exists() and pred_mp3.stat().st_size > 8192 else None
                )
                if existing_mp3 is not None and existing_mp3.exists():
                    exported_files.append(str(existing_mp3))
                    skipped_existing_count += 1
                    job["playlist_done"] = seq_idx
                    update(
                        "playlist_downloading",
                        seq_idx / total_tracks * 100.0,
                        f"[{seq_idx}/{total_tracks}] 已存在，自動跳過：{existing_mp3.name}",
                    )
                    continue

            tmp_dir: Path | None = None
            did_network_dl = False
            try:
                # 2. Reuse existing single-video cache if already present, else use ephemeral scratch folder (0 KB cache bloat)
                existing_vdir = _video_cache_dir(vid)
                cached_audio = _find_cached_audio(existing_vdir)
                cached_info_file = existing_vdir / "info.json"

                if cached_audio and cached_info_file.exists():
                    info = json.loads(cached_info_file.read_text(encoding="utf-8"))
                    audio_path = cached_audio
                    work_dir = existing_vdir
                else:
                    tmp_dir = CACHE_DIR / f"_pl_tmp_{job_id}_{vid}"
                    tmp_dir.mkdir(parents=True, exist_ok=True)
                    work_dir = tmp_dir

                    def make_hook(idx_now: int, label_now: str):
                        def _hook(d: dict[str, Any]) -> None:
                            if d.get("status") == "downloading":
                                tot_b = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                                dl_b = d.get("downloaded_bytes") or 0
                                sub_p = (dl_b / tot_b * 100.0) if tot_b > 0 else 30.0
                                overall = ((idx_now - 1) + sub_p * 0.82 / 100.0) / total_tracks * 100.0
                                update("playlist_downloading", overall, f"[{idx_now}/{total_tracks}] 下載中：{label_now} ({sub_p:.0f}%)")
                        return _hook

                    update(
                        "playlist_downloading",
                        ((seq_idx - 1) + 0.05) / total_tracks * 100.0,
                        f"[{seq_idx}/{total_tracks}] 讀取並下載單曲：{flat_title}...",
                    )
                    ydl_opts: dict[str, Any] = {
                        **base_ydl_opts(allow_playlist=False),
                        "format": "bestaudio/best",
                        "noprogress": True,
                        "outtmpl": str(tmp_dir / "source.%(ext)s"),
                        "progress_hooks": [make_hook(seq_idx, flat_title)],
                    }
                    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                        info = ydl.extract_info(canonical_yt_url(vid), download=True)
                    did_network_dl = True

                    audio_path = _find_cached_audio(tmp_dir)
                    if not audio_path:
                        raise RuntimeError("搵唔到下載後嘅音軌檔案")

                meta = extract_metadata_and_initial_chapters(info or {}, clean_titles=clean_titles)
                tr_title = str(meta.get("title") or flat_title).strip()
                tr_artist = str(meta.get("artist") or flat_artist).strip()
                tr_year = str(meta.get("year") or "")
                cover_jpg = prepare_square_cover(
                    meta.get("thumbnail") or item.get("thumbnail"),
                    work_dir / "cover.jpg",
                )

                name_body = f"{tr_artist} - {tr_title}" if tr_artist else tr_title
                base_stem = sanitize_filename(f"{seq_idx:0{pad_w}d}. {name_body}")
                stem = base_stem
                dup_n = 2
                while stem.lower() in used_names:
                    stem = f"{base_stem} ({dup_n})"
                    dup_n += 1
                used_names.add(stem.lower())

                out_mp3 = target_dir / f"{stem}.mp3"
                tags = {
                    "title": tr_title,
                    "artist": tr_artist,
                    "album": pl_title,
                    "album_artist": album_artist,
                    "date": tr_year,
                    "track": f"{seq_idx}/{total_tracks}",
                    "comment": canonical_yt_url(vid),
                }

                update(
                    "playlist_exporting",
                    ((seq_idx - 1) + 0.90) / total_tracks * 100.0,
                    f"[{seq_idx}/{total_tracks}] 轉檔 MP3 ({quality})：{tr_title}",
                )
                export_single_track(
                    source_audio=audio_path,
                    out_mp3=out_mp3,
                    start_sec=None,
                    end_sec=None,
                    total_duration=float(meta.get("duration") or item.get("duration") or 0.0),
                    quality=quality,
                    tags=tags,
                    cover_jpg=cover_jpg,
                    fade_edges=False,
                )
                exported_files.append(str(out_mp3))
                newly_exported_count += 1
                job["playlist_done"] = seq_idx
            except Exception as tr_exc:
                err_txt = str(tr_exc)
                failed_items.append({
                    "index": seq_idx,
                    "video_id": vid,
                    "title": flat_title,
                    "error": err_txt,
                })
                low_err = err_txt.lower()
                if "not a bot" in low_err or "sign in to confirm" in low_err:
                    bot_blocked = True
                    break
            finally:
                if tmp_dir is not None and tmp_dir.exists():
                    shutil.rmtree(tmp_dir, ignore_errors=True)

            # Gentle breather between YouTube network fetches to avoid bot-check rate limits
            if did_network_dl and seq_idx < total_tracks:
                time.sleep(1.2)

        if not exported_files:
            first_err = failed_items[0]["error"] if failed_items else "歌單內所有單曲均下載失敗"
            raise RuntimeError(first_err)

        detail_parts: list[str] = []
        if skipped_existing_count > 0:
            detail_parts.append(f"新轉 {newly_exported_count} 首、跳過已有 {skipped_existing_count} 首")
        if failed_items:
            detail_parts.append(f"略過失敗 {len(failed_items)} 首")
        if pl_info.get("unavailable_count"):
            detail_parts.append(f"原單私人/已刪 {pl_info['unavailable_count']} 首")
        if bot_blocked:
            detail_parts.append("⚠️ 遇 YouTube 驗證已安全停手")
        detail_str = f"（{'；'.join(detail_parts)}）" if detail_parts else ""

        result_state = {
            "is_playlist": True,
            "job_id": job_id,
            "playlist_id": pid,
            "playlist_title": pl_title,
            "meta": {
                "title": pl_title,
                "artist": album_artist,
                "album": pl_title,
            },
            "used_strategy": "playlist_single",
            "quality": quality,
            "base_output_dir": base_output_dir,
            "actual_output_dir": str(target_dir),
            "exported_files": exported_files,
            "newly_exported_count": newly_exported_count,
            "skipped_existing_count": skipped_existing_count,
            "failed_items": failed_items,
            "truncated": bool(pl_info.get("truncated")),
        }

        job["status"] = "done"
        job["stage"] = "done"
        job["progress"] = 100.0
        job["message"] = f"歌單完成！共 {len(exported_files)} 首 MP3{detail_str} ➡️ {target_dir}"
        job["result"] = result_state
    except Exception as exc:
        job["status"] = "error"
        job["stage"] = "error"
        job["message"] = str(exc)
        job["error"] = str(exc)


async def handle_playlist_inspect(request: web.Request) -> web.Response:
    url = (request.query.get("url") or "").strip()
    if not url and request.method == "POST":
        body = await request.json()
        url = str(body.get("url") or "").strip()
    if not url:
        return web.json_response({"ok": False, "error": "請提供 YouTube 歌單網址"}, status=400)

    pid = extract_playlist_id(url)
    active_job = None
    if pid:
        ajid = PLAYLIST_ACTIVE_JOB.get(pid)
        if ajid and ajid in JOBS and JOBS[ajid]["status"] == "running":
            active_job = JOBS[ajid]

    if request.query.get("active_only") == "1":
        return web.json_response({"ok": True, "playlist_id": pid, "active_job": active_job})

    try:
        info = await asyncio.to_thread(
            _inspect_playlist_sync,
            url,
            load_settings().get("clean_titles", True),
            MAX_PLAYLIST_ITEMS,
        )
        return web.json_response({"ok": True, "playlist": info, "active_job": active_job})
    except Exception as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=400)


async def handle_job_status(request: web.Request) -> web.Response:
    job_id = request.match_info["job_id"]
    job = JOBS.get(job_id)
    if not job:
        return web.json_response({"ok": False, "error": "搵唔到該下載任務"}, status=404)
    return web.json_response({"ok": True, "job": job})


def _inspect_metadata_only(url: str, clean_titles: bool) -> dict[str, Any]:
    vid = extract_video_id(url)
    info_file = _video_cache_dir(vid) / "info.json" if vid else None
    info: dict[str, Any] | None = None
    if info_file is not None and info_file.exists():
        try:
            info = json.loads(info_file.read_text(encoding="utf-8"))
        except Exception:
            info = None
    if info is None:
        ydl_opts = {**base_ydl_opts(), "skip_download": True}
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(canonical_yt_url(url), download=False)
    return extract_metadata_and_initial_chapters(info, clean_titles=clean_titles)


async def handle_video_state(request: web.Request) -> web.Response:
    vid_or_url = request.query.get("url") or request.match_info.get("video_id", "")
    vid = extract_video_id(vid_or_url) or vid_or_url
    if not vid:
        return web.json_response({"ok": False, "error": "無效嘅 YouTube 影片 ID"}, status=400)

    active_jid = VIDEO_ACTIVE_JOB.get(vid)
    if active_jid and active_jid in JOBS and JOBS[active_jid]["status"] == "running":
        return web.json_response({"ok": True, "cached": False, "active_job": JOBS[active_jid]})

    state = _load_video_state(vid)
    if state:
        return web.json_response({"ok": True, "cached": True, "state": state})

    if request.query.get("inspect") == "1":
        meta = await asyncio.to_thread(
            _inspect_metadata_only,
            canonical_yt_url(vid),
            load_settings().get("clean_titles", True),
        )
        return web.json_response({"ok": True, "cached": False, "inspected_meta": meta})

    return web.json_response({"ok": True, "cached": False})


def _recompute_segments_sync(vid: str, body: dict[str, Any]) -> dict[str, Any]:
    vdir = _video_cache_dir(vid)
    state = _load_video_state(vid)
    if not state:
        raise ValueError("呢條片未有本機快取，請先撳一次「一鍵直出 MP3」下載音軌")

    audio_path = _find_cached_audio(vdir)
    if not audio_path:
        raise ValueError("快取音軌已被清理，請重新下載一次")

    meta = state["meta"]
    if isinstance(body.get("meta"), dict):
        meta.update(body["meta"])

    duration = float(meta.get("duration") or 0.0)
    mode = str(body.get("mode") or "ai")

    if mode == "timestamps_text":
        raw_text = str(body.get("timestamps_text") or "")
        segs = parse_timestamps_from_text(raw_text, duration, default_artist=meta.get("artist", ""))
        if not segs:
            raise ValueError("喺貼入嘅文字入面搵唔到至少兩行有效時間軸（格式例如 03:15 歌名）")
        state["segments"] = segs
        state["used_strategy"] = "custom_timestamps"
    elif mode == "chapters":
        info_file = vdir / "info.json"
        if info_file.exists():
            fresh = extract_metadata_and_initial_chapters(json.loads(info_file.read_text(encoding="utf-8")))
            if fresh.get("segments"):
                state["segments"] = fresh["segments"]
                state["used_strategy"] = fresh.get("chapters_source") or "chapters"
            else:
                raise ValueError("呢條片本身冇內建章節同簡介時間表")
    elif mode == "single":
        state["segments"] = [{
            "start": 0.0,
            "end": round(duration, 1),
            "title": meta.get("title") or "Track",
            "artist": meta.get("artist") or "",
            "album": meta.get("album") or "",
            "enabled": True,
            "kind": "song",
            "source": "single",
        }]
        state["used_strategy"] = "single"
    elif mode == "ocr":
        if isinstance(body.get("segments"), list):
            state["segments"] = body["segments"]
        # Also apply pure-instrumental vocal filter if analysis.npz exists and require_vocals is enabled
        npz_file = vdir / "analysis.npz"
        req_vocals = bool((state.get("split_params") or {}).get("require_vocals", True))
        if npz_file.exists() and req_vocals:
            try:
                loaded_npz = np.load(npz_file)
                sing_arr = loaded_npz["singing"]
                for s in state["segments"]:
                    if not s.get("enabled", True):
                        continue
                    a_f = max(0, int(float(s.get("start", 0)) / 0.48))
                    b_f = max(a_f + 1, int(float(s.get("end", 0)) / 0.48))
                    sl = sing_arr[a_f:b_f]
                    if sl.size > 0 and (float(np.percentile(sl, 95)) < 0.015 or float(np.max(sl)) < 0.045):
                        dur_s = int(float(s.get("end", 0)) - float(s.get("start", 0)))
                        s["enabled"] = False
                        s["kind"] = "instrumental"
                        s["title"] = f"[純音樂/無主唱 {dur_s}s]"
            except Exception:
                pass
        info_file = vdir / "info.json"
        ch_name = meta.get("artist") or ""
        if info_file.exists():
            fresh_meta = extract_metadata_and_initial_chapters(json.loads(info_file.read_text(encoding="utf-8")))
            ch_name = fresh_meta.get("artist") or ch_name
            if not body.get("keep_album") and fresh_meta.get("album"):
                meta["album"] = fresh_meta["album"]
        ocr_analysis = None
        if npz_file.exists():
            try:
                with np.load(npz_file) as z:
                    ocr_analysis = {k: z[k] for k in z.files}
            except Exception:
                ocr_analysis = None
        matched = scan_segments_screen_cards(
            youtube_url=meta.get("url") or canonical_yt_url(vid),
            segments=state["segments"],
            channel_name=ch_name,
            analysis=ocr_analysis,
            cache_dir=_video_cache_dir(vid),
            video_id=vid,
            video_title=str(meta.get("raw_title") or meta.get("title") or ""),
        )
        state["ocr_matched_count"] = matched
    else:
        split_params = dict(state.get("split_params") or load_settings()["split_params"])
        if isinstance(body.get("split_params"), dict):
            split_params.update(body["split_params"])
        analysis = analyze_audio_file(audio_path, vdir / "analysis.npz", duration)
        state["timeline"] = build_visual_timeline(analysis)
        old_segments = state.get("segments") or []
        state["segments"] = compute_segments_from_analysis(
            analysis,
            duration,
            default_artist=meta.get("artist", ""),
            base_title=meta.get("title", "Track"),
            params=split_params,
        )
        carried = carry_over_ocr_info(old_segments, state["segments"])
        if carried:
            state["ocr_matched_count"] = carried
        else:
            state.pop("ocr_matched_count", None)
        state["split_params"] = split_params
        state["used_strategy"] = "ai"

    _save_video_state(vid, state)
    state["has_cached_audio"] = True
    state["has_ai_analysis"] = (vdir / "analysis.npz").exists()
    return state


async def handle_recompute(request: web.Request) -> web.Response:
    body = await request.json()
    vid = extract_video_id(str(body.get("video_id") or body.get("url") or "")) or str(body.get("video_id") or "")
    if not vid:
        return web.json_response({"ok": False, "error": "缺少 video_id"}, status=400)
    try:
        state = await asyncio.to_thread(_recompute_segments_sync, vid, body)
        return web.json_response({"ok": True, "state": state})
    except Exception as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=400)


def _learn_from_user_edits(
    vid: str, vdir: Path, meta: dict[str, Any], prev_segments: list[dict[str, Any]], segments: list[dict[str, Any]]
) -> None:
    """Song memory: remember songs the user titled or re-titled by hand (needs cached OCR frames). Never raises."""
    try:
        if not (vdir / "ocr_frames.json").exists():
            return
        from . import song_memory

        video_title = str(meta.get("raw_title") or meta.get("title") or "")
        channel = str(meta.get("artist") or "")
        for seg in segments:
            if not isinstance(seg, dict) or not seg.get("enabled", True) or seg.get("kind", "song") != "song":
                continue
            title = str(seg.get("title") or "").strip()
            if not title:
                continue
            start, end = float(seg.get("start", 0.0)), float(seg.get("end", 0.0))
            prev = next((p for p in prev_segments if abs(float(p.get("start", -1e9)) - start) <= 2.0), None)
            edited = prev is not None and str(prev.get("title") or "").strip() != title
            untracked = not seg.get("ocr_matched") and not seg.get("memory_matched")
            if not (edited or untracked):
                continue
            lines = song_memory.video_lyric_lines(vdir, start, end, channel)
            song_memory.remember_song(
                title, seg.get("composer", ""), seg.get("copyright", ""), seg.get("artist", ""),
                lines, "user", vid, video_title,
            )
    except Exception:
        pass


def _reexport_sync(vid: str, body: dict[str, Any]) -> dict[str, Any]:
    vdir = _video_cache_dir(vid)
    state = _load_video_state(vid)
    if not state:
        raise ValueError("呢條片未有本機快取，請先下載一次")

    audio_path = _find_cached_audio(vdir)
    if not audio_path:
        raise ValueError("搵唔到快取音軌，請重新下載一次")

    meta = dict(state.get("meta") or {})
    if isinstance(body.get("meta"), dict):
        for k in ("title", "artist", "album", "year"):
            if k in body["meta"]:
                meta[k] = body["meta"][k]

    segments = body.get("segments") if isinstance(body.get("segments"), list) else state.get("segments", [])
    quality = str(body.get("quality") or state.get("quality") or "320k")
    base_output_dir = str(body.get("output_dir") or state.get("base_output_dir") or load_settings()["output_dir"])
    subfolder_for_multi = bool(body.get("subfolder_for_multi", state.get("subfolder_for_multi", True)))
    fade_edges = bool(body.get("fade_edges", state.get("fade_edges", True)))
    replace_previous = bool(body.get("replace_previous", True))

    enabled_count = sum(1 for s in segments if s.get("enabled", True))
    target_dir = _resolve_target_folder(base_output_dir, meta.get("album") or meta.get("title", ""), enabled_count, subfolder_for_multi)
    cover_jpg = prepare_square_cover(meta.get("thumbnail"), vdir / "cover.jpg")

    exported = export_tracks(
        source_audio=audio_path,
        output_dir=target_dir,
        segments=segments,
        meta=meta,
        quality=quality,
        fade_edges=fade_edges,
        cover_jpg=cover_jpg,
        previous_files=state.get("exported_files"),
        replace_previous=replace_previous,
    )
    _learn_from_user_edits(vid, vdir, meta, state.get("segments") or [], segments)

    state.update({
        "meta": meta,
        "segments": segments,
        "quality": quality,
        "fade_edges": fade_edges,
        "subfolder_for_multi": subfolder_for_multi,
        "base_output_dir": base_output_dir,
        "actual_output_dir": str(target_dir),
        "exported_files": exported,
    })
    _save_video_state(vid, state)
    state["has_cached_audio"] = True
    state["has_ai_analysis"] = (vdir / "analysis.npz").exists()
    return state


async def handle_reexport(request: web.Request) -> web.Response:
    body = await request.json()
    vid = extract_video_id(str(body.get("video_id") or body.get("url") or "")) or str(body.get("video_id") or "")
    if not vid:
        return web.json_response({"ok": False, "error": "缺少 video_id"}, status=400)
    try:
        state = await asyncio.to_thread(_reexport_sync, vid, body)
        return web.json_response({
            "ok": True,
            "message": f"已極速重新輸出 {len(state['exported_files'])} 首 MP3！",
            "state": state,
        })
    except Exception as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=400)


async def handle_download_zip(request: web.Request) -> web.Response:
    vid = request.match_info["video_id"]
    state = _load_video_state(vid)
    if not state or not state.get("exported_files"):
        return web.json_response({"ok": False, "error": "搵唔到已輸出嘅 MP3 檔案"}, status=404)

    existing_mp3s = [Path(p) for p in state["exported_files"] if Path(p).exists()]
    if not existing_mp3s:
        return web.json_response({"ok": False, "error": "MP3 檔案已被移走，請撳重新輸出"}, status=404)

    if len(existing_mp3s) == 1:
        single = existing_mp3s[0]
        return web.FileResponse(
            path=single,
            headers={"Content-Disposition": f'attachment; filename="{single.name}"'},
        )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        for mp3 in existing_mp3s:
            zf.write(mp3, arcname=mp3.name)
    buf.seek(0)
    zip_name = sanitize_filename(state["meta"].get("album") or state["meta"].get("title") or vid) + ".zip"
    return web.Response(
        body=buf.read(),
        content_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{zip_name}"'},
    )


async def handle_track_file(request: web.Request) -> web.Response:
    vid = request.match_info["video_id"]
    idx = int(request.match_info["idx"])
    state = _load_video_state(vid)
    files = (state or {}).get("exported_files") or []
    if idx < 0 or idx >= len(files):
        return web.json_response({"ok": False, "error": "搵唔到指定曲目"}, status=404)
    p = Path(files[idx])
    if not p.exists():
        return web.json_response({"ok": False, "error": "MP3 檔案已被移走，請撳重新輸出"}, status=404)

    headers = {}
    if request.query.get("dl") == "1":
        from urllib.parse import quote
        encoded = quote(p.name)
        headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{encoded}"
    return web.FileResponse(path=p, headers=headers)


async def handle_job_file(request: web.Request) -> web.Response:
    job_id = request.match_info["job_id"]
    idx = int(request.match_info["idx"])
    job = JOBS.get(job_id)
    files = ((job or {}).get("result") or {}).get("exported_files") or []
    if idx < 0 or idx >= len(files):
        return web.json_response({"ok": False, "error": "搵唔到指定曲目"}, status=404)
    p = Path(files[idx])
    if not p.exists():
        return web.json_response({"ok": False, "error": "MP3 檔案已被移走"}, status=404)

    headers = {}
    if request.query.get("dl") == "1":
        from urllib.parse import quote
        encoded = quote(p.name)
        headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{encoded}"
    return web.FileResponse(path=p, headers=headers)


async def handle_download_job_zip(request: web.Request) -> web.Response:
    from urllib.parse import quote

    job_id = request.match_info["job_id"]
    job = JOBS.get(job_id)
    res = (job or {}).get("result") or {}
    files = res.get("exported_files") or []
    existing_mp3s = [Path(p) for p in files if Path(p).exists()]
    if not existing_mp3s:
        return web.json_response({"ok": False, "error": "搵唔到已輸出嘅 MP3 檔案"}, status=404)

    if len(existing_mp3s) == 1:
        single = existing_mp3s[0]
        encoded = quote(single.name)
        return web.FileResponse(
            path=single,
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded}"},
        )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        for mp3 in existing_mp3s:
            zf.write(mp3, arcname=mp3.name)
    buf.seek(0)
    title = res.get("playlist_title") or (res.get("meta") or {}).get("album") or job_id
    zip_name = sanitize_filename(str(title)) + ".zip"
    encoded_zip = quote(zip_name)
    return web.Response(
        body=buf.read(),
        content_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded_zip}"},
    )


async def handle_song_memory_stats(request: web.Request) -> web.Response:
    from . import song_memory

    return web.json_response({"ok": True, **song_memory.stats()})


async def handle_index(request: web.Request) -> web.Response:
    idx = WEB_DIR / "index.html"
    if idx.exists():
        return web.FileResponse(idx)
    return web.Response(text="YT-MP3 Studio Backend Running", content_type="text/plain")


def _detect_tailscale_ips() -> list[str]:
    net = ipaddress.ip_network("100.64.0.0/10")
    found: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip_str = info[4][0]
            if ipaddress.ip_address(ip_str) in net:
                found.add(ip_str)
    except Exception:
        pass
    if not found and sys.platform == "win32":
        try:
            out = subprocess.check_output(["ipconfig"], text=True, encoding="utf-8", errors="ignore")
            for m in re.findall(r"\b(100\.\d{1,3}\.\d{1,3}\.\d{1,3})\b", out):
                if ipaddress.ip_address(m) in net:
                    found.add(m)
        except Exception:
            pass
    return sorted(found)


async def handle_missing_qmark_redirect(request: web.Request) -> web.Response:
    raw_tail = request.raw_path.lstrip("/")
    raise web.HTTPFound(location=f"/?{raw_tail}")


def create_app() -> web.Application:
    app = web.Application(middlewares=[cors_middleware], client_max_size=16 * 1024 * 1024)
    app.router.add_get("/", handle_index)
    app.router.add_get("/auto={tail:.*}", handle_missing_qmark_redirect)
    app.router.add_get("/api/status", handle_status)
    app.router.add_get("/api/song-memory/stats", handle_song_memory_stats)
    app.router.add_post("/api/shutdown", handle_shutdown)
    app.router.add_post("/api/clear-cache", handle_clear_cache)
    app.router.add_post("/api/settings", handle_save_settings)
    app.router.add_post("/api/pick-folder", handle_pick_folder)
    app.router.add_post("/api/open-folder", handle_open_folder)
    app.router.add_post("/api/one-click", handle_one_click)
    app.router.add_get("/api/playlist", handle_playlist_inspect)
    app.router.add_post("/api/playlist", handle_playlist_inspect)
    app.router.add_get("/api/jobs/{job_id}", handle_job_status)
    app.router.add_get("/api/job-file/{job_id}/{idx}", handle_job_file)
    app.router.add_get("/api/download-job-zip/{job_id}", handle_download_job_zip)
    app.router.add_get("/api/video/{video_id}", handle_video_state)
    app.router.add_get("/api/video", handle_video_state)
    app.router.add_post("/api/recompute", handle_recompute)
    app.router.add_post("/api/reexport", handle_reexport)
    app.router.add_get("/api/download-zip/{video_id}", handle_download_zip)
    app.router.add_get("/api/track-file/{video_id}/{idx}", handle_track_file)
    if WEB_DIR.exists():
        app.router.add_static("/static", WEB_DIR)
    return app


async def _serve_multi(hosts: list[str], port: int) -> None:
    app = create_app()
    runner = web.AppRunner(app)
    await runner.setup()
    bound: list[str] = []
    for h in hosts:
        try:
            site = web.TCPSite(runner, h, port)
            await site.start()
            bound.append(h)
        except Exception as exc:
            print(f"[警告] 無法綁定 {h}:{port} -> {exc}")

    print("==================================================")
    print(" YT-MP3 Studio 背景引擎已啟動")
    for h in bound:
        tag = "本機 Chrome 插件 / 網頁" if h == "127.0.0.1" else "手機 Tailscale 網頁入口"
        print(f" • {tag}: http://{h}:{port}")
    print(" (保持此視窗開啟即可使用)")
    print("==================================================")
    await asyncio.Event().wait()


def _free_port_before_bind(port: int) -> None:
    """Reliably terminate any existing backend instance holding `port` on Windows before binding."""
    import urllib.request
    my_pid = os.getpid()
    # 1. Clean self-shutdown via loopback HTTP (works even if previous instance ran as Administrator!)
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/shutdown", method="POST", data=b"{}")
        urllib.request.urlopen(req, timeout=1.5)
        time.sleep(0.5)
    except Exception:
        pass

    if sys.platform != "win32":
        return
    # 2. Fallback OS-level PID kill via Python (avoids cmd.exe chcp 65001 + findstr pipe bug)
    try:
        out = subprocess.check_output(["netstat", "-ano"], text=True, encoding="utf-8", errors="ignore")
        pids: set[int] = set()
        for line in out.splitlines():
            if f":{port} " in line and ("LISTENING" in line.upper() or "偵聽" in line):
                parts = line.split()
                if parts and parts[-1].isdigit():
                    pid = int(parts[-1])
                    if pid != my_pid and pid > 4:
                        pids.add(pid)
        for pid in pids:
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
        if pids:
            time.sleep(0.6)
    except Exception:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description="YT-MP3 Studio Local Companion Backend")
    parser.add_argument("--host", default=DEFAULT_HOST, help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="Bind port (default: 8788)")
    parser.add_argument("--tailscale", action="store_true", help="Also bind detected Tailscale 100.x IP")
    args = parser.parse_args()

    _free_port_before_bind(args.port)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    hosts = [args.host]
    if args.tailscale and args.host != "0.0.0.0":
        for ts_ip in _detect_tailscale_ips():
            if ts_ip not in hosts:
                hosts.append(ts_ip)

    try:
        asyncio.run(_serve_multi(hosts, args.port))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
