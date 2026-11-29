from __future__ import annotations

import difflib
import re
import shutil
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable

import numpy as np
import yt_dlp

try:
    from .segmenter import HOP_SEC
except Exception:  # pragma: no cover
    HOP_SEC = 0.48

_ocr_lock = threading.Lock()
_ocr_engine = None
_ocr_kind = "none"  # "v5" (rapidocr + PP-OCRv5) or "legacy" (rapidocr_onnxruntime)
_cc_converter = None
_cc_detector = None

# Same location segmenter.py uses for yamnet.onnx
MODELS_DIR = Path(__file__).resolve().parent.parent / "models"
OCR_DET_MODEL = MODELS_DIR / "ch_PP-OCRv5_det_mobile.onnx"
OCR_REC_MODEL = MODELS_DIR / "ch_PP-OCRv5_rec_mobile.onnx"

# Parallel keyframe-window ffmpeg jobs thrash on this machine (8 workers: ~45 s/window and dropped keyframes;
# sequential: ~1 s/window), so scan the windows one at a time.
STAGE1_WORKERS = 1

# Bottom 80% of the frame (20% -> 100% height): the credit line can sit at ~92-97% height.
CARD_CROP = "crop=iw*0.86:ih*0.80:iw*0.07:ih*0.20"

_COPYRIGHT_KEYS = r"版權|版权|copyright|©"
_PERFORMER_KEYS = r"主唱|原唱|演唱"
_CREDIT_KEYS = (
    r"曲\s*[、/／&]\s*詞?|曲詞|作曲|作詞|填詞|譯詞|中譯|粵譯|編曲|監製"
    r"|(?:music|lyrics|words|written|composed|arranged)\s+by"
    # lone 曲/詞 only count at line start / after whitespace or punctuation / before a colon
    r"|(?:^|(?<=[\s|｜/／、,，;；]))[曲詞](?![\u4e00-\u9fff])"
    r"|[曲詞調](?=\s*[:：])"
)
KEY_RE = re.compile(
    rf"(?P<copy>{_COPYRIGHT_KEYS})|(?P<perf>{_PERFORMER_KEYS})|(?P<cred>{_CREDIT_KEYS})",
    re.IGNORECASE,
)

COPYRIGHT_LINE_RE = re.compile(
    r"(?:版權|版权|copyright|©|\(c\)|ccli|all\s+rights\s+reserved)",
    re.IGNORECASE,
)

# Generic broadcast / logo noise only. Channel-specific logo text is filtered via channel_name.
IGNORE_NOISE_RE = re.compile(
    r"^(?:viutv|o?viutv|viu|chill\s*club|chillclu[A-Za-z0-9?]*|club|lclub|"
    r"hd|live|4k|111+)$",
    re.IGNORECASE,
)

_VALUE_STRIP = " 　	:：|｜、丶！!；;,，.。"
_KEEP_CHAR = ""  # private-use placeholder, untouched by OpenCC
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def cleanup_orphan_ocr_temp() -> None:
    """Remove any leftover ytmp3_ocr_* folders in OS temp dir from interrupted runs."""
    tmp_root = Path(tempfile.gettempdir())
    for p in tmp_root.glob("ytmp3_ocr_*"):
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)


def _build_engine():
    """Return (engine, kind). Prefer rapidocr + bundled PP-OCRv5 models; fall back to rapidocr_onnxruntime."""
    try:
        from rapidocr import ModelType, OCRVersion, RapidOCR

        if not (OCR_DET_MODEL.exists() and OCR_REC_MODEL.exists()):
            raise FileNotFoundError("bundled PP-OCRv5 models missing in models/")
        engine = RapidOCR(params={
            "Global.use_cls": False,
            "Global.log_level": "error",
            "Det.ocr_version": OCRVersion.PPOCRV5,
            "Det.model_type": ModelType.MOBILE,
            "Det.model_path": str(OCR_DET_MODEL),
            "Det.limit_type": "max",
            "Det.limit_side_len": 1280,
            "Rec.ocr_version": OCRVersion.PPOCRV5,
            "Rec.model_type": ModelType.MOBILE,
            "Rec.model_path": str(OCR_REC_MODEL),
        })
        return engine, "v5"
    except Exception:
        from rapidocr_onnxruntime import RapidOCR as LegacyRapidOCR
        return LegacyRapidOCR(use_cls=False), "legacy"


def _get_ocr_and_cc():
    global _ocr_engine, _ocr_kind, _cc_converter, _cc_detector
    if _ocr_engine is not None:
        return _ocr_engine, _cc_converter
    with _ocr_lock:
        if _ocr_engine is None:
            engine, kind = _build_engine()
            try:
                from opencc import OpenCC
                _cc_converter = OpenCC("s2hk")
                _cc_detector = OpenCC("s2t")
            except Exception:
                _cc_converter = None
                _cc_detector = None
            _ocr_kind = kind
            _ocr_engine = engine
    return _ocr_engine, _cc_converter


def _run_ocr(path: str | Path) -> list[tuple[Any, str, float]]:
    """Run OCR on an image and normalise either engine to [(box_points, text, score), ...]."""
    engine, _ = _get_ocr_and_cc()
    if _ocr_kind == "v5":
        res = engine(str(path))
        txts = getattr(res, "txts", None)
        boxes = getattr(res, "boxes", None)
        scores = getattr(res, "scores", None)
        if not txts or boxes is None or scores is None:
            return []
        return [(boxes[i].tolist(), str(txts[i]), float(scores[i])) for i in range(len(txts))]
    raw, _ = engine(str(path))
    return [(b, str(t), float(c)) for b, t, c in (raw or [])]


def to_hk_trad(text: str) -> str:
    if not text:
        return ""
    _, cc = _get_ocr_and_cc()
    out = text
    # PP-OCRv5 already outputs Traditional; only convert when simplified-only characters are present.
    # 祢 (the Christian "You") is valid in HK Traditional text but OpenCC maps it to 禰, so protect it.
    masked = text.replace("祢", _KEEP_CHAR)
    if cc and _cc_detector and _cc_detector.convert(masked) != masked:
        out = cc.convert(masked).replace(_KEEP_CHAR, "祢")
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
        "-vf", CARD_CROP,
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
        "-vf", f"showinfo,{CARD_CROP}",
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


def _is_channel_noise(compact: str, channel_name: str) -> bool:
    """True if a box is just the channel's own logo / watermark text."""
    ch = re.sub(r"\s+", "", (channel_name or "").lower())
    if not ch:
        return False
    c = compact.lower()
    # Only the box-is-part-of-channel-name direction: a longer box that merely *contains* the
    # channel name (e.g. "版權：<channel>") is real card content and must be kept.
    if len(c) >= 2 and c in ch:
        return True
    # Logo boxes made only of channel-name fragments: strip channel words and channel CJK characters; nothing left => noise
    if len(c) <= 12:
        rest = c
        for word in re.findall(r"[a-z0-9]{2,}", (channel_name or "").lower()):  # words BEFORE space removal
            rest = rest.replace(word, "")
        ch_cjk = set(_CJK_RE.findall(ch))
        rest = "".join(x for x in rest if x not in ch_cjk)
        if rest != c and not rest:
            return True
    return False


def _group_ocr_lines(ocr_items: list[Any], channel_name: str = "") -> list[dict[str, Any]]:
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
        if _is_channel_noise(compact, channel_name):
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


def _is_logo_noise_line(txt: str) -> bool:
    """Very short Latin junk with no CJK (stray logo reads like 'rodn', 'pu05').
    Short real words such as 'Amen' / 'HOPE' (Capitalised or ALL CAPS letters) are kept."""
    if _CJK_RE.search(txt):
        return False
    alnum = re.sub(r"[^A-Za-z0-9]+", "", txt)
    if len(alnum) > 5:
        return False
    return not re.fullmatch(r"[A-Z][a-z]{1,4}|[A-Z]{2,5}", alnum)


def _split_meta_fields(txt: str) -> list[tuple[str, str, str]]:
    """Split a meta line into [(kind, key, value)] by credit/copyright/performer keys."""
    matches = list(KEY_RE.finditer(txt))
    fields: list[tuple[str, str, str]] = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(txt)
        kind = "copy" if m.group("copy") else ("perf" if m.group("perf") else "cred")
        key = re.sub(r"\s+", "", m.group(0))
        if kind == "cred" and re.fullmatch(r"曲[、/／&]詞?|曲詞", key):
            key = "曲、詞"
        val = txt[m.end():end].strip(_VALUE_STRIP)
        fields.append((kind, key, val))
    return fields


def _select_header_lines(lines: list[dict[str, Any]], first_meta_idx: int) -> list[dict[str, Any]]:
    """Header lines (top to bottom) that are vertically contiguous with the credit block.
    Walk upward from the first meta line; accept a line only while the vertical gap to the line
    below it is <= ~2x the average line height (so stray lyric lines higher up are ignored)."""
    cands = [
        ln for ln in lines[:first_meta_idx]
        if len(re.sub(r"\W+", "", ln["text"])) >= 1 and not _is_logo_noise_line(ln["text"])
    ]
    below = lines[first_meta_idx]
    picked: list[dict[str, Any]] = []
    for ln in reversed(cands):
        avg_h = 0.5 * (float(ln["h"]) + float(below["h"]))
        if float(below["y"]) - float(ln["y"]) > 2.0 * avg_h:
            break
        picked.append(ln)
        below = ln
    picked.reverse()
    return picked


def parse_song_card_from_lines(lines: list[dict[str, Any]], res_bonus: float = 0.0) -> dict[str, Any] | None:
    if len(lines) < 2:
        return None

    meta_fields: dict[int, list[tuple[str, str, str]]] = {}
    for idx, ln in enumerate(lines):
        if _is_logo_noise_line(ln["text"]):
            continue
        fields = _split_meta_fields(ln["text"])
        if fields:
            meta_fields[idx] = fields
        elif COPYRIGHT_LINE_RE.search(ln["text"]):
            meta_fields[idx] = [("copy", "", ln["text"].strip())]

    if not meta_fields:
        return None

    first_meta_idx = min(meta_fields)
    header_lines = _select_header_lines(lines, first_meta_idx)
    if not header_lines:
        return None

    credits: list[tuple[str, str]] = []
    copyright_parts: list[str] = []
    performer_from_credit = ""
    has_copyright = False
    for idx in sorted(meta_fields):
        for kind, key, val in meta_fields[idx]:
            if kind == "copy":
                has_copyright = True
            if not val:
                continue
            if kind == "copy":
                copyright_parts.append(val)
            elif kind == "perf":
                performer_from_credit = performer_from_credit or val
            else:
                credits.append((key, val))

    song_title = header_lines[0]["text"].strip(" 「」『』《》\"'")
    song_title = re.sub(r"^[A-Z0-9\?]{1,5}\s+(?=[\u4e00-\u9fff])", "", song_title).strip()
    song_title = re.sub(r"(?<=[\u4e00-\u9fff])\s+[A-Z0-9\?]{1,4}$", "", song_title).strip()
    card_artist = performer_from_credit

    if len(header_lines) >= 2 and not has_copyright:
        h0 = header_lines[0]["h"]
        h1 = header_lines[1]["h"]
        cand_artist = header_lines[1]["text"].strip()
        if h1 <= h0 * 0.92 and len(cand_artist) <= 35:
            card_artist = card_artist or cand_artist

    if len(song_title) < 1 or len(song_title) > 60:
        return None

    if len(credits) == 1:
        composer_str = credits[0][1]
    else:
        composer_str = " / ".join(f"{k}：{v}" for k, v in credits)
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
        "is_worship_style": has_copyright,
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


def _vote(candidates: list[dict[str, Any]], field: str) -> str:
    """Group identical (normalised) values, weight by candidate score; tie -> longer string."""
    groups: dict[str, dict[str, Any]] = {}
    for c in candidates:
        val = str(c.get(field) or "").strip()
        key = re.sub(r"[\W_]+", "", val).lower()
        if not key:
            continue
        sc = float(c.get("score", 0.0))
        g = groups.setdefault(key, {"sum": 0.0, "best": val, "best_score": float("-inf")})
        g["sum"] += sc
        if sc > g["best_score"]:
            g["best_score"] = sc
            g["best"] = val
    if not groups:
        return ""
    best = max(groups.values(), key=lambda g: (round(g["sum"], 6), len(g["best"])))
    return best["best"]


def _consolidate_cluster(candidates: list[dict[str, Any]]) -> dict[str, Any]:
    """Vote across 1080p high-res reads + multi-frame 480p reads for Title, Composer and Copyright."""
    best_overall = max(candidates, key=lambda c: c["score"])
    return {
        "title": _vote(candidates, "title") or best_overall["title"],
        "card_artist": best_overall["card_artist"],
        "composer": _vote(candidates, "composer"),
        "copyright": _vote(candidates, "copyright"),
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


# ---------------------------------------------------------------------------
# Card-guided boundary refinement (pure helpers, no I/O)
# ---------------------------------------------------------------------------

SPLIT_MIN_HEAD_SEC = 75.0   # a new card must be >75 s after the segment start ...
SPLIT_MIN_TAIL_SEC = 60.0   # ... and >60 s before its end to justify a split
VALLEY_LOOKBACK_SEC = 75.0
SAME_TITLE_MERGE_GAP_SEC = 45.0
CONTINUATION_MAX_GAP_SEC = 180.0
CONTINUATION_MERGE_GAP_SEC = 45.0


def _norm_title(title: Any) -> str:
    return re.sub(r"[\W_]+", "", str(title or "")).lower()


def _enabled_idx(segments: list[dict[str, Any]]) -> list[int]:
    return [i for i, s in enumerate(segments) if s.get("enabled", True)]


def find_valley_cut(analysis: dict[str, Any] | None, lo: float, hi: float, hop: float = 0.48) -> float | None:
    """Time of the quietest / least-singing frame in [lo, hi] (lightly smoothed), or None."""
    if not analysis or hi <= lo:
        return None
    try:
        sing = np.asarray(analysis["singing"], dtype=float)
        rms = np.asarray(analysis["rms_db"], dtype=float)
    except Exception:
        return None
    n = min(sing.size, rms.size)
    if n < 4:
        return None
    sing, rms = sing[:n], rms[:n]
    p5, p95 = np.percentile(rms, 5), np.percentile(rms, 95)
    rms_n = np.clip((rms - p5) / max(1e-6, p95 - p5), 0.0, 1.0)
    score = sing + rms_n
    k = 5
    score = np.convolve(np.pad(score, (k // 2, k // 2), mode="edge"), np.ones(k) / k, mode="valid")
    a = max(0, int(lo / hop))
    b = min(n, int(hi / hop) + 1)
    if b - a < 1:
        return None
    return float((a + int(np.argmin(score[a:b]))) * hop + hop / 2)


def split_segments_at_cards(
    segments: list[dict[str, Any]],
    events: list[dict[str, Any]],
    analysis: dict[str, Any] | None = None,
    hop: float = 0.48,
) -> int:
    """Split enabled segments (in place) at card events whose title differs from the previous event's.
    Returns the number of splits made."""
    evs = sorted(events, key=lambda e: float(e.get("first_ts", e["timestamp"])))
    n_split = 0
    for k, ev in enumerate(evs):
        if k == 0:
            continue  # nothing earlier to differ from
        t = float(ev.get("first_ts", ev["timestamp"]))
        if _norm_title(ev["card"]["title"]) == _norm_title(evs[k - 1]["card"]["title"]):
            continue
        for idx, s in enumerate(segments):
            if not s.get("enabled", True):
                continue
            st, en = float(s["start"]), float(s["end"])
            if not (st + SPLIT_MIN_HEAD_SEC < t < en - SPLIT_MIN_TAIL_SEC):
                continue
            cut = find_valley_cut(analysis, t - VALLEY_LOOKBACK_SEC, t - 2.0, hop)
            if cut is None:
                cut = t - 15.0
            cut = min(max(cut, st + 5.0), en - 5.0)
            left = dict(s)
            right = dict(s)
            left["end"] = round(cut, 1)
            right["start"] = round(cut, 1)
            for h in (left, right):
                h["enabled"] = True
                h["kind"] = "song"
                h["source"] = "ai_card_split"
            segments[idx:idx + 1] = [left, right]
            n_split += 1
            break
    return n_split


def merge_same_title_neighbours(segments: list[dict[str, Any]], max_gap: float = SAME_TITLE_MERGE_GAP_SEC) -> int:
    """Merge consecutive enabled card-titled segments with identical normalised title and a small gap."""
    merged = 0
    while True:
        en = _enabled_idx(segments)
        hit = None
        for a, b in zip(en, en[1:]):
            A, B = segments[a], segments[b]
            if not (A.get("ocr_matched") and B.get("ocr_matched")):
                continue
            if not _norm_title(A.get("title")) or _norm_title(A.get("title")) != _norm_title(B.get("title")):
                continue
            if float(B["start"]) - float(A["end"]) <= max_gap:
                hit = (a, b)
                break
        if not hit:
            return merged
        a, b = hit
        A, B = segments[a], segments[b]
        A["end"] = B["end"]
        for f in ("composer", "copyright"):
            if not A.get(f) and B.get(f):
                A[f] = B[f]
        del segments[b]
        merged += 1


def _is_lyric_line(text: str) -> bool:
    if KEY_RE.search(text) or COPYRIGHT_LINE_RE.search(text):
        return False
    return len(_CJK_RE.findall(text)) >= 4 or len(re.findall(r"[A-Za-z]", text)) >= 12


def _lyric_set(frame_texts: list[tuple[float, list[str]]], t0: float, t1: float) -> set[str]:
    out: set[str] = set()
    for ts, lines in frame_texts:
        if t0 <= ts <= t1:
            for ln in lines:
                if _is_lyric_line(ln):
                    norm = re.sub(r"[\W_]+", "", ln).lower()
                    if norm:
                        out.add(norm)
    return out


def lyric_lines_match(a: str, b: str) -> bool:
    if a == b:
        return True
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    if len(short) >= 6 and short in long_:
        return True
    sm = difflib.SequenceMatcher(None, a, b)
    return sm.real_quick_ratio() >= 0.8 and sm.quick_ratio() >= 0.8 and sm.ratio() >= 0.8


def lyrics_overlap(set_a: set[str], set_b: set[str]) -> bool:
    for x in set_b:
        for y in set_a:
            if lyric_lines_match(y, x):
                return True
    return False


def apply_continuations(
    segments: list[dict[str, Any]],
    frame_texts: list[tuple[float, list[str]]],
    max_gap: float = CONTINUATION_MAX_GAP_SEC,
    merge_gap: float = CONTINUATION_MERGE_GAP_SEC,
) -> int:
    """Untitled segment B following titled A that shares on-screen lyric lines with A is the same song.
    Gap <= merge_gap: merge B into A; otherwise copy A's metadata onto B."""
    n = 0
    i = 0
    while True:
        en = _enabled_idx(segments)
        if i >= len(en) - 1:
            return n
        a, b = en[i], en[i + 1]
        A, B = segments[a], segments[b]
        if B.get("ocr_matched") or not A.get("ocr_matched") or not A.get("title"):
            i += 1
            continue
        gap = float(B["start"]) - float(A["end"])
        if gap > max_gap:
            i += 1
            continue
        la = _lyric_set(frame_texts, float(A["start"]), float(A["end"]))
        lb = _lyric_set(frame_texts, float(B["start"]), float(B["end"]))
        if not (la and lb and lyrics_overlap(la, lb)):
            i += 1
            continue
        n += 1
        if gap <= merge_gap:
            A["end"] = B["end"]
            del segments[b]
            # stay on the same A: it may absorb the next segment too
        else:
            for f in ("title", "composer", "copyright", "artist"):
                if A.get(f):
                    B[f] = A[f]
            B["ocr_matched"] = True
            B["source"] = "ai_continuation"
            i += 1


def carry_over_ocr_info(old_segments: list[dict[str, Any]], new_segments: list[dict[str, Any]]) -> int:
    """Copy OCR titles from old segments onto re-split new ones (best overlap >= 50% of the new duration)."""
    olds = [o for o in old_segments or [] if o.get("ocr_matched")]
    n = 0
    for s in new_segments:
        if not s.get("enabled", True):
            continue
        st, en = float(s["start"]), float(s["end"])
        dur = en - st
        if dur <= 0:
            continue
        best, best_ov = None, 0.0
        for o in olds:
            ov = min(en, float(o["end"])) - max(st, float(o["start"]))
            if ov > best_ov:
                best, best_ov = o, ov
        if best is not None and best_ov >= 0.5 * dur:
            for f in ("title", "composer", "copyright", "artist"):
                if best.get(f) is not None:
                    s[f] = best[f]
            s["ocr_matched"] = True
            n += 1
    return n


def scan_segments_screen_cards(
    youtube_url: str,
    segments: list[dict[str, Any]],
    channel_name: str = "",
    progress_cb: Callable[[float, str], None] | None = None,
    analysis: dict[str, Any] | None = None,
) -> int:
    """
    Two-Stage Coarse-to-Fine Screen Song-Card Recognizer:
      Stage 1: 480p H.264 keyframe-only (-skip_frame nokey) full-window scan -> catches mid-song & pre-song cards.
      Stage 2: 1080p precision re-read on detected card timestamps -> eliminates dense CJK stroke errors (e.g. 應 vs 惠).
      Stage 3: Global DP assignment + targeted 1080p intro fallback for brief 2.5s TV animations (e.g. Chill Club).
      Stage 4 (only when >=2 cards were found): card-guided boundary refinement - split at new cards,
      merge same-title neighbours, and continue titles across lyric-matching untitled segments.
      `segments` may be modified IN PLACE (items inserted / deleted).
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

    _get_ocr_and_cc()
    enabled_segs = [segments[i] for i in enabled_indices]
    windows = _merge_scan_windows(enabled_segs, lead_in_sec=115.0)

    with tempfile.TemporaryDirectory(prefix="ytmp3_ocr_") as tmp_dir:
        tmp_path = Path(tmp_dir)

        # Stage 1: Extract 480p keyframes across music windows concurrently
        if progress_cb:
            progress_cb(12.0, f"正在快掃 {len(windows)} 段音樂區關鍵幀...")

        all_keyframes: list[tuple[float, Path]] = []
        with ThreadPoolExecutor(max_workers=min(STAGE1_WORKERS, max(1, len(windows)))) as pool:
            win_futs = {
                pool.submit(_extract_window_keyframes, low_url, w_st, w_en, tmp_path / f"w{idx}"): idx
                for idx, (w_st, w_en) in enumerate(windows)
            }
            failed_wins: list[tuple[float, float, int]] = []
            for fut in as_completed(win_futs):
                kfs = fut.result()
                if kfs:
                    all_keyframes.extend(kfs)
                else:
                    w_st, w_en = windows[win_futs[fut]]
                    failed_wins.append((w_st, w_en, win_futs[fut]))
        # Remote streams occasionally time out under parallel load: retry empty windows once (sequentially-ish)
        if failed_wins:
            with ThreadPoolExecutor(max_workers=min(3, len(failed_wins))) as pool:
                retry = [
                    pool.submit(_extract_window_keyframes, low_url, w_st, w_en, tmp_path / f"r{idx}")
                    for w_st, w_en, idx in failed_wins
                ]
                for fut in retry:
                    all_keyframes.extend(fut.result())

        all_keyframes.sort(key=lambda x: x[0])
        raw_hits: list[tuple[float, dict[str, Any]]] = []
        frame_texts: list[tuple[float, list[str]]] = []
        total_kf = max(1, len(all_keyframes))

        for k_idx, (ts, kf_path) in enumerate(all_keyframes):
            if progress_cb and k_idx % 10 == 0:
                pct = 25.0 + (k_idx / total_kf) * 45.0
                progress_cb(pct, f"正在掃描關鍵幀字幕卡 ({k_idx}/{total_kf})...")
            raw_ocr = _run_ocr(kf_path)
            if not raw_ocr:
                continue
            grouped = _group_ocr_lines(raw_ocr, channel_name)
            card = parse_song_card_from_lines(grouped, res_bonus=0.0)
            if card:
                raw_hits.append((ts, card))
            elif grouped:
                frame_texts.append((ts, [ln["text"] for ln in grouped]))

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
                    r_hi = _run_ocr(hp)
                    if r_hi:
                        hi_card = parse_song_card_from_lines(_group_ocr_lines(r_hi, channel_name), res_bonus=2.5)
                        if hi_card:
                            cands.append(hi_card)
                merged_card = _consolidate_cluster(cands)
                mid_ts = 0.5 * (cl[0][0] + cl[-1][0])
                events.append({
                    "timestamp": mid_ts,
                    "first_ts": cl[0][0],
                    "last_ts": cl[-1][0],
                    "card": merged_card,
                })

        # Stage 3a: card-guided splitting of segments (card-driven videos only)
        card_driven = len(events) >= 2
        if card_driven:
            for s_ in segments:
                if s_.get("enabled", True):
                    s_.pop("ocr_matched", None)
            if split_segments_at_cards(segments, events, analysis, HOP_SEC):
                enabled_indices = [i for i, s_ in enumerate(segments) if s_.get("enabled", True)]
                enabled_segs = [segments[i] for i in enabled_indices]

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
                    r_fb = _run_ocr(fp)
                    if r_fb:
                        c_fb = parse_song_card_from_lines(_group_ocr_lines(r_fb, channel_name), res_bonus=2.5)
                        if c_fb:
                            fb_cands.append(c_fb)
                if fb_cands:
                    assigned[rel_i] = {"timestamp": enabled_segs[rel_i]["start"], "card": _consolidate_cluster(fb_cands)}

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

    if not card_driven:
        return len(assigned)
    merge_same_title_neighbours(segments)
    apply_continuations(segments, frame_texts)
    return sum(1 for s_ in segments if s_.get("enabled", True) and s_.get("ocr_matched"))
