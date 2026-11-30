"""Song memory (歌曲記憶): remember songs whose title is known, and identify untitled segments by lyrics.

Two stores with the same record shape:
  * local memory  ``ROOT_DIR/song_memory.json``  - may hold raw lyric lines, private to this PC;
  * bundled DB    ``ROOT_DIR/data/song_db.json`` - committed to the public repo, fingerprints only.

Lyrics are matched through a set of hashed 4-character CJK windows ("cjk4-sha1-32"), so a record never
needs to carry the lyrics themselves. Everything is CPU-only and offline; no function here raises into
the pipeline when a file is missing or corrupt.
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import re
import sys
import threading
from datetime import date
from pathlib import Path
from typing import Any

from .config import CACHE_DIR, ROOT_DIR

LOCAL_FORMAT = "chilo-song-memory"
DB_FORMAT = "chilo-song-db"
FORMAT_VERSION = 1
FINGERPRINT_ID = "cjk4-sha1-32"

# Overridable (tests call configure()).
LOCAL_PATH: Path = ROOT_DIR / "song_memory.json"
BUNDLED_PATH: Path = ROOT_DIR / "data" / "song_db.json"

MIN_QUERY_HITS = 12
MIN_CONTAINMENT = 0.30
RUNNER_UP_RATIO = 1.6
MIN_LYRIC_LINES_NEW = 4
MAX_LYRIC_LINES = 400
EDGE_TRIM_SEC = 15.0  # same as ocr_cards.CONTINUATION_EDGE_TRIM_SEC
MERGE_OVERLAP = 0.5   # fingerprint overlap (of the smaller set) that means "same lyrics"
MERGE_TITLE_RATIO = 0.5
USER_MERGE_OVERLAP = 0.6

_lock = threading.RLock()
_index_cache: dict[str, Any] | None = None

_CJK_CHAR_RE = re.compile(r"[㐀-䶿一-鿿]")
_CJK_LONG_RUN_RE = re.compile(r"[㐀-䶿一-鿿]{20,}")
_LYRIC_KEYS = {"lyrics", "lines", "text"}


# ---------------------------------------------------------------- paths / state
def configure(local_path: Path | str | None = None, bundled_path: Path | str | None = None) -> None:
    """Point the module at other store files (tests) and drop the cached index."""
    global LOCAL_PATH, BUNDLED_PATH
    with _lock:
        if local_path is not None:
            LOCAL_PATH = Path(local_path)
        if bundled_path is not None:
            BUNDLED_PATH = Path(bundled_path)
        _invalidate()


def _invalidate() -> None:
    global _index_cache
    _index_cache = None


def _today() -> str:
    return date.today().isoformat()


# ---------------------------------------------------------------- fingerprint
def _halfwidth(text: str) -> str:
    out = []
    for ch in text:
        o = ord(ch)
        if 0xFF01 <= o <= 0xFF5E:
            ch = chr(o - 0xFEE0)
        out.append(ch)
    return "".join(out)


def _is_cjk(ch: str) -> bool:
    return "㐀" <= ch <= "䶿" or "一" <= ch <= "鿿"


def _is_alnum_ascii(ch: str) -> bool:
    return ("a" <= ch <= "z") or ("0" <= ch <= "9")


def _hash_gram(gram: str) -> int:
    return int(hashlib.sha1(("v1|" + gram).encode("utf-8")).hexdigest()[:8], 16)


def _line_grams(line: str) -> set[str]:
    """CJK 4-grams (punctuation / spaces do not break a CJK run, Latin words do) + Latin 3-word windows."""
    text = _halfwidth(str(line or "")).lower()
    cjk_runs: list[str] = []
    latin_runs: list[list[str]] = []
    cjk: list[str] = []
    word: list[str] = []
    words: list[str] = []

    def end_word() -> None:
        if word:
            words.append("".join(word))
            word.clear()

    def end_cjk() -> None:
        if cjk:
            cjk_runs.append("".join(cjk))
            cjk.clear()

    def end_latin() -> None:
        end_word()
        if words:
            latin_runs.append(list(words))
            words.clear()

    for ch in text:
        if _is_cjk(ch):
            end_latin()
            cjk.append(ch)
        elif _is_alnum_ascii(ch):
            end_cjk()
            word.append(ch)
        elif ch.isspace() or ch in "-'’":
            end_word()  # word break inside a Latin run
        else:
            end_word()  # punctuation: ends the word but keeps CJK runs joined
    end_cjk()
    end_latin()

    grams: set[str] = set()
    for run in cjk_runs:
        for i in range(len(run) - 3):
            grams.add(run[i:i + 4])
    for ws in latin_runs:
        for i in range(len(ws) - 2):
            grams.add(" ".join(ws[i:i + 3]))
    return grams


def fingerprint_lines(lines: list[str]) -> set[int]:
    out: set[int] = set()
    for ln in lines or []:
        for g in _line_grams(ln):
            out.add(_hash_gram(g))
    return out


# ---------------------------------------------------------------- store io
def _empty_local() -> dict[str, Any]:
    return {"format": LOCAL_FORMAT, "format_version": FORMAT_VERSION, "fingerprint": FINGERPRINT_ID, "songs": []}


def _read_store(path: Path) -> dict[str, Any]:
    try:
        if path.exists():
            d = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(d, dict) and isinstance(d.get("songs"), list):
                d["songs"] = [s for s in d["songs"] if isinstance(s, dict) and s.get("id") and isinstance(s.get("fp"), list)]
                return d
    except Exception:
        pass
    return _empty_local()


def _write_store(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, path)


def _build_index() -> dict[str, Any]:
    local = _read_store(LOCAL_PATH)
    bundled = _read_store(BUNDLED_PATH)
    recs: list[tuple[dict[str, Any], str, frozenset[int]]] = []
    seen: set[str] = set()
    for store, songs in (("local", local["songs"]), ("bundled", bundled["songs"])):
        for s in songs:
            sid = str(s.get("id"))
            if sid in seen:
                continue  # local wins
            seen.add(sid)
            try:
                fp = frozenset(int(x) for x in s["fp"])
            except Exception:
                continue
            recs.append((s, store, fp))
    inv: dict[int, list[int]] = {}
    for i, (_s, _st, fp) in enumerate(recs):
        for h in fp:
            inv.setdefault(h, []).append(i)
    return {
        "recs": recs,
        "inv": inv,
        "n_local": sum(1 for r in recs if r[1] == "local"),
        "n_bundled": sum(1 for r in recs if r[1] == "bundled"),
        "db_version": str(bundled.get("db_version") or ""),
    }


def _get_index() -> dict[str, Any]:
    global _index_cache
    with _lock:
        if _index_cache is None:
            try:
                _index_cache = _build_index()
            except Exception:
                _index_cache = {"recs": [], "inv": {}, "n_local": 0, "n_bundled": 0, "db_version": ""}
        return _index_cache


def stats() -> dict[str, Any]:
    idx = _get_index()
    return {
        "local_songs": idx["n_local"],
        "bundled_songs": idx["n_bundled"],
        "bundled_db_version": idx["db_version"],
    }


# ---------------------------------------------------------------- matching
def match_lyrics(lines: list[str]) -> dict[str, Any] | None:
    """Identify a song from on-screen lyric lines. Returns record + hits/containment/store, or None."""
    try:
        q = fingerprint_lines(lines)
        if len(q) < MIN_QUERY_HITS:
            return None
        idx = _get_index()
        counts: dict[int, int] = {}
        inv = idx["inv"]
        for h in q:
            for i in inv.get(h, ()):
                counts[i] = counts.get(i, 0) + 1
        if not counts:
            return None
        ranked = sorted(counts.items(), key=lambda kv: -kv[1])
        best_i, best_hits = ranked[0]
        if best_hits < MIN_QUERY_HITS:
            return None
        containment = best_hits / len(q)
        if containment < MIN_CONTAINMENT:
            return None
        if len(ranked) > 1 and best_hits < RUNNER_UP_RATIO * ranked[1][1]:
            return None
        rec, store, _fp = idx["recs"][best_i]
        out = {k: v for k, v in rec.items() if k != "lyrics"}
        out.update({"hits": best_hits, "containment": containment, "store": store})
        return out
    except Exception:
        return None


# ---------------------------------------------------------------- lyric lines from OCR
def lyric_lines_in_range(
    frame_texts: list[tuple[float, list[str]]], t0: float, t1: float, trim: float = EDGE_TRIM_SEC
) -> list[str]:
    """Lyric-looking lines of frames inside [t0+trim, t1-trim] (deduped by normalised text, in time order)."""
    from .ocr_cards import _is_lyric_line

    a, b = float(t0) + trim, float(t1) - trim
    out: list[str] = []
    seen: set[str] = set()
    for ts, lines in frame_texts:
        if not (a <= ts <= b):
            continue
        for ln in lines:
            if not _is_lyric_line(ln):
                continue
            key = _norm_text(ln)
            if key and key not in seen:
                seen.add(key)
                out.append(ln.strip())
    return out


def video_lyric_lines(cache_dir: Path | str, t0: float, t1: float, channel_name: str = "") -> list[str]:
    """Lyric lines shown during [t0, t1] of a video, from its cached ``ocr_frames.json``."""
    from .ocr_cards import OCR_CACHE_NAME, _group_ocr_lines, _ocr_from_json, parse_song_card_from_lines

    path = Path(cache_dir) / OCR_CACHE_NAME
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        frames = d["low_frames"]
    except Exception:
        return []
    a, b = float(t0) + EDGE_TRIM_SEC, float(t1) - EDGE_TRIM_SEC
    frame_texts: list[tuple[float, list[str]]] = []
    for ts, raw in frames:
        try:
            ts = float(ts)
            if not (a <= ts <= b) or not raw:
                continue
            grouped = _group_ocr_lines(_ocr_from_json(raw), channel_name)
            if not grouped or parse_song_card_from_lines(grouped, res_bonus=0.0):
                continue
            frame_texts.append((ts, [g["text"] for g in grouped]))
        except Exception:
            continue
    frame_texts.sort(key=lambda x: x[0])
    return lyric_lines_in_range(frame_texts, t0, t1)


# ---------------------------------------------------------------- learning
def _norm_text(text: Any) -> str:
    return re.sub(r"[\W_]+", "", _halfwidth(str(text or ""))).lower()


def _record_id(norm_title: str, norm_credit: str) -> str:
    return hashlib.sha1(f"{norm_title}|{norm_credit}".encode("utf-8")).hexdigest()[:12]


def _is_auto_title(title: str, video_title: str) -> bool:
    t = title.strip()
    if not t or " - Track " in t or re.match(r"^\[.*\]$", t):
        return True
    nt, nv = _norm_text(t), _norm_text(video_title)
    if nv and (nt == nv or nv in nt):
        return True
    return False


def _overlap(a: set[int] | frozenset[int], b: set[int] | frozenset[int]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def remember_song(
    title: str,
    composer: str = "",
    copyright: str = "",
    artist: str = "",
    lyric_lines: list[str] | None = None,
    source_type: str = "card",
    ref: str = "",
    video_title: str = "",
) -> bool:
    """Upsert a song into the local memory. Returns True when the store changed. Never raises."""
    try:
        title = str(title or "").strip()
        composer = str(composer or "").strip()
        copyright = str(copyright or "").strip()
        artist = str(artist or "").strip()
        if _is_auto_title(title, video_title):
            return False
        if source_type not in ("card", "user", "web"):
            source_type = "card"
        lines = [str(x).strip() for x in (lyric_lines or []) if str(x).strip()]
        norm_title = _norm_text(title)
        norm_credit = _norm_text(copyright or composer)
        if not norm_title:
            return False
        is_user = source_type == "user"

        with _lock:
            data = _read_store(LOCAL_PATH)
            songs: list[dict[str, Any]] = data["songs"]
            new_fp = fingerprint_lines(lines)

            target: dict[str, Any] | None = None
            rid = _record_id(norm_title, norm_credit)
            for s in songs:
                if s["id"] == rid:
                    target = s
                    break
            if target is None:
                for s in songs:  # same title, and one side has no credit
                    if _norm_text(s.get("title")) == norm_title:
                        sc = _norm_text(s.get("copyright") or s.get("composer"))
                        if not sc or not norm_credit or sc == norm_credit:
                            target = s
                            break
            if target is None and new_fp:
                best, best_ov = None, 0.0
                for s in songs:
                    ov = _overlap(new_fp, set(s["fp"]))
                    if ov > best_ov:
                        best, best_ov = s, ov
                if best is not None:
                    if is_user and best_ov >= USER_MERGE_OVERLAP:
                        target = best
                    elif best_ov >= MERGE_OVERLAP:
                        ratio = difflib.SequenceMatcher(None, norm_title, _norm_text(best.get("title"))).ratio()
                        if ratio >= MERGE_TITLE_RATIO:
                            target = best

            if target is None:
                if len(lines) < MIN_LYRIC_LINES_NEW or not new_fp:
                    return False
                target = {
                    "id": rid, "title": title, "composer": composer, "copyright": copyright, "artist": artist,
                    "fp": [], "sources": [], "updated": _today(), "lyrics": [],
                }
                songs.append(target)

            before = json.dumps(target, ensure_ascii=False, sort_keys=True)

            # credits: never blank a filled field; a user edit may overwrite
            if is_user:
                target["title"] = title
            for key, val in (("composer", composer), ("copyright", copyright), ("artist", artist)):
                if val and (is_user or not target.get(key)):
                    target[key] = val
                else:
                    target.setdefault(key, "")

            # lyrics: merge + dedupe by normalised text, cap
            have = list(target.get("lyrics") or [])
            seen = {_norm_text(x) for x in have}
            for ln in lines:
                k = _norm_text(ln)
                if k and k not in seen:
                    seen.add(k)
                    have.append(ln)
            target["lyrics"] = have[:MAX_LYRIC_LINES]
            target["fp"] = sorted(fingerprint_lines(target["lyrics"]) | {int(x) for x in target.get("fp") or []})

            src = {"type": source_type, "ref": str(ref or ""), "at": _today()}
            if not any(x.get("type") == src["type"] and x.get("ref") == src["ref"] for x in target.setdefault("sources", [])):
                target["sources"].append(src)

            after = json.dumps(target, ensure_ascii=False, sort_keys=True)
            if after == before:
                return False
            target["updated"] = _today()
            _write_store(LOCAL_PATH, data)
            _invalidate()
            return True
    except Exception:
        return False


# ---------------------------------------------------------------- export / validate
def export_bundled(out_path: Path | str, db_version: str) -> tuple[int, int]:
    """Write a bundled-format file from the local memory. Returns (written, skipped_for_too_few_fingerprints)."""
    local = _read_store(LOCAL_PATH)
    songs: list[dict[str, Any]] = []
    skipped = 0
    for s in sorted(local["songs"], key=lambda r: str(r.get("id"))):
        fp = sorted({int(x) for x in s.get("fp") or []})[:20000]
        if len(fp) < 12:
            skipped += 1
            continue
        songs.append({
            "id": str(s["id"]),
            "title": str(s.get("title") or "")[:60],
            "composer": str(s.get("composer") or "")[:200],
            "copyright": str(s.get("copyright") or "")[:200],
            "artist": str(s.get("artist") or "")[:200],
            "fp": fp,
            "sources": [
                {"type": x["type"], "ref": str(x.get("ref") or ""), "at": str(x.get("at") or "")}
                for x in s.get("sources") or [] if x.get("type") in ("card", "user", "web")
            ],
            "updated": str(s.get("updated") or ""),
        })
    out = {"format": DB_FORMAT, "format_version": FORMAT_VERSION, "db_version": db_version,
           "fingerprint": FINGERPRINT_ID, "songs": songs}
    _write_store(Path(out_path), out)
    return len(songs), skipped


def _find_forbidden_keys(obj: Any, path: str = "$") -> list[str]:
    bad: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in _LYRIC_KEYS:
                bad.append(f"{path}.{k}")
            bad.extend(_find_forbidden_keys(v, f"{path}.{k}"))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            bad.extend(_find_forbidden_keys(v, f"{path}[{i}]"))
    return bad


def validate_bundled(data: Any) -> list[str]:
    """Return a list of problems with a bundled-format DB (empty list = valid)."""
    errs: list[str] = []
    if not isinstance(data, dict):
        return ["top level is not an object"]
    errs += [f"forbidden key {p}" for p in _find_forbidden_keys(data)]
    if data.get("format") != DB_FORMAT:
        errs.append(f"format must be {DB_FORMAT!r}")
    if data.get("format_version") != FORMAT_VERSION:
        errs.append("format_version must be 1")
    if data.get("fingerprint") != FINGERPRINT_ID:
        errs.append(f"fingerprint must be {FINGERPRINT_ID!r}")
    if not isinstance(data.get("db_version"), str) or not re.match(r"^\d+\.\d+\.\d+$", data.get("db_version") or ""):
        errs.append("db_version must be a string like 1.2.3")
    songs = data.get("songs")
    if not isinstance(songs, list):
        errs.append("songs must be a list")
        return errs
    ids: set[str] = set()
    for n, s in enumerate(songs):
        where = f"songs[{n}]"
        if not isinstance(s, dict):
            errs.append(f"{where}: not an object")
            continue
        sid = s.get("id")
        if not isinstance(sid, str) or not sid:
            errs.append(f"{where}: id must be a non-empty string")
        elif sid in ids:
            errs.append(f"{where}: duplicate id {sid}")
        else:
            ids.add(sid)
        for key, limit in (("title", 60), ("composer", 200), ("copyright", 200), ("artist", 200)):
            v = s.get(key)
            if not isinstance(v, str):
                errs.append(f"{where}: {key} must be a string")
            elif len(v) > limit:
                errs.append(f"{where}: {key} longer than {limit}")
        fp = s.get("fp")
        if not isinstance(fp, list) or not all(isinstance(x, int) and not isinstance(x, bool) for x in fp):
            errs.append(f"{where}: fp must be a list of ints")
        else:
            if not all(0 <= x < 2 ** 32 for x in fp):
                errs.append(f"{where}: fp value out of range 0..2^32-1")
            if any(a >= b for a, b in zip(fp, fp[1:])):
                errs.append(f"{where}: fp must be sorted and unique")
            if not 12 <= len(fp) <= 20000:
                errs.append(f"{where}: fp has {len(fp)} entries (need 12..20000)")
        srcs = s.get("sources")
        if not isinstance(srcs, list):
            errs.append(f"{where}: sources must be a list")
        else:
            for m, src in enumerate(srcs):
                if not isinstance(src, dict) or src.get("type") not in ("card", "user", "web"):
                    errs.append(f"{where}.sources[{m}]: bad type")
                    continue
                if not isinstance(src.get("ref"), str):
                    errs.append(f"{where}.sources[{m}]: ref must be a string")
                elif src["type"] == "web" and not re.match(r"^https?://\S+$", src["ref"]):
                    errs.append(f"{where}.sources[{m}]: web ref must be an http(s) URL")
                if not isinstance(src.get("at"), str):
                    errs.append(f"{where}.sources[{m}]: at must be a string")
        if not isinstance(s.get("updated"), str):
            errs.append(f"{where}: updated must be a string")
        # lyrics smuggled into any string value
        def walk(o: Any, p: str) -> None:
            if isinstance(o, str):
                if _CJK_LONG_RUN_RE.search(o):
                    errs.append(f"{p}: contains a run of 20+ CJK characters")
            elif isinstance(o, dict):
                for k, v in o.items():
                    walk(v, f"{p}.{k}")
            elif isinstance(o, list):
                for i, v in enumerate(o):
                    if not isinstance(v, (int, float)):
                        walk(v, f"{p}[{i}]")
        walk(s, where)
    return errs


# ---------------------------------------------------------------- seed (rebuild from caches)
def seed_from_caches(cache_dir: Path | str | None = None, fresh: bool = False) -> tuple[int, int]:
    """Learn card-titled segments from the SAVED state.json of every cached video.
    Note: state.json may hold titles from an older OCR version; prefer `python -m backend.learn_video --rescan`,
    which re-reads the cached frames with the current code. Returns (segments_offered, store_changes)."""
    root = Path(cache_dir) if cache_dir is not None else CACHE_DIR
    if fresh:
        with _lock:
            _write_store(LOCAL_PATH, _empty_local())
            _invalidate()
    offered = changed = 0
    for sf in sorted(root.glob("*/state.json")):
        vdir = sf.parent
        if not (vdir / "ocr_frames.json").exists():
            continue
        try:
            state = json.loads(sf.read_text(encoding="utf-8"))
        except Exception:
            continue
        meta = state.get("meta") or {}
        vid = str(state.get("video_id") or meta.get("video_id") or vdir.name)
        vtitle = str(meta.get("raw_title") or meta.get("title") or "")
        channel = str(meta.get("artist") or "")
        for seg in state.get("segments") or []:
            if not (seg.get("enabled", True) and seg.get("ocr_matched") and seg.get("title")):
                continue
            lines = video_lyric_lines(vdir, float(seg["start"]), float(seg["end"]), channel)
            offered += 1
            if remember_song(seg.get("title", ""), seg.get("composer", ""), seg.get("copyright", ""),
                             seg.get("artist", ""), lines, "card", vid, vtitle):
                changed += 1
    return offered, changed


def _main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="python -m backend.song_memory")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_exp = sub.add_parser("export", help="write a bundled-format DB from the local memory")
    p_exp.add_argument("out")
    p_exp.add_argument("--db-version", required=True)
    p_val = sub.add_parser("validate", help="check a bundled-format DB")
    p_val.add_argument("file")
    p_seed = sub.add_parser("seed", help="learn from saved cache/*/state.json (prefer learn_video --rescan)")
    p_seed.add_argument("--fresh", action="store_true", help="start from an empty local memory (default: merge)")
    p_add = sub.add_parser("add", help="add a song from lyrics found on the web (lyrics stay on this PC)")
    p_add.add_argument("--title", required=True)
    p_add.add_argument("--composer", default="")
    p_add.add_argument("--copyright", default="")
    p_add.add_argument("--artist", default="")
    p_add.add_argument("--lyrics-file", required=True, help="UTF-8 text file, one lyric line per line")
    p_add.add_argument("--source", required=True, help="http(s) URL the lyrics/credits came from")
    args = ap.parse_args(argv)

    if args.cmd == "add":
        if not re.match(r"^https?://", args.source):
            print("--source must be an http(s) URL")
            return 1
        lines = [ln.strip() for ln in Path(args.lyrics_file).read_text(encoding="utf-8").splitlines() if ln.strip()]
        ok = remember_song(args.title, args.composer, args.copyright, args.artist, lines, "web", args.source)
        print(("added/updated" if ok else "NOT added (too few lyric lines, auto-like title, or no change)") + f"; {stats()}")
        return 0 if ok else 1

    if args.cmd == "export":
        n, skipped = export_bundled(args.out, args.db_version)
        errs = validate_bundled(json.loads(Path(args.out).read_text(encoding="utf-8")))
        print(f"exported {n} songs ({skipped} skipped: too few fingerprints) -> {args.out}")
        for e in errs[:20]:
            print("PROBLEM:", e)
        return 1 if errs else 0
    if args.cmd == "validate":
        try:
            data = json.loads(Path(args.file).read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"cannot read {args.file}: {exc}")
            return 1
        errs = validate_bundled(data)
        for e in errs[:50]:
            print("PROBLEM:", e)
        songs = data.get("songs") if isinstance(data, dict) else None
        print(f"{len(songs) if isinstance(songs, list) else '?'} songs, {len(errs)} problem(s)")
        return 1 if errs else 0
    if args.cmd == "seed":
        offered, changed = seed_from_caches(fresh=args.fresh)
        print(f"seed: {offered} card-titled segments, {changed} store updates; {stats()}")
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
