from __future__ import annotations

import glob
import os
import shutil
from typing import Any


def _find_deno() -> str | None:
    found = shutil.which("deno")
    if found:
        return found
    # winget install location: a freshly installed PATH may not reach an already-running process
    local = os.environ.get("LOCALAPPDATA")
    if local:
        pattern = os.path.join(local, "Microsoft", "WinGet", "Packages", "DenoLand.Deno_*", "deno.exe")
        hits = sorted(glob.glob(pattern))
        if hits:
            return hits[-1]
    return None


def base_ydl_opts(*, allow_playlist: bool = False) -> dict[str, Any]:
    """Shared yt-dlp options; enables every JS runtime (deno / node) found so YouTube's JS challenges can be solved."""
    opts: dict[str, Any] = {"quiet": True, "no_warnings": True}
    if not allow_playlist:
        opts["noplaylist"] = True
    runtimes: dict[str, dict[str, Any]] = {}
    deno = _find_deno()
    if deno:
        runtimes["deno"] = {"path": deno}
    if shutil.which("node"):
        runtimes["node"] = {}
    if runtimes:
        opts["js_runtimes"] = runtimes
    return opts
