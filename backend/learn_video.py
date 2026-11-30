"""Song-memory learning without exporting MP3s.

    python -m backend.learn_video URL [URL ...]     download audio once (or reuse cache), split, read title
                                                     cards, and learn card-titled songs into the local memory
    python -m backend.learn_video --rescan           re-run the current code over every cached video
                                                     (uses cached OCR frames; only uncovered windows are fetched)

Each video costs one YouTube extractor call plus its keyframe fetches; cached videos cost none.
When learning many videos, leave hours between them so YouTube does not flag the IP.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np

from .config import CACHE_DIR
from .metadata import extract_metadata_and_initial_chapters
from .ocr_cards import scan_segments_screen_cards
from .segmenter import analyze_audio_file, compute_segments_from_analysis


def _hms(t: float) -> str:
    t = int(round(t))
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}"


def _quiet(*_a: Any) -> None:
    return None


def _scan_cached_video(vdir: Path, meta: dict[str, Any], analysis: dict[str, Any]) -> list[dict[str, Any]]:
    duration = float(meta.get("duration") or 0.0)
    segs = compute_segments_from_analysis(
        analysis, duration, default_artist=meta.get("artist") or "", base_title=meta.get("title") or "", params={}
    )
    scan_segments_screen_cards(
        youtube_url=meta.get("url") or f"https://www.youtube.com/watch?v={vdir.name}",
        segments=segs,
        channel_name=meta.get("artist") or "",
        analysis=analysis,
        cache_dir=vdir,
        video_id=vdir.name,
        video_title=str(meta.get("raw_title") or meta.get("title") or ""),
    )
    return segs


def _load_analysis(vdir: Path) -> dict[str, Any]:
    with np.load(vdir / "analysis.npz") as z:
        return {k: z[k] for k in z.files}


def learn_url(url: str) -> list[dict[str, Any]]:
    from .server import _download_or_reuse_youtube, _video_cache_dir  # heavy import only when needed

    vid, audio_path, meta, _cover = _download_or_reuse_youtube(url, True, _quiet)
    vdir = _video_cache_dir(vid)
    if not (vdir / "analysis.npz").exists():
        analyze_audio_file(audio_path, vdir / "analysis.npz", float(meta.get("duration") or 0.0), progress_cb=_quiet)
    return _scan_cached_video(vdir, meta, _load_analysis(vdir))


def rescan_caches(cache_root: Path | None = None) -> list[tuple[str, list[dict[str, Any]]]]:
    out: list[tuple[str, list[dict[str, Any]]]] = []
    root = cache_root or CACHE_DIR
    for vdir in sorted(p for p in root.iterdir() if p.is_dir()) if root.exists() else []:
        if not ((vdir / "info.json").exists() and (vdir / "analysis.npz").exists() and (vdir / "ocr_frames.json").exists()):
            continue
        info = json.loads((vdir / "info.json").read_text(encoding="utf-8"))
        meta = extract_metadata_and_initial_chapters(info, clean_titles=True)
        out.append((vdir.name, _scan_cached_video(vdir, meta, _load_analysis(vdir))))
    return out


def _print(vid: str, segs: list[dict[str, Any]]) -> None:
    print(f"== {vid}")
    for s in segs:
        if not s.get("enabled", True):
            continue
        tag = "card" if s.get("ocr_matched") else ("memory" if s.get("memory_matched") else "-")
        print(f"   {_hms(s['start'])}-{_hms(s['end'])} [{tag}] {s.get('title')} | {s.get('composer', '')} | {s.get('copyright', '')}")


def _main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="python -m backend.learn_video")
    ap.add_argument("urls", nargs="*")
    ap.add_argument("--rescan", action="store_true", help="re-run over every cached video instead of URLs")
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    from . import song_memory

    if args.rescan:
        for vid, segs in rescan_caches():
            _print(vid, segs)
    elif args.urls:
        for url in args.urls:
            try:
                segs = learn_url(url)
            except Exception as exc:
                print(f"== {url}\n   FAILED: {exc}")
                continue
            _print(url, segs)
    else:
        ap.print_help()
        return 2
    print(song_memory.stats())
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
