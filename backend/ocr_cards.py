from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable

import yt_dlp

_ocr_lock = threading.Lock()
_ocr_engine = None
_cc_converter = None

CREDIT_LINE_RE = re.compile(
    r"(?:"
    r"作曲|作詞|填詞|編曲|監製|譯詞|中譯|主唱|原唱|演唱"
    r"|曲\s*[、/／&及,，\s]{0,3}詞?"
    r"|(?:^|[\s|｜/／])(?:曲|詞|編|監)\s*[:：]"
    r"|(?:music|lyrics|words|written|composed|arranged)\s+by"
    r")",
    re.IGNORECASE,
)

COPYRIGHT_LINE_RE = re.compile(
    r"(?:版權|版权|copyright|©|\(c\)|ccli|all\s+rights\s+reserved)",
    re.IGNORECASE,
)

IGNORE_NOISE_RE = re.compile(
    r"^(?:viutv|o?viutv|viu|chill\s*club|chillclu[A-Za-z0-9?]*|club|lclub|"
    r"hd|live|4k|111+)$",
    re.IGNORECASE,
)


def cleanup_orphan_ocr_temp() -> None:
    """Remove any leftover ytmp3_ocr_* folders in OS temp dir from interrupted runs."""
    tmp_root = Path(tempfile.gettempdir())
    for p in tmp_root.glob("ytmp3_ocr_*"):
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)


def _get_ocr_and_cc():
    global _ocr_engine, _cc_converter
    if _ocr_engine is not None:
        return _ocr_engine, _cc_converter
    with _ocr_lock:
        if _ocr_engine is None:
            from rapidocr_onnxruntime import RapidOCR
            _ocr_engine = RapidOCR(use_cls=False)
            try:
                from opencc import OpenCC
                _cc_converter = OpenCC("s2hk")
            except Exception:
                _cc_converter = None
    return _ocr_engine, _cc_converter


def to_hk_trad(text: str) -> str:
    if not text:
        return ""
    _, cc = _get_ocr_and_cc()
    out = cc.convert(text) if cc else text
    out = out.replace("：", ": ").replace("  ", " ").strip()
    out = re.sub(r":\s+", "：", out)
    return out


def get_stream_video_urls(youtube_url: str) -> tuple[str | None, str | None]:
    """
    Return (low_res_url_480p_avc, high_res_url_1080p_or_720p) in a single metadata lookup.
    480p/360p H.264 is used for rapid keyframe scanning; 1080p/720p is used for precision text reading.
    """
    ydl_opts = {"quiet": True, "no_warnings": True, "noplaylist": True, "skip_download": True}
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(youtube_url, download=False)
        formats = [
            f for f in (info.get("formats") or [])
            if f.get("vcodec") not in (None, "none") and f.get("url") and (f.get("height") or 0) >= 360
        ]
        if not formats:
            u = info.get("url")
            return u, u

        def fmt_pref(f: dict[str, Any], target_h: int) -> tuple[int, int, int]:
            h = int(f.get("height") or 0)
            proto = str(f.get("protocol") or "")
            # HLS m3u8 streams on YouTube are unthrottled on keyframe seeks, whereas single progressive itag=135 gets throttled
            is_fast_seek = 1 if ("m3u8" in proto) else 0
            vcodec = str(f.get("vcodec") or "")
            is_avc = 1 if "avc" in vcodec else 0
            return (is_fast_seek, -abs(h - target_h), is_avc)

        low_candidates = [f for f in formats if 360 <= int(f.get("height") or 0) <= 480] or formats
        hi_candidates = [f for f in formats if 720 <= int(f.get("height") or 0) <= 1080] or formats

        low_best = max(low_candidates, key=lambda f: fmt_pref(f, 480))
        hi_best = max(hi_candidates, key=lambda f: fmt_pref(f, 1080))
        return low_best.get("url"), hi_best.get("url")
    except Exception:
        return None, None


def _grab_cropped_frame(stream_url: str, timestamp: float, out_jpg: Path, quality: int = 2) -> bool:
    cmd = [
        "ffmpeg",
        "-y",
        "-v", "error",
        "-nostdin",
        "-ss", f"{max(0.0, timestamp):.2f}",
        "-i", stream_url,
        "-vf", "crop=iw*0.86:ih*0.75:iw*0.07:ih*0.20",
        "-frames:v", "1",
        "-q:v", str(quality),
        str(out_jpg),
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, timeout=18)
        return res.returncode == 0 and out_jpg.exists() and out_jpg.stat().st_size > 1000
    except Exception:
        return False


def _extract_window_keyframes(stream_url: str, w_start: float, w_end: float, out_dir: Path) -> list[tuple[float, Path]]:
    """Decode ONLY keyframes (-skip_frame nokey) across [w_start, w_end] and return [(timestamp_sec, jpg_path)]."""
    out_dir.mkdir(parents=True, exist_ok=True)
    dur = max(2.0, w_end - w_start)
    cmd = [
        "ffmpeg",
        "-y",
        "-v", "info",
        "-nostdin",
        "-skip_frame", "nokey",
        "-ss", f"{max(0.0, w_start):.2f}",
        "-t", f"{dur:.2f}",
        "-copyts",
        "-i", stream_url,
        "-vf", "showinfo,crop=iw*0.86:ih*0.75:iw*0.07:ih*0.20",
        "-fps_mode", "vfr",
        "-q:v", "3",
        str(out_dir / "kf_%04d.jpg"),
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="ignore", timeout=90)
    except Exception:
        return []

    pts_matches = [float(x) for x in re.findall(r"pts_time:([0-9]+(?:\.[0-9]+)?)", res.stderr or "")]
    files = sorted(out_dir.glob("kf_*.jpg"))
    paired: list[tuple[float, Path]] = []
    for idx, fp in enumerate(files):
        if idx < len(pts_matches):
            ts = pts_matches[idx]
            # Handle streams where pts_time was relative to 0 instead of absolute
            if ts < w_start - 15.0 and w_start > 20.0:
                ts += w_start
        else:
            ts = w_start + idx * 4.5
        paired.append((round(ts, 2), fp))
    return paired


def _group_ocr_lines(ocr_items: list[Any]) -> list[dict[str, Any]]:
    boxes: list[dict[str, Any]] = []
    for item in ocr_items or []:
        pts, raw_txt, conf = item[0], str(item[1] or "").strip(), float(item[2] or 0.0)
        if conf < 0.56 or not raw_txt:
            continue
        txt = to_hk_trad(raw_txt)
        compact = re.sub(r"[\s·•\-_|｜]+", "", txt)
        if not compact or IGNORE_NOISE_RE.match(compact):
            continue
        if re.search(r"chill\s*clu|lclub", compact, re.IGNORECASE):
            continue

        ys = [p[1] for p in pts]
        xs = [p[0] for p in pts]
        y_min, y_max = min(ys), max(ys)
        h = max(8.0, y_max - y_min)
        boxes.append({
            "text": txt,
            "conf": conf,
            "x": min(xs),
            "y": 0.5 * (y_min + y_max),
            "h": h,
        })

    if not boxes:
        return []

    boxes.sort(key=lambda b: b["y"])
    rows: list[list[dict[str, Any]]] = []
    for b in boxes:
        placed = False
        for row in rows:
            avg_y = sum(x["y"] for x in row) / len(row)
            avg_h = sum(x["h"] for x in row) / len(row)
            if abs(b["y"] - avg_y) <= avg_h * 0.62:
                row.append(b)
                placed = True
                break
        if not placed:
            rows.append([b])

    merged_lines: list[dict[str, Any]] = []
    for row in rows:
        row.sort(key=lambda x: x["x"])
        joined = " ".join(x["text"] for x in row).strip()
        avg_h = sum(x["h"] for x in row) / len(row)
        avg_y = sum(x["y"] for x in row) / len(row)
        avg_conf = sum(x["conf"] for x in row) / len(row)
        merged_lines.append({"text": joined, "y": avg_y, "h": avg_h, "conf": avg_conf})
    return merged_lines


def parse_song_card_from_lines(lines: list[dict[str, Any]], res_bonus: float = 0.0) -> dict[str, Any] | None:
    if len(lines) < 2:
        return None

    credit_indices: list[int] = []
    copyright_indices: list[int] = []

    for idx, ln in enumerate(lines):
        txt = ln["text"]
        if COPYRIGHT_LINE_RE.search(txt):
            copyright_indices.append(idx)
        elif CREDIT_LINE_RE.search(txt):
            credit_indices.append(idx)
        elif re.match(r"^曲[、,，/／]\s*[:：]?", txt):
            ln["text"] = re.sub(r"^曲[、,，/／]\s*[:：]?", "曲、詞：", txt)
            credit_indices.append(idx)

    if not credit_indices and not copyright_indices:
        return None

    first_meta_idx = min(credit_indices + copyright_indices)
    header_lines = [ln for ln in lines[:first_meta_idx] if len(re.sub(r"\W+", "", ln["text"])) >= 1]
    if not header_lines:
        return None

    composer_parts: list[str] = []
    performer_from_credit = ""
    for idx in credit_indices:
        raw_c = lines[idx]["text"].strip()
        m_singer = re.match(r"^(?:主唱|演唱|唱)\s*[:：]?\s*(.+)$", raw_c)
        if m_singer:
            performer_from_credit = m_singer.group(1).strip()
            continue
        composer_parts.append(raw_c)

    copyright_parts: list[str] = []
    for idx in copyright_indices:
        raw_cp = lines[idx]["text"].strip()
        cleaned_cp = re.sub(r"^(?:版權|版权|copyright)\s*[:：]?\s*", "", raw_cp, flags=re.IGNORECASE).strip()
        copyright_parts.append(cleaned_cp or raw_cp)

    song_title = header_lines[0]["text"].strip(" 「」『』《》\"'")
    song_title = re.sub(r"^[A-Z0-9\?]{1,5}\s+(?=[\u4e00-\u9fff])", "", song_title).strip()
    song_title = re.sub(r"(?<=[\u4e00-\u9fff])\s+[A-Z0-9\?]{1,4}$", "", song_title).strip()
    card_artist = performer_from_credit

    if len(header_lines) >= 2 and not copyright_indices:
        h0 = header_lines[0]["h"]
        h1 = header_lines[1]["h"]
        cand_artist = header_lines[1]["text"].strip()
        if h1 <= h0 * 0.92 and len(cand_artist) <= 35:
            card_artist = card_artist or cand_artist

    if len(song_title) < 1 or len(song_title) > 60:
        return None

    clean_composer_names: list[str] = []
    for cp in composer_parts:
        val = re.sub(
            r"^(?:曲\s*[、/／&及,，丶]?\s*詞?|作曲|作詞|填詞|編曲|監製|譯詞|[曲詞卜丶、]{1,3})\s*[:：]\s*",
            "",
            cp,
        ).strip(" 、丶:：|｜")
        clean_composer_names.append(cp if len(composer_parts) > 1 else (val or cp))

    composer_str = " / ".join(clean_composer_names)
    copyright_str = " / ".join(copyright_parts)
    avg_conf = sum(ln["conf"] for ln in lines) / len(lines)

    quality_score = (
        res_bonus
        + (2.0 if composer_str else 0.0)
        + (2.5 if copyright_str else 0.0)
        + avg_conf * 3.0
        + min(1.5, len(composer_str) * 0.08)
    )

    return {
        "title": song_title,
        "card_artist": card_artist,
        "composer": composer_str,
        "copyright": copyright_str,
        "is_worship_style": len(copyright_indices) > 0,
        "title_conf": header_lines[0]["conf"] + (0.15 if res_bonus > 0 else 0.0),
        "score": round(quality_score, 3),
    }


def _merge_scan_windows(enabled_segments: list[dict[str, Any]], lead_in_sec: float = 115.0, max_chunk_sec: float = 300.0) -> list[tuple[float, float]]:
    raw_wins: list[tuple[float, float]] = []
    for s in enabled_segments:
        st = max(0.0, float(s.get("start") or 0.0) - lead_in_sec)
        en = float(s.get("end") or 0.0)
        if en > st:
            raw_wins.append((st, en))
    if not raw_wins:
        return []
    raw_wins.sort(key=lambda x: x[0])
    merged: list[tuple[float, float]] = [raw_wins[0]]
    for st, en in raw_wins[1:]:
        prev_st, prev_en = merged[-1]
        if st <= prev_en + 60.0:
            merged[-1] = (prev_st, max(prev_en, en))
        else:
            merged.append((st, en))

    # Split long merged windows into <=300s chunks so parallel connections bypass single-stream throttling
    chunked: list[tuple[float, float]] = []
    for w_st, w_en in merged:
        cur = w_st
        while cur < w_en - 1.0:
            nxt = min(w_en, cur + max_chunk_sec)
            chunked.append((round(cur, 1), round(nxt, 1)))
            cur = nxt
    return chunked


def _cluster_raw_hits(hits: list[tuple[float, dict[str, Any]]]) -> list[list[tuple[float, dict[str, Any]]]]:
    if not hits:
        return []
    hits.sort(key=lambda x: x[0])
    clusters: list[list[tuple[float, dict[str, Any]]]] = [[hits[0]]]
    for ts, card in hits[1:]:
        prev_ts, prev_card = clusters[-1][-1]
        same_title_overlap = bool(set(card["title"]) & set(prev_card["title"]))
        if (ts - prev_ts <= 14.0) or (ts - prev_ts <= 28.0 and same_title_overlap):
            clusters[-1].append((ts, card))
        else:
            clusters.append([(ts, card)])
    return clusters


def _consolidate_cluster(candidates: list[dict[str, Any]]) -> dict[str, Any]:
    """Combine 1080p high-res reads + multi-frame 480p reads to select crispest Title, Composer, and Copyright."""
    best_overall = max(candidates, key=lambda c: c["score"])
    best_title_card = max(candidates, key=lambda c: (c.get("title_conf", 0.0), c["score"]))
    best_comp_card = max(candidates, key=lambda c: (1 if c["composer"] else 0, c["score"], len(c["composer"])))
    best_copy_card = max(candidates, key=lambda c: (1 if c["copyright"] else 0, c["score"], len(c["copyright"])))

    return {
        "title": best_title_card["title"],
        "card_artist": best_overall["card_artist"],
        "composer": best_comp_card["composer"],
        "copyright": best_copy_card["copyright"],
        "is_worship_style": any(c["is_worship_style"] for c in candidates),
        "score": best_overall["score"],
    }


def _assign_events_to_songs_dp(
    enabled_segments: list[dict[str, Any]],
    events: list[dict[str, Any]],
) -> dict[int, dict[str, Any]]:
    """
    Order-preserving global optimal DP assignment between Enabled Songs [0..K-1] and Card Events [0..M-1].
    Handles both mid-song cards AND pre-song prayer transition cards cleanly.
    """
    K = len(enabled_segments)
    M = len(events)
    if K == 0 or M == 0:
        return {}

    def compat(i: int, j: int) -> float:
        st_i = float(enabled_segments[i]["start"])
        en_i = float(enabled_segments[i]["end"])
        prev_en = float(enabled_segments[i - 1]["end"]) if i > 0 else 0.0
        t_j = float(events[j]["timestamp"])

        # 1. Solid interior of Song i (before final 18s transition zone)
        if st_i - 4.0 <= t_j <= max(st_i + 10.0, en_i - 18.0):
            return 100.0 - min(15.0, abs(t_j - (st_i + 20.0)) * 0.02)

        # 2. Pre-song prayer / intro lead-in before Song i starts (including final 18s transition of Song i-1)
        earliest_lead = max(0.0, prev_en - 20.0, st_i - 140.0)
        if earliest_lead <= t_j < st_i:
            return 78.0 - (st_i - t_j) * 0.05

        # 3. Very end of Song i (fallback if card appeared right at closing chorus)
        if en_i - 18.0 < t_j <= en_i + 4.0:
            return 42.0

        return -1e9

    dp = [[0.0] * (M + 1) for _ in range(K + 1)]
    choice = [[0] * (M + 1) for _ in range(K + 1)]  # 0=skip_song, 1=skip_event, 2=match(i,j)

    for i in range(1, K + 1):
        for j in range(1, M + 1):
            # Option 0: leave song i-1 unmatched
            best_v = dp[i - 1][j]
            best_c = 0
            # Option 1: skip event j-1
            if dp[i][j - 1] > best_v:
                best_v = dp[i][j - 1]
                best_c = 1
            # Option 2: match song i-1 with event j-1
            w = compat(i - 1, j - 1)
            if w > 0 and dp[i - 1][j - 1] + w > best_v:
                best_v = dp[i - 1][j - 1] + w
                best_c = 2
            dp[i][j] = best_v
            choice[i][j] = best_c

    matched: dict[int, dict[str, Any]] = {}
    i, j = K, M
    while i > 0 and j > 0:
        c = choice[i][j]
        if c == 2:
            matched[i - 1] = events[j - 1]
            i -= 1
            j -= 1
        elif c == 1:
            j -= 1
        else:
            i -= 1
    return matched


def scan_segments_screen_cards(
    youtube_url: str,
    segments: list[dict[str, Any]],
    channel_name: str = "",
    progress_cb: Callable[[float, str], None] | None = None,
) -> int:
    """
    Two-Stage Coarse-to-Fine Screen Song-Card Recognizer:
      Stage 1: 480p H.264 keyframe-only (-skip_frame nokey) full-window scan -> catches mid-song & pre-song cards.
      Stage 2: 1080p precision re-read on detected card timestamps -> eliminates dense CJK stroke errors (e.g. 應 vs 惠).
      Stage 3: Global DP assignment + targeted 1080p intro fallback for brief 2.5s TV animations (e.g. Chill Club).
      All temporary JPEGs are automatically purged upon exit (0 KB SSD residue).
    """
    cleanup_orphan_ocr_temp()
    enabled_indices = [i for i, s in enumerate(segments) if s.get("enabled", True)]
    if not enabled_indices:
        return 0

    if progress_cb:
        progress_cb(5.0, "正在取得影片串流網址...")

    low_url, hi_url = get_stream_video_urls(youtube_url)
    if not low_url and not hi_url:
        return 0
    low_url = low_url or hi_url
    hi_url = hi_url or low_url
    assert low_url is not None and hi_url is not None

    ocr_engine, _ = _get_ocr_and_cc()
    enabled_segs = [segments[i] for i in enabled_indices]
    windows = _merge_scan_windows(enabled_segs, lead_in_sec=115.0)

    with tempfile.TemporaryDirectory(prefix="ytmp3_ocr_") as tmp_dir:
        tmp_path = Path(tmp_dir)

        # Stage 1: Extract 480p keyframes across music windows concurrently
        if progress_cb:
            progress_cb(12.0, f"正在快掃 {len(windows)} 段音樂區關鍵幀...")

        all_keyframes: list[tuple[float, Path]] = []
        with ThreadPoolExecutor(max_workers=min(8, max(1, len(windows)))) as pool:
            win_futs = {
                pool.submit(_extract_window_keyframes, low_url, w_st, w_en, tmp_path / f"w{idx}"): idx
                for idx, (w_st, w_en) in enumerate(windows)
            }
            for fut in as_completed(win_futs):
                all_keyframes.extend(fut.result())

        all_keyframes.sort(key=lambda x: x[0])
        raw_hits: list[tuple[float, dict[str, Any]]] = []
        total_kf = max(1, len(all_keyframes))

        for k_idx, (ts, kf_path) in enumerate(all_keyframes):
            if progress_cb and k_idx % 10 == 0:
                pct = 25.0 + (k_idx / total_kf) * 45.0
                progress_cb(pct, f"正在掃描關鍵幀字幕卡 ({k_idx}/{total_kf})...")
            raw_ocr, _ = ocr_engine(str(kf_path))
            if not raw_ocr:
                continue
            card = parse_song_card_from_lines(_group_ocr_lines(raw_ocr), res_bonus=0.0)
            if card:
                raw_hits.append((ts, card))

        clusters = _cluster_raw_hits(raw_hits)

        # Stage 2: 1080p High-Res Precision Re-Read on each detected Card Event
        events: list[dict[str, Any]] = []
        if clusters:
            if progress_cb:
                progress_cb(75.0, f"已定位 {len(clusters)} 張歌名卡，正在以 1080p 原畫精讀文字...")

            hi_tasks: dict[Any, tuple[int, Path]] = {}
            with ThreadPoolExecutor(max_workers=6) as pool:
                for c_idx, cl in enumerate(clusters):
                    # Pick 2nd keyframe if available (avoids fade-in translucency on 1st keyframe)
                    pick_ts = cl[1][0] if len(cl) >= 2 else cl[0][0]
                    for sub_i, offset in enumerate((0.0, 1.5)):
                        hp = tmp_path / f"hi_{c_idx}_{sub_i}.jpg"
                        hi_tasks[pool.submit(_grab_cropped_frame, hi_url, pick_ts + offset, hp, 1)] = (c_idx, hp)

                hi_frames: dict[int, list[Path]] = {i: [] for i in range(len(clusters))}
                for fut in as_completed(hi_tasks):
                    c_idx, hp = hi_tasks[fut]
                    if fut.result():
                        hi_frames[c_idx].append(hp)

            for c_idx, cl in enumerate(clusters):
                cands = [card for _, card in cl]
                for hp in hi_frames.get(c_idx, []):
                    r_hi, _ = ocr_engine(str(hp))
                    if r_hi:
                        hi_card = parse_song_card_from_lines(_group_ocr_lines(r_hi), res_bonus=2.5)
                        if hi_card:
                            cands.append(hi_card)
                merged_card = _consolidate_cluster(cands)
                mid_ts = 0.5 * (cl[0][0] + cl[-1][0])
                events.append({"timestamp": mid_ts, "card": merged_card})

        # Stage 3: Global DP matching + short-animation fallback for unmatched segments (e.g. Chill Club 2.5s cards)
        assigned = _assign_events_to_songs_dp(enabled_segs, events)

        unmatched_rel = [rel_i for rel_i in range(len(enabled_segs)) if rel_i not in assigned]
        if unmatched_rel:
            fb_tasks: dict[Any, tuple[int, Path]] = {}
            with ThreadPoolExecutor(max_workers=8) as pool:
                for rel_i in unmatched_rel:
                    st = float(enabled_segs[rel_i]["start"])
                    en = float(enabled_segs[rel_i]["end"])
                    for off_i, off in enumerate((2.5, 5.5, 8.5, 12.0)):
                        if st + off < en - 3.0:
                            fp = tmp_path / f"fb_{rel_i}_{off_i}.jpg"
                            fb_tasks[pool.submit(_grab_cropped_frame, hi_url, st + off, fp, 2)] = (rel_i, fp)

                fb_frames: dict[int, list[Path]] = {r: [] for r in unmatched_rel}
                for fut in as_completed(fb_tasks):
                    rel_i, fp = fb_tasks[fut]
                    if fut.result():
                        fb_frames[rel_i].append(fp)

            for rel_i in unmatched_rel:
                fb_cands: list[dict[str, Any]] = []
                for fp in fb_frames.get(rel_i, []):
                    r_fb, _ = ocr_engine(str(fp))
                    if r_fb:
                        c_fb = parse_song_card_from_lines(_group_ocr_lines(r_fb), res_bonus=2.5)
                        if c_fb:
                            fb_cands.append(c_fb)
                if fb_cands:
                    assigned[rel_i] = {"timestamp": enabled_segs[rel_i]["start"], "card": _consolidate_cluster(fb_cands)}

        enriched_count = 0
        for rel_i, ev in assigned.items():
            seg = segments[enabled_indices[rel_i]]
            best_card = ev["card"]
            seg["title"] = best_card["title"]
            if best_card["composer"]:
                seg["composer"] = best_card["composer"]
            if best_card["copyright"]:
                seg["copyright"] = best_card["copyright"]

            if best_card["is_worship_style"]:
                if best_card["copyright"]:
                    seg["artist"] = best_card["copyright"]
                elif channel_name:
                    seg["artist"] = channel_name
            elif best_card["card_artist"]:
                seg["artist"] = best_card["card_artist"]

            seg["ocr_matched"] = True
            enriched_count += 1

    return enriched_count
