from __future__ import annotations

import subprocess
import threading
from pathlib import Path
from typing import Any, Callable

import numpy as np
from scipy.ndimage import median_filter

from .config import DEFAULT_SPLIT_PARAMS, MODELS_DIR

YAMNET_PATH = MODELS_DIR / "yamnet.onnx"
HOP_SEC = 0.48
SAMPLE_RATE = 16000
CHUNK_SEC = 28.8  # Exact 60 hops of 0.48s = 460,800 samples (~1.8 MB per batch, ultra-fast on CPU)

# Verified AudioSet class indices for yamnet.onnx
SPEECH_IDXS = [0, 1, 2, 3, 65]        # Speech, Child speech, Conversation, Narration, Hubbub
SINGING_IDXS = [24, 29, 30, 249, 261] # Singing, Child singing, Synthetic singing, Vocal music, Song
MUSIC_IDXS = [132, 133, 211, 212, 214, 222, 232, 234, 249, 261]  # Music, Instrument, major genres
BGM_IDXS = [262, 264]                 # Background music, Jingle
APPLAUSE_IDXS = [62]                  # Applause

_ort_lock = threading.Lock()
_ort_session = None


def _get_yamnet_session():
    global _ort_session
    if _ort_session is not None:
        return _ort_session
    with _ort_lock:
        if _ort_session is None:
            if not YAMNET_PATH.exists():
                raise FileNotFoundError(f"搵唔到聲音分類模型: {YAMNET_PATH}")
            import onnxruntime as ort
            sess_opts = ort.SessionOptions()
            sess_opts.intra_op_num_threads = max(1, min(8, (os_cpu_count() or 4)))
            _ort_session = ort.InferenceSession(
                str(YAMNET_PATH),
                sess_options=sess_opts,
                providers=["CPUExecutionProvider"],
            )
    return _ort_session


def os_cpu_count() -> int:
    import os
    return os.cpu_count() or 4


def analyze_audio_file(
    audio_path: Path,
    cache_npz_path: Path,
    total_duration: float,
    progress_cb: Callable[[float, str], None] | None = None,
) -> dict[str, np.ndarray]:
    """Decode audio via ffmpeg at 16kHz mono and run YAMNet ONNX on CPU."""
    if cache_npz_path.exists():
        try:
            loaded = np.load(cache_npz_path)
            return {k: loaded[k] for k in loaded.files}
        except Exception:
            pass

    sess = _get_yamnet_session()
    input_name = sess.get_inputs()[0].name

    cmd = [
        "ffmpeg",
        "-v", "error",
        "-nostdin",
        "-i", str(audio_path),
        "-vn",
        "-ac", "1",
        "-ar", str(SAMPLE_RATE),
        "-f", "f32le",
        "-",
    ]

    chunk_samples = int(CHUNK_SEC * SAMPLE_RATE)
    overlap_samples = int(0.48 * SAMPLE_RATE)  # 1 frame overlap for clean windowing
    bytes_per_chunk = chunk_samples * 4

    music_list: list[np.ndarray] = []
    singing_list: list[np.ndarray] = []
    speech_list: list[np.ndarray] = []
    bgm_list: list[np.ndarray] = []
    applause_list: list[np.ndarray] = []
    rms_db_list: list[np.ndarray] = []

    processed_sec = 0.0
    carry = np.zeros(0, dtype=np.float32)

    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdout is not None

    try:
        while True:
            raw = proc.stdout.read(bytes_per_chunk)
            if not raw:
                break
            n_floats = len(raw) // 4
            if n_floats == 0:
                break
            samples = np.frombuffer(raw[: n_floats * 4], dtype=np.float32)
            if carry.size > 0:
                buf = np.concatenate([carry, samples])
            else:
                buf = samples

            if buf.size < int(0.96 * SAMPLE_RATE):
                carry = buf
                continue

            # Number of exact 0.48s hops that fit with a 0.96s window
            n_frames = (buf.size - int(0.96 * SAMPLE_RATE)) // overlap_samples + 1
            used_end_for_next = n_frames * overlap_samples
            eval_slice = buf[: used_end_for_next + overlap_samples]
            carry = buf[used_end_for_next:]

            scores = sess.run(None, {input_name: eval_slice})[0]
            actual_frames = scores.shape[0]

            music_list.append(np.max(scores[:, MUSIC_IDXS + SINGING_IDXS], axis=1).astype(np.float32))
            singing_list.append(np.max(scores[:, SINGING_IDXS], axis=1).astype(np.float32))
            speech_list.append(np.max(scores[:, SPEECH_IDXS], axis=1).astype(np.float32))
            bgm_list.append(np.max(scores[:, BGM_IDXS], axis=1).astype(np.float32))
            applause_list.append(np.max(scores[:, APPLAUSE_IDXS], axis=1).astype(np.float32))

            # Frame RMS dB aligned to 0.48s hops
            frame_rms = np.empty(actual_frames, dtype=np.float32)
            win_len = int(0.96 * SAMPLE_RATE)
            for idx in range(actual_frames):
                st = idx * overlap_samples
                seg = eval_slice[st: st + win_len]
                rms = float(np.sqrt(np.mean(seg * seg) + 1e-12)) if seg.size else 1e-6
                frame_rms[idx] = 20.0 * np.log10(max(rms, 1e-5))
            rms_db_list.append(frame_rms)

            processed_sec += actual_frames * HOP_SEC
            if progress_cb and total_duration > 0:
                pct = min(99.0, (processed_sec / total_duration) * 100.0)
                progress_cb(pct, f"CPU 聲音模型分析緊唱歌／講嘢段落 ({int(pct)}%)...")

        # Process remaining tail if >= 0.96s
        if carry.size >= int(0.96 * SAMPLE_RATE):
            scores = sess.run(None, {input_name: carry})[0]
            actual_frames = scores.shape[0]
            music_list.append(np.max(scores[:, MUSIC_IDXS + SINGING_IDXS], axis=1).astype(np.float32))
            singing_list.append(np.max(scores[:, SINGING_IDXS], axis=1).astype(np.float32))
            speech_list.append(np.max(scores[:, SPEECH_IDXS], axis=1).astype(np.float32))
            bgm_list.append(np.max(scores[:, BGM_IDXS], axis=1).astype(np.float32))
            applause_list.append(np.max(scores[:, APPLAUSE_IDXS], axis=1).astype(np.float32))
            frame_rms = np.full(actual_frames, -35.0, dtype=np.float32)
            rms_db_list.append(frame_rms)
    finally:
        proc.stdout.close()
        proc.wait()

    if not music_list:
        empty = np.zeros(1, dtype=np.float32)
        result = {
            "music": empty,
            "singing": empty,
            "speech": empty,
            "bgm": empty,
            "applause": empty,
            "rms_db": np.full(1, -60.0, dtype=np.float32),
        }
    else:
        result = {
            "music": np.concatenate(music_list),
            "singing": np.concatenate(singing_list),
            "speech": np.concatenate(speech_list),
            "bgm": np.concatenate(bgm_list),
            "applause": np.concatenate(applause_list),
            "rms_db": np.concatenate(rms_db_list),
        }

    cache_npz_path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(cache_npz_path, **result)
    return result


def build_visual_timeline(analysis: dict[str, np.ndarray], bins: int = 320) -> list[dict[str, Any]]:
    """Downsample analysis arrays into compact timeline bins for UI visualization."""
    music = analysis["music"]
    speech = analysis["speech"]
    singing = analysis["singing"]
    rms_db = analysis["rms_db"]
    n = len(music)
    if n == 0:
        return []

    actual_bins = min(bins, n)
    edges = np.linspace(0, n, actual_bins + 1, dtype=int)
    out: list[dict[str, Any]] = []
    for i in range(actual_bins):
        a, b = edges[i], max(edges[i] + 1, edges[i + 1])
        m_val = float(np.mean(music[a:b]))
        s_val = float(np.mean(speech[a:b]))
        v_val = float(np.mean(singing[a:b]))
        r_val = float(np.mean(rms_db[a:b]))
        if r_val < -44.0:
            kind = "silence"
        elif s_val >= 0.34 and v_val < 0.22 and s_val > v_val * 1.3:
            kind = "speech"
        elif m_val >= 0.24 or v_val >= 0.20:
            kind = "music"
        elif s_val >= 0.20:
            kind = "speech"
        else:
            kind = "other"
        out.append({
            "t": round(a * HOP_SEC, 1),
            "m": round(m_val, 2),
            "s": round(s_val, 2),
            "k": kind[0],  # 'm'=music, 's'=speech, 'x'=silence/other
        })
        if kind in ("silence", "other"):
            out[-1]["k"] = "x"
    return out


def compute_segments_from_analysis(
    analysis: dict[str, np.ndarray],
    total_duration: float,
    default_artist: str = "",
    base_title: str = "Track",
    params: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """
    Identify genuine full-length song performances while rejecting:
      1) MC talking / interviews (even over BGM)
      2) Ranking / countdown VTRs (voiceover + 10-25s song snippets < min_song_sec)
      3) Silence / applause transitions between back-to-back concert songs
    """
    cfg = dict(DEFAULT_SPLIT_PARAMS)
    if params:
        cfg.update(params)

    min_song_sec = float(cfg.get("min_song_sec", 75.0))
    music_thresh = float(cfg.get("music_thresh", 0.26))
    speech_thresh = float(cfg.get("speech_thresh", 0.36))
    merge_gap_sec = float(cfg.get("merge_gap_sec", 3.8))
    pad_start_sec = float(cfg.get("pad_start_sec", 1.2))
    pad_end_sec = float(cfg.get("pad_end_sec", 1.8))
    silence_db = float(cfg.get("silence_db", -42.0))
    require_vocals = bool(cfg.get("require_vocals", True))

    music = analysis["music"]
    singing = analysis["singing"]
    speech = analysis["speech"]
    applause = analysis["applause"]
    rms_db = analysis["rms_db"]
    n = len(music)
    if n < 4 or total_duration <= 0:
        return [{
            "start": 0.0,
            "end": round(total_duration, 1),
            "title": base_title,
            "artist": default_artist,
            "enabled": True,
            "kind": "song",
            "source": "ai",
        }]

    # Smooth scores across ~2.4s (5 frames) to ignore transient drum hits or quick breaths
    s_music = median_filter(music, size=5)
    s_singing = median_filter(singing, size=5)
    s_speech = median_filter(speech, size=5)
    s_applause = median_filter(applause, size=5)

    # Detect clear non-song boundaries:
    # 1) Speech-dominant frames (MC talking / ranking narrator over BGM)
    is_speech_dom = (
        (s_speech >= speech_thresh)
        & (s_singing < 0.24)
        & (s_speech > s_singing * 1.35)
    )
    # 2) Silence or pure applause transitions between two songs
    is_transition = (rms_db < silence_db) | ((s_applause >= 0.32) & (s_music < 0.28))

    # Active music/singing frames
    raw_song = ((s_music >= music_thresh) | (s_singing >= 0.22)) & (~is_speech_dom) & (~is_transition)

    # Bridge brief internal dips (e.g., dramatic pause / instrumental transition <= merge_gap_sec),
    # UNLESS the gap has strong speech OR deep silence/applause >= 2.4s (song boundary!)
    active = raw_song.copy()
    max_bridge_frames = max(1, int(round(merge_gap_sec / HOP_SEC)))
    song_break_frames = max(4, int(round(2.4 / HOP_SEC)))

    idx = 0
    while idx < n:
        if active[idx]:
            idx += 1
            continue
        gap_start = idx
        while idx < n and not active[idx]:
            idx += 1
        gap_end = idx
        gap_len = gap_end - gap_start
        if gap_start > 0 and gap_end < n and gap_len <= max_bridge_frames:
            gap_speech = float(np.mean(s_speech[gap_start:gap_end]))
            gap_quiet = int(np.sum(is_transition[gap_start:gap_end]))
            if gap_speech < speech_thresh and gap_quiet < song_break_frames:
                active[gap_start:gap_end] = True

    # Extract contiguous candidate intervals
    candidates: list[tuple[int, int]] = []
    idx = 0
    while idx < n:
        if not active[idx]:
            idx += 1
            continue
        st = idx
        while idx < n and active[idx]:
            idx += 1
        en = idx
        candidates.append((st, en))

    # Sub-split very long continuous music blocks (> 7.5 min) if there's an internal silence/applause dip
    refined: list[tuple[int, int]] = []
    long_frames = int(450.0 / HOP_SEC)
    min_frames = max(6, int(min_song_sec / HOP_SEC))
    for st, en in candidates:
        if (en - st) > long_frames:
            refined.extend(_subsplit_long_music_block(st, en, s_music, s_applause, rms_db, min_frames))
        else:
            refined.append((st, en))

    segments: list[dict[str, Any]] = []
    song_counter = 0
    for st_f, en_f in refined:
        raw_st = st_f * HOP_SEC
        raw_en = min(total_duration, en_f * HOP_SEC)
        dur = raw_en - raw_st

        if dur >= min_song_sec:
            # Check human singing presence to reject pure instrumental interludes (e.g. offering / postlude BGM)
            seg_sing = singing[st_f:max(st_f + 1, en_f)]
            max_sing = float(np.max(seg_sing)) if seg_sing.size else 0.0
            p95_sing = float(np.percentile(seg_sing, 95)) if seg_sing.size else 0.0

            if require_vocals and (p95_sing < 0.015 or max_sing < 0.045):
                segments.append({
                    "start": round(raw_st, 1),
                    "end": round(raw_en, 1),
                    "title": f"[純音樂/無主唱 {int(dur)}s]",
                    "artist": default_artist,
                    "enabled": False,
                    "kind": "instrumental",
                    "source": "ai",
                })
                continue

            song_counter += 1
            padded_st = max(0.0, raw_st - pad_start_sec)
            padded_en = min(total_duration, raw_en + pad_end_sec)
            # Prevent overlap with previous enabled segment
            for prev in reversed(segments):
                if prev.get("enabled"):
                    if padded_st < prev["end"]:
                        mid = 0.5 * (prev["end"] + padded_st)
                        prev["end"] = round(mid, 1)
                        padded_st = mid
                    break
            segments.append({
                "start": round(padded_st, 1),
                "end": round(padded_en, 1),
                "title": f"{base_title} - Track {song_counter:02d}" if len(refined) > 1 else base_title,
                "artist": default_artist,
                "enabled": True,
                "kind": "song",
                "source": "ai",
            })
        elif dur >= 22.0:
            # Keep medium-short music snippets (e.g. ranking preview / short intro song) visible in UI
            # as UNCHECKED so user sees why it was skipped and can 1-click rescue it if desired!
            segments.append({
                "start": round(raw_st, 1),
                "end": round(raw_en, 1),
                "title": f"[短音樂片段/排行榜 {int(dur)}s]",
                "artist": default_artist,
                "enabled": False,
                "kind": "short_music",
                "source": "ai",
            })

    # If only 1 song in a short MV (< 7 min) and no enabled songs passed min_song_sec, fallback to full track
    enabled_count = sum(1 for s in segments if s["enabled"])
    if enabled_count == 0 and total_duration > 0:
        segments.insert(0, {
            "start": 0.0,
            "end": round(total_duration, 1),
            "title": base_title,
            "artist": default_artist,
            "enabled": True,
            "kind": "song",
            "source": "fallback_full",
        })
    elif enabled_count == 1:
        for s in segments:
            if s["enabled"]:
                s["title"] = base_title

    return segments


def _subsplit_long_music_block(
    st: int,
    en: int,
    s_music: np.ndarray,
    s_applause: np.ndarray,
    rms_db: np.ndarray,
    min_frames: int,
) -> list[tuple[int, int]]:
    """Find clear valley points (low energy + applause / music dip) inside a back-to-back medley/concert block."""
    length = en - st
    if length < min_frames * 2 + 10:
        return [(st, en)]

    # Score valley strength: lower music + lower rms + higher applause
    norm_rms = np.clip((rms_db[st:en] + 55.0) / 45.0, 0.0, 1.0)
    valley_score = (1.0 - s_music[st:en]) * 0.45 + (1.0 - norm_rms) * 0.40 + s_applause[st:en] * 0.35

    search_slice = valley_score[min_frames: length - min_frames]
    if search_slice.size == 0:
        return [(st, en)]

    best_rel = int(np.argmax(search_slice)) + min_frames
    if float(valley_score[best_rel]) < 0.58:
        return [(st, en)]

    cut = st + best_rel
    left = _subsplit_long_music_block(st, cut, s_music, s_applause, rms_db, min_frames)
    right = _subsplit_long_music_block(cut, en, s_music, s_applause, rms_db, min_frames)
    return left + right
