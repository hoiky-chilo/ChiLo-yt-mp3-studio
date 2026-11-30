from __future__ import annotations

import contextlib
import difflib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable

import numpy as np
import yt_dlp

from .ytdl_opts import base_ydl_opts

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


_ACTIVE_TMP_DIRS: set[str] = set()
_active_tmp_lock = threading.Lock()
ORPHAN_TMP_MIN_AGE_SEC = 6 * 3600


@contextlib.contextmanager
def _registered_tmp(tmp_dir: str):
    """Mark an OCR temp folder as in use so cleanup_orphan_ocr_temp() leaves it alone."""
    key = str(Path(tmp_dir).resolve())
    with _active_tmp_lock:
        _ACTIVE_TMP_DIRS.add(key)
    try:
        yield
    finally:
        with _active_tmp_lock:
            _ACTIVE_TMP_DIRS.discard(key)


def cleanup_orphan_ocr_temp() -> None:
    """Remove leftover ytmp3_ocr_* folders in OS temp dir from interrupted runs.
    Runs from the frequently polled status endpoint, so it must never touch a folder a scan is still
    using: folders registered as active in this process, and any folder younger than 6 h (a scan in
    another process), are kept."""
    tmp_root = Path(tempfile.gettempdir())
    now = time.time()
    with _active_tmp_lock:
        active = set(_ACTIVE_TMP_DIRS)
    for p in tmp_root.glob("ytmp3_ocr_*"):
        try:
            if not p.is_dir() or str(p.resolve()) in active:
                continue
            if now - p.stat().st_mtime < ORPHAN_TMP_MIN_AGE_SEC:
                continue
        except OSError:
            continue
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
        # Pass the stage switches explicitly: rapidocr remembers use_det/use_rec from the previous call
        res = engine(str(path), use_det=True, use_cls=False, use_rec=True)
        txts = getattr(res, "txts", None)
        boxes = getattr(res, "boxes", None)
        scores = getattr(res, "scores", None)
        if not txts or boxes is None or scores is None:
            return []
        return [(boxes[i].tolist(), str(txts[i]), float(scores[i])) for i in range(len(txts))]
    raw, _ = engine(str(path))
    return [(b, str(t), float(c)) for b, t, c in (raw or [])]


TITLE_PROBE_HALF_WIDTHS = (1.5, 2.5, 4.0)  # in credit-line heights, centred on the credit block
TITLE_PROBE_MIN_CONF = 0.85


def _probe_missing_title(path: str | Path, raw: list[tuple[Any, str, float]]) -> tuple[Any, str, float] | None:
    """Very short titles (e.g. the one-character 「信」) on a busy stage background are often missed by
    full-frame text detection. When a credit/copyright block has no text line just above it, re-run OCR
    on narrow strips centred above the block (titles are centred over the credits).
    Among confident CJK reads the longest wins, so a narrow strip cannot truncate a longer title."""
    if _ocr_kind != "v5" or not raw:
        return None
    meta = [b for b, t, c in raw if c >= 0.56 and KEY_RE.search(t)]
    if not meta:
        return None
    top = min(p[1] for b in meta for p in b)
    m_bot = max(p[1] for b in meta for p in b)
    m_box = min(meta, key=lambda b: min(p[1] for p in b))
    h = max(8.0, max(p[1] for p in m_box) - min(p[1] for p in m_box))
    # Horizontal extent of the whole credit block (incl. value boxes split off from their keys)
    block = [b for b, _, _ in raw if min(p[1] for p in b) >= top - 0.5 * h and max(p[1] for p in b) <= m_bot + 0.5 * h]
    xs = [p[0] for b in block for p in b]
    cx = 0.5 * (min(xs) + max(xs))
    for b, _, _ in raw:  # something already sits just above the credits -> nothing to probe
        if any(b is blk for blk in block):
            continue
        y_bot = max(p[1] for p in b)
        bx0, bx1 = min(p[0] for p in b), max(p[0] for p in b)
        # any text overlapping the probe strip (top - 2.4h .. top - 0.15h)
        above = min(p[1] for p in b) < top - 0.15 * h and y_bot > top - 2.4 * h
        if above and bx0 <= cx + 6 * h and bx1 >= cx - 6 * h:
            return None
    try:
        from PIL import Image

        engine, _ = _get_ocr_and_cc()
        with Image.open(str(path)) as im:
            img = im.convert("RGB")
        y0, y1 = max(0.0, top - 2.4 * h), max(0.0, top - 0.15 * h)
        if y1 - y0 < 8:
            return None
        best: tuple[Any, str, float] | None = None
        for half in TITLE_PROBE_HALF_WIDTHS:
            x0, x1 = max(0.0, cx - half * h), min(float(img.width), cx + half * h)
            arr = np.array(img.crop((int(x0), int(y0), int(x1), int(y1))))
            res = engine(arr, use_det=True, use_cls=False, use_rec=True)
            if not getattr(res, "txts", None):
                res = engine(arr, use_det=False, use_cls=False, use_rec=True)
            txts, scores = getattr(res, "txts", None), getattr(res, "scores", None)
            if not txts or scores is None:
                continue
            for txt, conf in zip(txts, scores):
                txt, conf = str(txt).strip(), float(conf)
                if conf < TITLE_PROBE_MIN_CONF or not (1 <= len(txt) <= 12 and len(_CJK_RE.findall(txt)) == len(txt)):
                    continue
                if best is None or len(txt) > len(best[1]) or (len(txt) == len(best[1]) and conf > best[2]):
                    best = ([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], txt, conf)
        return best
    except Exception:
        return None


def _ocr_frame(path: str | Path) -> list[tuple[Any, str, float]]:
    """OCR one card-region frame, plus a targeted re-read for a missing short title."""
    raw = _run_ocr(path)
    probed = _probe_missing_title(path, raw)
    if probed is not None:
        raw = raw + [probed]
    return raw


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


def pick_stream_urls(info: dict[str, Any]) -> tuple[str | None, str | None]:
    """Choose (low_res_url_480p_avc, high_res_url_1080p_or_720p) from an extracted yt-dlp info dict."""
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


STREAMS_CACHE_NAME = "streams.json"
STREAM_DEFAULT_TTL_SEC = 4 * 3600
STREAM_EXPIRY_MARGIN_SEC = 600


def _url_expire_epoch(url: str | None) -> float | None:
    if not url:
        return None
    try:
        vals = urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("expire")
        return float(vals[0]) if vals else None
    except Exception:
        return None


def save_stream_cache(cache_dir: Path, info: dict[str, Any]) -> None:
    """Persist the picked stream URLs (+ expiry) so later scans need no second YouTube extractor call."""
    low, hi = pick_stream_urls(info)
    if not low and not hi:
        return
    low = low or hi
    hi = hi or low
    exps = [e for e in (_url_expire_epoch(low), _url_expire_epoch(hi)) if e is not None]
    expire = (min(exps) - STREAM_EXPIRY_MARGIN_SEC) if exps else (time.time() + STREAM_DEFAULT_TTL_SEC)
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    _atomic_write_json(cache_dir / STREAMS_CACHE_NAME, {"low": low, "hi": hi, "expire": expire})


def _load_stream_cache(cache_dir: Path) -> tuple[str, str] | None:
    try:
        data = json.loads((Path(cache_dir) / STREAMS_CACHE_NAME).read_text(encoding="utf-8"))
        if float(data["expire"]) > time.time() and data.get("low") and data.get("hi"):
            return str(data["low"]), str(data["hi"])
    except Exception:
        pass
    return None


def _atomic_write_json(path: Path, data: Any) -> None:
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def get_stream_video_urls(youtube_url: str, cache_dir: Path | None = None) -> tuple[str | None, str | None]:
    """
    Return (low_res_url_480p_avc, high_res_url_1080p_or_720p) in a single metadata lookup.
    480p/360p H.264 is used for rapid keyframe scanning; 1080p/720p is used for precision text reading.
    If cache_dir holds an unexpired streams.json it is used instead of contacting YouTube.
    """
    if cache_dir is not None:
        cached = _load_stream_cache(cache_dir)
        if cached:
            return cached
    ydl_opts = {**base_ydl_opts(), "skip_download": True}
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(youtube_url, download=False)
        low, hi = pick_stream_urls(info)
        if cache_dir is not None and (low or hi):
            try:
                save_stream_cache(cache_dir, info)
            except Exception:
                pass
        return low, hi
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
CONTINUATION_EDGE_TRIM_SEC = 15.0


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
        # Ignore lyrics near the A|B boundary: an audio cut a few seconds late puts B's first slide inside A
        la = _lyric_set(frame_texts, float(A["start"]), float(A["end"]) - CONTINUATION_EDGE_TRIM_SEC)
        lb = _lyric_set(frame_texts, float(B["start"]) + CONTINUATION_EDGE_TRIM_SEC, float(B["end"]))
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


OCR_CACHE_NAME = "ocr_frames.json"
OCR_CACHE_VERSION = 2  # v2: short-title probe results are part of the cached OCR
MIN_PIECE_SEC = 3.0


def subtract_intervals(
    windows: list[tuple[float, float]],
    covered: list[tuple[float, float]],
    min_piece: float = MIN_PIECE_SEC,
) -> list[tuple[float, float]]:
    """Parts of `windows` not inside `covered`. Windows untouched by `covered` are kept whole;
    leftover pieces of partially covered windows shorter than `min_piece` are dropped."""
    cov = sorted((float(a), float(b)) for a, b in covered)
    out: list[tuple[float, float]] = []
    for w_st, w_en in windows:
        pieces = [(float(w_st), float(w_en))]
        touched = False
        for c_st, c_en in cov:
            nxt: list[tuple[float, float]] = []
            for a, b in pieces:
                if c_en <= a or c_st >= b:
                    nxt.append((a, b))
                    continue
                touched = True
                if c_st > a:
                    nxt.append((a, c_st))
                if c_en < b:
                    nxt.append((c_en, b))
            pieces = nxt
        if not touched:
            out.append((float(w_st), float(w_en)))
        else:
            out.extend((a, b) for a, b in pieces if b - a >= min_piece)
    return out


def _merge_intervals(ivs: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out: list[list[float]] = []
    for a, b in sorted(ivs):
        if out and a <= out[-1][1] + 0.01:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def _ocr_to_json(raw: list[Any]) -> list[Any]:
    return [
        [[[float(p[0]), float(p[1])] for p in box], str(txt), float(conf)]
        for box, txt, conf in (raw or [])
    ]


def _ocr_from_json(data: list[Any]) -> list[tuple[Any, str, float]]:
    return [(box, txt, float(conf)) for box, txt, conf in data]


def _ocr_engine_id() -> str:
    return f"{_ocr_kind}|{OCR_DET_MODEL.name}|{OCR_REC_MODEL.name}|{CARD_CROP}"


class _OcrFrameCache:
    """Per-video JSON cache of raw OCR results. Any error only disables caching; never raises."""

    def __init__(self, cache_dir: Path | None):
        self.path: Path | None = Path(cache_dir) / OCR_CACHE_NAME if cache_dir is not None else None
        self.engine = _ocr_engine_id()
        self.low_windows: list[tuple[float, float]] = []
        self.low_frames: dict[float, list[Any]] = {}
        self.hi: dict[str, list[Any]] = {}
        if self.path is None:
            return
        try:
            if self.path.exists():
                d = json.loads(self.path.read_text(encoding="utf-8"))
                if d.get("v") == OCR_CACHE_VERSION and d.get("engine") == self.engine:
                    self.low_windows = _merge_intervals([(float(a), float(b)) for a, b in d["low_windows"]])
                    self.low_frames = {float(ts): raw for ts, raw in d["low_frames"]}
                    self.hi = dict(d["hi"])
        except Exception:
            self.low_windows, self.low_frames, self.hi = [], {}, {}

    def save(self) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            _atomic_write_json(self.path, {
                "v": OCR_CACHE_VERSION,
                "engine": self.engine,
                "low_windows": [[a, b] for a, b in self.low_windows],
                "low_frames": [[ts, raw] for ts, raw in sorted(self.low_frames.items())],
                "hi": self.hi,
            })
        except Exception:
            self.path = None


def _hi_res_ocr(
    jobs: list[tuple[float, int]],
    cache: "_OcrFrameCache",
    stream_urls: Callable[[], tuple[str | None, str | None]],
    tmp_path: Path,
    prefix: str,
) -> dict[tuple[str, int], list[Any]]:
    """OCR hi-res grabs for [(ts, quality)], using the cache; only misses touch the remote stream.
    Returns {(f"{ts:.2f}", q): raw_ocr} for every job that has a result (failed grabs are absent)."""
    result: dict[tuple[str, int], list[Any]] = {}
    misses: list[tuple[str, float, int]] = []
    for ts, q in jobs:
        key = f"{ts:.2f}"
        hit = cache.hi.get(f"{key}|{q}")
        if hit is not None:
            result[(key, q)] = _ocr_from_json(hit)
        elif not any(m[0] == key and m[2] == q for m in misses):
            misses.append((key, ts, q))
    if misses:
        _low, hi_url = stream_urls()
        if hi_url:
            with ThreadPoolExecutor(max_workers=6) as pool:
                futs = {}
                for n, (key, ts, q) in enumerate(misses):
                    fp = tmp_path / f"{prefix}_{n}.jpg"
                    futs[pool.submit(_grab_cropped_frame, hi_url, ts, fp, q)] = (key, q, fp)
                for fut in as_completed(futs):
                    key, q, fp = futs[fut]
                    if fut.result() and fp.exists():
                        raw = _ocr_frame(fp)
                        cache.hi[f"{key}|{q}"] = _ocr_to_json(raw)
                        result[(key, q)] = _ocr_from_json(cache.hi[f"{key}|{q}"])
    return result


def _apply_song_memory(
    segments: list[dict[str, Any]],
    frame_texts: list[tuple[float, list[str]]],
    channel_name: str,
    video_id: str,
    video_title: str,
) -> int:
    """Song memory: name untitled song segments by their on-screen lyrics, then learn the card-titled ones.
    Returns the number of segments named from memory. Never raises (memory is optional)."""
    n = 0
    try:
        from . import song_memory  # lazy: avoids a circular import

        for seg in segments:
            if not seg.get("enabled", True) or seg.get("ocr_matched"):
                continue
            if seg.get("kind", "song") != "song":
                continue
            lines = song_memory.lyric_lines_in_range(frame_texts, float(seg["start"]), float(seg["end"]), CONTINUATION_EDGE_TRIM_SEC)
            hit = song_memory.match_lyrics(lines) if lines else None
            if not hit or not hit.get("title"):
                continue
            seg["title"] = hit["title"]
            for f in ("composer", "copyright"):
                if hit.get(f):
                    seg[f] = hit[f]
            if hit.get("copyright"):
                seg["artist"] = hit["copyright"]
            elif channel_name:
                seg["artist"] = channel_name
            seg["memory_matched"] = True
            seg["source_title"] = "memory"
            seg["memory_score"] = round(float(hit["containment"]), 2)
            n += 1
    except Exception:
        pass
    try:
        from . import song_memory

        for seg in segments:
            if not seg.get("enabled", True) or not seg.get("ocr_matched") or seg.get("memory_matched"):
                continue
            lines = song_memory.lyric_lines_in_range(frame_texts, float(seg["start"]), float(seg["end"]), CONTINUATION_EDGE_TRIM_SEC)
            song_memory.remember_song(
                seg.get("title", ""), seg.get("composer", ""), seg.get("copyright", ""), seg.get("artist", ""),
                lines, "card", video_id, video_title,
            )
    except Exception:
        pass
    return n


def scan_segments_screen_cards(
    youtube_url: str,
    segments: list[dict[str, Any]],
    channel_name: str = "",
    progress_cb: Callable[[float, str], None] | None = None,
    analysis: dict[str, Any] | None = None,
    cache_dir: Path | None = None,
    video_id: str = "",
    video_title: str = "",
) -> int:
    """
    Two-Stage Coarse-to-Fine Screen Song-Card Recognizer:
      Stage 1: 480p H.264 keyframe-only (-skip_frame nokey) full-window scan -> catches mid-song & pre-song cards.
      Stage 2: 1080p precision re-read on detected card timestamps -> eliminates dense CJK stroke errors (e.g. 應 vs 惠).
      Stage 3: Global DP assignment + targeted 1080p intro fallback for brief 2.5s TV animations (e.g. Chill Club).
      Stage 4 (only when >=2 cards were found): card-guided boundary refinement - split at new cards,
      merge same-title neighbours, and continue titles across lyric-matching untitled segments.
      `segments` may be modified IN PLACE (items inserted / deleted).
      Temporary JPEGs are purged upon exit; the OCR text results (not images) are cached as JSON in
      `cache_dir/ocr_frames.json` (stream URLs in `streams.json`), so re-runs on the same video make
      no remote fetches for already-scanned windows / frames.
    """
    cleanup_orphan_ocr_temp()
    enabled_indices = [i for i, s in enumerate(segments) if s.get("enabled", True)]
    if not enabled_indices:
        return 0

    _get_ocr_and_cc()
    enabled_segs = [segments[i] for i in enabled_indices]
    windows = _merge_scan_windows(enabled_segs, lead_in_sec=115.0)
    cache = _OcrFrameCache(cache_dir)

    url_state: dict[str, Any] = {"done": False, "low": None, "hi": None}

    def stream_urls() -> tuple[str | None, str | None]:
        """Fetch stream URLs lazily, only when something actually needs a remote fetch."""
        if not url_state["done"]:
            if progress_cb:
                progress_cb(5.0, "正在取得影片串流網址...")
            low, hi = get_stream_video_urls(youtube_url, cache_dir)
            low = low or hi
            hi = hi or low
            url_state.update(done=True, low=low, hi=hi)
        return url_state["low"], url_state["hi"]

    with tempfile.TemporaryDirectory(prefix="ytmp3_ocr_") as tmp_dir, _registered_tmp(tmp_dir):
        tmp_path = Path(tmp_dir)

        # Stage 1: 480p keyframes across music windows; windows already covered by the cache are not re-fetched
        if progress_cb:
            progress_cb(12.0, f"正在快掃 {len(windows)} 段音樂區關鍵幀...")

        pieces = subtract_intervals(windows, cache.low_windows)
        low_url: str | None = None
        if pieces:
            low_url, _hi = stream_urls()
            if not low_url:
                if not cache.low_frames:
                    return 0
                pieces = []
        new_keyframes: list[tuple[float, Path]] = []
        done_pieces: list[tuple[float, float]] = []
        if pieces and low_url:
            with ThreadPoolExecutor(max_workers=min(STAGE1_WORKERS, max(1, len(pieces)))) as pool:
                win_futs = {
                    pool.submit(_extract_window_keyframes, low_url, w_st, w_en, tmp_path / f"w{idx}"): idx
                    for idx, (w_st, w_en) in enumerate(pieces)
                }
                failed_wins: list[tuple[float, float, int]] = []
                for fut in as_completed(win_futs):
                    kfs = fut.result()
                    w_st, w_en = pieces[win_futs[fut]]
                    if kfs:
                        new_keyframes.extend(kfs)
                        done_pieces.append((w_st, w_en))
                    else:
                        failed_wins.append((w_st, w_en, win_futs[fut]))
            # Remote streams occasionally time out under parallel load: retry empty windows once (sequentially-ish)
            if failed_wins:
                with ThreadPoolExecutor(max_workers=min(3, len(failed_wins))) as pool:
                    retry = [
                        (pool.submit(_extract_window_keyframes, low_url, w_st, w_en, tmp_path / f"r{idx}"), w_st, w_en)
                        for w_st, w_en, idx in failed_wins
                    ]
                    for fut, w_st, w_en in retry:
                        kfs = fut.result()
                        if kfs:
                            new_keyframes.extend(kfs)
                            done_pieces.append((w_st, w_en))

        # OCR the new keyframes once and remember the raw results (also for frames with no text)
        new_keyframes.sort(key=lambda x: x[0])
        total_new = max(1, len(new_keyframes))
        lost_ts: list[float] = []
        for n_idx, (ts, kf_path) in enumerate(new_keyframes):
            if progress_cb and n_idx % 10 == 0:
                progress_cb(25.0 + (n_idx / total_new) * 20.0, f"正在辨識新關鍵幀 ({n_idx}/{total_new})...")
            if not kf_path.exists():  # never cache a lost frame as "no text"
                lost_ts.append(ts)
                continue
            cache.low_frames[round(ts, 2)] = _ocr_to_json(_ocr_frame(kf_path))
        if lost_ts:  # leave windows with lost frames uncovered so a later scan fetches them again
            done_pieces = [p for p in done_pieces if not any(p[0] <= t <= p[1] for t in lost_ts)]
        if done_pieces:
            cache.low_windows = _merge_intervals(cache.low_windows + done_pieces)
        if new_keyframes or done_pieces:
            cache.save()

        all_keyframes = sorted(
            (ts, raw) for ts, raw in cache.low_frames.items()
            if any(w_st <= ts <= w_en for w_st, w_en in windows)
        )
        raw_hits: list[tuple[float, dict[str, Any]]] = []
        frame_texts: list[tuple[float, list[str]]] = []
        total_kf = max(1, len(all_keyframes))

        for k_idx, (ts, raw_json) in enumerate(all_keyframes):
            if progress_cb and k_idx % 10 == 0:
                pct = 45.0 + (k_idx / total_kf) * 25.0
                progress_cb(pct, f"正在掃描關鍵幀字幕卡 ({k_idx}/{total_kf})...")
            raw_ocr = _ocr_from_json(raw_json)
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

            hi_jobs: list[tuple[int, float, int]] = []  # (cluster idx, ts, quality)
            for c_idx, cl in enumerate(clusters):
                # Pick 2nd keyframe if available (avoids fade-in translucency on 1st keyframe)
                pick_ts = cl[1][0] if len(cl) >= 2 else cl[0][0]
                for offset in (0.0, 1.5):
                    hi_jobs.append((c_idx, pick_ts + offset, 1))
            hi_raw = _hi_res_ocr([(ts_, q_) for _, ts_, q_ in hi_jobs], cache, stream_urls, tmp_path, "hi")
            hi_frames: dict[int, list[list[Any]]] = {i: [] for i in range(len(clusters))}
            for c_idx, ts_, q_ in hi_jobs:
                r_ = hi_raw.get((f"{ts_:.2f}", q_))
                if r_ is not None:
                    hi_frames[c_idx].append(r_)

            for c_idx, cl in enumerate(clusters):
                cands = [card for _, card in cl]
                for r_hi in hi_frames.get(c_idx, []):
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
                    if s_.pop("memory_matched", None):
                        s_.pop("memory_score", None)
                        s_.pop("source_title", None)
            if split_segments_at_cards(segments, events, analysis, HOP_SEC):
                enabled_indices = [i for i, s_ in enumerate(segments) if s_.get("enabled", True)]
                enabled_segs = [segments[i] for i in enabled_indices]

        # Stage 3: Global DP matching + short-animation fallback for unmatched segments (e.g. Chill Club 2.5s cards)
        assigned = _assign_events_to_songs_dp(enabled_segs, events)

        unmatched_rel = [rel_i for rel_i in range(len(enabled_segs)) if rel_i not in assigned]
        if unmatched_rel:
            fb_jobs: list[tuple[int, float, int]] = []
            for rel_i in unmatched_rel:
                st = float(enabled_segs[rel_i]["start"])
                en = float(enabled_segs[rel_i]["end"])
                for off in (2.5, 5.5, 8.5, 12.0):
                    if st + off < en - 3.0:
                        fb_jobs.append((rel_i, st + off, 2))
            fb_raw = _hi_res_ocr([(ts_, q_) for _, ts_, q_ in fb_jobs], cache, stream_urls, tmp_path, "fb")
            fb_frames: dict[int, list[list[Any]]] = {r: [] for r in unmatched_rel}
            for rel_i, ts_, q_ in fb_jobs:
                r_ = fb_raw.get((f"{ts_:.2f}", q_))
                if r_ is not None:
                    fb_frames[rel_i].append(r_)

            for rel_i in unmatched_rel:
                fb_cands: list[dict[str, Any]] = []
                for r_fb in fb_frames.get(rel_i, []):
                    if r_fb:
                        c_fb = parse_song_card_from_lines(_group_ocr_lines(r_fb, channel_name), res_bonus=2.5)
                        if c_fb:
                            fb_cands.append(c_fb)
                if fb_cands:
                    assigned[rel_i] = {"timestamp": enabled_segs[rel_i]["start"], "card": _consolidate_cluster(fb_cands)}

        cache.save()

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
        n_mem = _apply_song_memory(segments, frame_texts, channel_name, video_id, video_title)
        return len(assigned) + n_mem
    merge_same_title_neighbours(segments)
    apply_continuations(segments, frame_texts)
    _apply_song_memory(segments, frame_texts, channel_name, video_id, video_title)
    return sum(1 for s_ in segments if s_.get("enabled", True) and (s_.get("ocr_matched") or s_.get("memory_matched")))
