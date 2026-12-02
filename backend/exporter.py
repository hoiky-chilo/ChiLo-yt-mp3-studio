from __future__ import annotations

import re
import subprocess
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from io import BytesIO
from pathlib import Path
from typing import Any, Callable

from PIL import Image

QUALITY_ARGS: dict[str, list[str]] = {
    "320k": ["-b:a", "320k"],
    "256k": ["-b:a", "256k"],
    "192k": ["-b:a", "192k"],
    "128k": ["-b:a", "128k"],
    "V0": ["-q:a", "0"],
}


def sanitize_filename(name: str, max_len: int = 110) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", (name or "").strip())
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" .")
    if not cleaned:
        cleaned = "Track"
    return cleaned[:max_len].rstrip(" .")


def prepare_square_cover(thumbnail_source: str | Path | None, dest_jpg: Path, size: int = 800) -> Path | None:
    """Fetch or load video thumbnail and crop/resize to crisp 1:1 square JPEG for ID3v2.3 cover art."""
    if dest_jpg.exists() and dest_jpg.stat().st_size > 1024:
        return dest_jpg
    if not thumbnail_source:
        return None

    try:
        src_str = str(thumbnail_source)
        if src_str.startswith(("http://", "https://")):
            req = urllib.request.Request(src_str, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=12) as resp:
                raw_bytes = resp.read()
            img = Image.open(BytesIO(raw_bytes))
        else:
            p = Path(src_str)
            if not p.exists():
                return None
            img = Image.open(p)

        img = img.convert("RGB")
        w, h = img.size
        side = min(w, h)
        left = (w - side) // 2
        top = (h - side) // 2
        cropped = img.crop((left, top, left + side, top + side))
        resized = cropped.resize((size, size), Image.Resampling.LANCZOS)
        dest_jpg.parent.mkdir(parents=True, exist_ok=True)
        resized.save(dest_jpg, format="JPEG", quality=92, optimize=True)
        return dest_jpg
    except Exception:
        return None


def _export_single_track(
    source_audio: Path,
    out_mp3: Path,
    start_sec: float | None,
    end_sec: float | None,
    total_duration: float,
    quality: str,
    tags: dict[str, str],
    cover_jpg: Path | None,
    fade_edges: bool,
) -> Path:
    cmd = ["ffmpeg", "-y", "-v", "error", "-nostdin"]

    is_sliced = (
        start_sec is not None
        and end_sec is not None
        and (start_sec > 0.3 or (total_duration > 0 and end_sec < total_duration - 0.3))
    )

    if is_sliced and start_sec is not None and end_sec is not None:
        clip_dur = max(0.5, end_sec - start_sec)
        cmd += ["-ss", f"{start_sec:.3f}", "-t", f"{clip_dur:.3f}"]
    else:
        clip_dur = total_duration

    cmd += ["-i", str(source_audio)]

    has_cover = cover_jpg is not None and cover_jpg.exists()
    if has_cover:
        cmd += ["-i", str(cover_jpg), "-map", "0:a:0", "-map", "1:v:0"]
    else:
        cmd += ["-vn"]

    # Subtle edge fade on sliced clips prevents harsh clicks/pops at cut boundaries
    if fade_edges and is_sliced and clip_dur >= 4.0:
        fade_in = 0.25 if (start_sec or 0) > 0.3 else 0.0
        fade_out_dur = 0.45 if (total_duration <= 0 or (end_sec or 0) < total_duration - 0.3) else 0.0
        filters: list[str] = []
        if fade_in > 0:
            filters.append(f"afade=t=in:st=0:d={fade_in:.2f}")
        if fade_out_dur > 0:
            st_out = max(0.0, clip_dur - fade_out_dur)
            filters.append(f"afade=t=out:st={st_out:.2f}:d={fade_out_dur:.2f}")
        if filters:
            cmd += ["-af", ",".join(filters)]

    cmd += ["-c:a", "libmp3lame"]
    cmd += QUALITY_ARGS.get(quality, QUALITY_ARGS["320k"])

    if has_cover:
        cmd += [
            "-c:v", "mjpeg",
            "-disposition:v:0", "attached_pic",
            "-metadata:s:v", "title=Album cover",
            "-metadata:s:v", "comment=Cover (front)",
        ]

    cmd += ["-id3v2_version", "3", "-write_id3v1", "1"]
    for k, v in tags.items():
        if v:
            cmd += ["-metadata", f"{k}={v}"]

    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    cmd.append(str(out_mp3))

    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg 轉檔失敗 ({out_mp3.name}): {res.stderr.strip()}")
    return out_mp3


export_single_track = _export_single_track


def export_tracks(
    source_audio: Path,
    output_dir: Path,
    segments: list[dict[str, Any]],
    meta: dict[str, Any],
    quality: str = "320k",
    fade_edges: bool = True,
    cover_jpg: Path | None = None,
    previous_files: list[str] | None = None,
    replace_previous: bool = False,
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> list[str]:
    """Export enabled segments (or single full file) to MP3 with ID3v2.3 tags & square cover art."""
    output_dir.mkdir(parents=True, exist_ok=True)

    # Optionally clean up files generated by the previous run of this exact video in the same output_dir
    if replace_previous and previous_files:
        for old_path_str in previous_files:
            try:
                old_p = Path(old_path_str)
                if old_p.exists() and old_p.suffix.lower() == ".mp3" and old_p.parent.resolve() == output_dir.resolve():
                    old_p.unlink()
            except Exception:
                pass

    enabled_segs = [s for s in segments if s.get("enabled", True)]
    total = len(enabled_segs)
    if total == 0:
        raise ValueError("最少要勾選一首歌曲段落先可以輸出 MP3")

    total_duration = float(meta.get("duration") or 0.0)
    album = str(meta.get("album") or meta.get("title") or "")
    default_artist = str(meta.get("artist") or "")
    year = str(meta.get("year") or "")
    yt_url = str(meta.get("url") or "")

    tasks: list[tuple[int, Path, float | None, float | None, dict[str, str]]] = []
    used_names: set[str] = set()

    for idx, seg in enumerate(enabled_segs, start=1):
        tr_title = str(seg.get("title") or meta.get("title") or f"Track {idx:02d}").strip()
        tr_artist = str(seg.get("artist") or default_artist).strip()
        tr_album = str(seg.get("album") or album).strip()
        tr_composer = str(seg.get("composer") or "").strip()
        tr_copyright = str(seg.get("copyright") or "").strip()
        st = float(seg.get("start", 0.0))
        en = float(seg.get("end", total_duration))

        if total == 1:
            base_stem = sanitize_filename(f"{tr_artist} - {tr_title}" if tr_artist else tr_title)
        else:
            base_stem = sanitize_filename(f"{idx:02d}. {tr_title}")

        stem = base_stem
        dup_n = 2
        while stem.lower() in used_names:
            stem = f"{base_stem} ({dup_n})"
            dup_n += 1
        used_names.add(stem.lower())

        out_mp3 = output_dir / f"{stem}.mp3"
        tags = {
            "title": tr_title,
            "artist": tr_artist,
            "album": tr_album,
            "album_artist": default_artist or tr_artist,
            "composer": tr_composer,
            "copyright": tr_copyright,
            "date": year,
            "track": f"{idx}/{total}" if total > 1 else "1",
            "comment": f"{yt_url} [{st:.1f}s-{en:.1f}s]" if yt_url else "",
        }
        tasks.append((idx, out_mp3, st, en, tags))

    exported_paths: dict[int, str] = {}
    max_workers = min(4, max(1, total))
    completed = 0

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        fut_map = {
            pool.submit(
                _export_single_track,
                source_audio,
                out_mp3,
                st,
                en,
                total_duration,
                quality,
                tags,
                cover_jpg,
                fade_edges,
            ): (idx, out_mp3)
            for idx, out_mp3, st, en, tags in tasks
        }
        for fut in as_completed(fut_map):
            idx, out_mp3 = fut_map[fut]
            res_path = fut.result()
            exported_paths[idx] = str(res_path)
            completed += 1
            if progress_cb:
                progress_cb(completed, total, f"已完成轉檔 ({completed}/{total}): {out_mp3.name}")

    return [exported_paths[i] for i in sorted(exported_paths)]
