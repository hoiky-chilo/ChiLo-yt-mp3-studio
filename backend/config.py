from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
MODELS_DIR = ROOT_DIR / "models"
CACHE_DIR = ROOT_DIR / "cache"
WEB_DIR = Path(__file__).resolve().parent / "web"
SETTINGS_FILE = ROOT_DIR / "settings.json"
LOCAL_GUARD_FILE = ROOT_DIR / "local_guard.json"

DEFAULT_PORT = 8788
DEFAULT_HOST = "127.0.0.1"
MAX_CACHED_VIDEOS = 5
CACHE_MAX_AGE_HOURS = 48.0
MAX_PLAYLIST_ITEMS = 100

DEFAULT_OUTPUT_DIR = str(Path.home() / "Music" / "YT-MP3")

DEFAULT_SPLIT_PARAMS: dict[str, Any] = {
    "min_song_sec": 75.0,
    "music_thresh": 0.26,
    "speech_thresh": 0.36,
    "merge_gap_sec": 3.8,
    "pad_start_sec": 1.2,
    "pad_end_sec": 1.8,
    "silence_db": -42.0,
    "require_vocals": True,
}

DEFAULT_SETTINGS: dict[str, Any] = {
    "output_dir": DEFAULT_OUTPUT_DIR,
    "recent_dirs": [DEFAULT_OUTPUT_DIR],
    "quality": "320k",
    "split_mode": "auto",  # "auto" | "single" | "ai"
    "ocr_screen_cards": True,
    "fade_edges": True,
    "clean_titles": True,
    "split_params": dict(DEFAULT_SPLIT_PARAMS),
}

# Standard OS system directories protected against accidental overwrites
SYSTEM_FORBIDDEN_PREFIXES = [
    Path("C:/Windows"),
    Path("C:/Program Files"),
    Path("C:/Program Files (x86)"),
]


def _load_extra_guards() -> tuple[list[Path], list[str]]:
    prefixes: list[Path] = []
    substrings: list[str] = []
    if LOCAL_GUARD_FILE.exists():
        try:
            raw = json.loads(LOCAL_GUARD_FILE.read_text(encoding="utf-8"))
            for p in raw.get("forbidden_prefixes") or []:
                expanded = os.path.expandvars(os.path.expanduser(str(p)))
                prefixes.append(Path(expanded))
            for s in raw.get("forbidden_substrings") or []:
                substrings.append(str(s).lower())
        except Exception:
            pass
    return prefixes, substrings


def is_forbidden_path(target: str | Path) -> tuple[bool, str]:
    raw = str(target or "").strip()
    if not raw:
        return True, "路徑唔可以空白 / Path cannot be empty"
    norm_target = os.path.normcase(os.path.abspath(os.path.expanduser(raw))).rstrip("\\/")

    extra_prefixes, extra_subs = _load_extra_guards()
    for sub in extra_subs:
        if sub and sub in norm_target:
            return True, "受保護路徑，禁止寫入或存取 / Protected path"

    for prefix in SYSTEM_FORBIDDEN_PREFIXES + extra_prefixes:
        norm_p = os.path.normcase(os.path.abspath(str(prefix))).rstrip("\\/")
        if norm_target == norm_p or norm_target.startswith(norm_p + os.sep):
            return True, "受保護系統或私密資料夾，禁止存取 / Protected system directory"

    if len(norm_target) <= 3 and norm_target.endswith(":"):
        return True, "請揀選具體資料夾，唔好直接寫入磁碟機根目錄 / Please choose a subfolder instead of drive root"

    return False, ""


def load_settings() -> dict[str, Any]:
    data = json.loads(json.dumps(DEFAULT_SETTINGS))
    if SETTINGS_FILE.exists():
        try:
            saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                for k, v in saved.items():
                    if k == "split_params" and isinstance(v, dict):
                        data["split_params"].update(v)
                    else:
                        data[k] = v
        except Exception:
            pass
    blocked, _ = is_forbidden_path(data.get("output_dir", DEFAULT_OUTPUT_DIR))
    if blocked:
        data["output_dir"] = DEFAULT_OUTPUT_DIR
    return data


def save_settings(updates: dict[str, Any]) -> dict[str, Any]:
    current = load_settings()
    if "output_dir" in updates and updates["output_dir"]:
        out_dir = str(Path(updates["output_dir"]).expanduser().resolve())
        blocked, reason = is_forbidden_path(out_dir)
        if blocked:
            raise ValueError(reason)
        updates["output_dir"] = out_dir
        recent = [out_dir] + [d for d in current.get("recent_dirs", []) if d != out_dir]
        current["recent_dirs"] = recent[:8]

    for k, v in updates.items():
        if k == "split_params" and isinstance(v, dict):
            current["split_params"].update(v)
        elif k in DEFAULT_SETTINGS:
            current[k] = v

    SETTINGS_FILE.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
    return current
