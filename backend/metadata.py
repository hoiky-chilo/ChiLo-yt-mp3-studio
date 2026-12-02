from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, urlparse

NOISE_PATTERNS = [
    r"\[\s*(?:official\s*)?(?:music\s*)?(?:video|mv|audio|lyric\s*video|hd|4k|hq|live|pv|full\s*ver\.?)\s*\]",
    r"\(\s*(?:official\s*)?(?:music\s*)?(?:video|mv|audio|lyric\s*video|hd|4k|hq|pv)\s*\)",
    r"【\s*(?:official|mv|hd|4k|高音質|官方[^\】]*|完整版|純享版)\s*】",
    r"\b(?:official\s+music\s+video|official\s+video|official\s+audio|lyric\s+video)\b",
]

NON_SONG_KEYWORDS = [
    "intro", "outro", "opening", "ending", "talking", "talk", "mc", "interview",
    "chat", "countdown", "ranking", "chart", "preview", "recap", "digest",
    "開場", "結尾", "訪問", "訪談", "傾偈", "閒聊", "主持", "排行榜", "倒數", "預告", "回顧", "介紹",
    "オープニング", "エンディング", "トーク", "雑談", "ランキング", "インタビュー", "企画", "告知",
]

TIMESTAMP_RE = re.compile(r"(?<!\d)(?:(\d{1,2}):)?(\d{1,2}):(\d{2})(?:\.(\d{1,2}))?(?!\d)")


def extract_video_id(url: str) -> str | None:
    url = (url or "").strip()
    if not url:
        return None
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", url):
        return url
    # Handle mobile Share Sheet strings that include title text before the URL
    m_url = re.search(r"https?://[^\s<>\"']+", url)
    if m_url:
        url = m_url.group(0)
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    if "youtu.be" in host:
        vid = parsed.path.lstrip("/").split("/")[0]
        return vid if re.fullmatch(r"[A-Za-z0-9_-]{11}", vid) else None
    if "youtube.com" in host:
        qs = parse_qs(parsed.query)
        if "v" in qs and qs["v"]:
            vid = qs["v"][0]
            if re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
                return vid
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) >= 2 and parts[0] in ("shorts", "live", "embed", "v"):
            vid = parts[1]
            if re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
                return vid
    return None


def canonical_yt_url(url_or_id: str) -> str:
    vid = extract_video_id(url_or_id)
    if not vid:
        return url_or_id.strip()
    return f"https://www.youtube.com/watch?v={vid}"


def extract_playlist_id(url: str) -> str | None:
    url = (url or "").strip()
    if not url:
        return None
    m_url = re.search(r"https?://[^\s<>\"']+", url)
    if m_url:
        url = m_url.group(0)
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    if "youtube.com" in host or "youtu.be" in host:
        qs = parse_qs(parsed.query)
        if "list" in qs and qs["list"]:
            pid = qs["list"][0].strip()
            if re.fullmatch(r"[A-Za-z0-9_-]{2,128}", pid):
                return pid
    return None


def is_radio_mix_playlist(playlist_id: str | None) -> bool:
    """Return True for infinite auto-mixes (RD...) or private account queues (WL/LL), except curated YTM playlists (RDCLAK...)."""
    if not playlist_id:
        return True
    pid = playlist_id.strip()
    if pid in ("WL", "LL", "LM"):
        return True
    if pid.startswith("RD") and not pid.startswith("RDCLAK"):
        return True
    return False


def is_pure_playlist_url(url: str) -> bool:
    """True when URL points to a playlist page (no individual video v= parameter)."""
    pid = extract_playlist_id(url)
    return bool(pid) and extract_video_id(url) is None


def has_user_playlist(url: str) -> bool:
    """True when URL carries a finite, shareable playlist/album list= parameter."""
    pid = extract_playlist_id(url)
    return bool(pid) and not is_radio_mix_playlist(pid)


def canonical_playlist_url(url_or_id: str) -> str:
    pid = extract_playlist_id(url_or_id)
    if not pid and re.fullmatch(r"[A-Za-z0-9_-]{6,128}", (url_or_id or "").strip()):
        pid = url_or_id.strip()
    if not pid:
        return (url_or_id or "").strip()
    return f"https://www.youtube.com/playlist?list={pid}"


def clean_playlist_title(raw_title: str) -> str:
    t = (raw_title or "").strip()
    t = re.sub(r"^Album\s*[-–—:]\s*", "", t, flags=re.IGNORECASE).strip()
    return t or "YouTube Playlist"


def clean_channel_name(channel: str) -> str:
    if not channel:
        return "Unknown Artist"
    cleaned = re.sub(r"\s*-\s*Topic$", "", channel.strip(), flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*(?:Official\s+Channel|Official|VEVO)$", "", cleaned, flags=re.IGNORECASE).strip()
    return cleaned or channel.strip()


def clean_track_title(raw_title: str, default_artist: str = "") -> tuple[str, str]:
    """Return (cleaned_title, detected_artist_or_default)."""
    t = (raw_title or "").strip()
    for pat in NOISE_PATTERNS:
        t = re.sub(pat, "", t, flags=re.IGNORECASE)

    # Strip leading numbering like "01.", "1)", "#02 - "
    t = re.sub(r"^\s*(?:#?\d{1,2}[\.\)\-:\s]+)", "", t)
    t = re.sub(r"\s{2,}", " ", t).strip(" -–—|｜/／·•\t")

    artist = default_artist
    # Check Japanese/Chinese bracketed song quote: Artist「Song」 or Artist『Song』 (only when not nested inside 《...》)
    if "《" not in t and "》" not in t:
        m_quote = re.match(r"^([^「『]{1,40}?)\s*[「『](.+?)[」』](.*)$", t)
        if m_quote:
            cand_artist = m_quote.group(1).strip(" -–—|｜/／")
            cand_song = (m_quote.group(2) + " " + m_quote.group(3)).strip()
            if cand_artist and cand_song:
                return cand_song, cand_artist

    # Check "Artist - Title" split
    for sep in (" - ", " – ", " — ", " / "):
        if sep in t:
            left, right = t.split(sep, 1)
            left, right = left.strip(), right.strip()
            if left and right and len(left) <= 45:
                return right, left

    return (t or raw_title.strip() or "Track"), artist


def is_likely_non_song_label(label: str) -> bool:
    low = (label or "").lower().strip()
    if not low:
        return False
    for kw in NON_SONG_KEYWORDS:
        if kw in low:
            # Make sure we don't accidentally skip a song literally titled with a common word if long,
            # unless it's clearly a section marker
            if kw in ("talk", "intro", "outro", "mc", "opening", "ending"):
                if re.search(rf"(?:^|[\W_]){re.escape(kw)}(?:$|[\W_])", low):
                    return True
            else:
                return True
    return False


def parse_timestamp_str(ts_str: str) -> float | None:
    m = TIMESTAMP_RE.search(ts_str.strip())
    if not m:
        return None
    h = int(m.group(1)) if m.group(1) else 0
    mins = int(m.group(2))
    secs = int(m.group(3))
    frac = float(f"0.{m.group(4)}") if m.group(4) else 0.0
    return h * 3600 + mins * 60 + secs + frac


def format_timestamp(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    total_sec = int(seconds)
    tenths = int(round((seconds - total_sec) * 10))
    if tenths == 10:
        total_sec += 1
        tenths = 0
    h = total_sec // 3600
    m = (total_sec % 3600) // 60
    s = total_sec % 60
    if h > 0:
        return f"{h}:{m:02d}:{s:02d}.{tenths}"
    return f"{m:02d}:{s:02d}.{tenths}"


BIBLE_OR_CLOCK_RE = re.compile(
    r"(?:經文|福音|使徒行傳|羅馬書|哥林多|加拉太|以弗所|腓立比|歌羅西|帖撒羅尼迦|提摩太|提多|希伯來|雅各書|彼得|約翰|猶大書|啟示錄|創世記|出埃及記|利未記|民數記|申命記|約書亞|士師記|撒母耳|列王紀|歷代志|以斯拉|尼希米|以斯帖|約伯記|詩篇|箴言|傳道書|雅歌|以賽亞|耶利米|以西結|但以理|何西阿|約珥|阿摩司|俄巴底亞|約拿|彌迦|那鴻|哈巴谷|西番雅|哈該|撒迦利亞|瑪拉基)\s*\d{1,3}:\d{1,3}"
    r"|\b\d{1,2}:\d{2}\s*(?:am|pm|a\.m\.|p\.m\.)\b",
    re.IGNORECASE,
)


def parse_timestamps_from_text(
    text: str,
    total_duration: float,
    default_artist: str = "",
    clean_titles: bool = True,
) -> list[dict[str, Any]]:
    if not text or not total_duration:
        return []

    entries: list[tuple[float, float | None, str]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or "http://" in line or "https://" in line:
            continue
        if BIBLE_OR_CLOCK_RE.search(line):
            continue
        matches = list(TIMESTAMP_RE.finditer(line))
        if not matches:
            continue

        first = matches[0]
        start_sec = (
            (int(first.group(1)) if first.group(1) else 0) * 3600
            + int(first.group(2)) * 60
            + int(first.group(3))
            + (float(f"0.{first.group(4)}") if first.group(4) else 0.0)
        )
        if start_sec >= total_duration:
            continue

        end_sec: float | None = None
        if len(matches) >= 2:
            second = matches[1]
            between = line[first.end():second.start()].strip()
            if between in ("-", "–", "—", "~", "～", "to", "至"):
                cand_end = (
                    (int(second.group(1)) if second.group(1) else 0) * 3600
                    + int(second.group(2)) * 60
                    + int(second.group(3))
                    + (float(f"0.{second.group(4)}") if second.group(4) else 0.0)
                )
                if cand_end > start_sec:
                    end_sec = min(cand_end, total_duration)
                label = (line[:first.start()] + " " + line[second.end():]).strip()
            else:
                label = (line[:first.start()] + " " + line[first.end():]).strip()
        else:
            label = (line[:first.start()] + " " + line[first.end():]).strip()

        label = re.sub(r"^[\s\-\–\—\~\|｜:\)\]\.]+|[\s\-\–\—\~\|｜:\(\[]+$", "", label).strip()
        if not label:
            label = f"Track {len(entries) + 1:02d}"
        entries.append((start_sec, end_sec, label))

    if len(entries) < 2:
        return []

    # Sort & deduplicate timestamps
    entries.sort(key=lambda x: x[0])
    deduped: list[tuple[float, float | None, str]] = []
    for st, en, lbl in entries:
        if deduped and abs(st - deduped[-1][0]) < 1.5:
            continue
        deduped.append((st, en, lbl))

    if len(deduped) < 2:
        return []

    segments: list[dict[str, Any]] = []
    for idx, (st, explicit_end, lbl) in enumerate(deduped):
        next_st = deduped[idx + 1][0] if idx + 1 < len(deduped) else total_duration
        en = explicit_end if (explicit_end and explicit_end <= next_st) else next_st
        if en - st < 5.0:
            continue
        skip = is_likely_non_song_label(lbl)
        title, artist = clean_track_title(lbl, default_artist) if clean_titles else (lbl, default_artist)
        segments.append({
            "start": round(st, 1),
            "end": round(en, 1),
            "title": title,
            "artist": artist,
            "enabled": not skip,
            "kind": "talk" if skip else "song",
            "source": "timestamps",
        })
    return segments


def _derive_show_artist_and_album(raw_title: str, channel: str, upload_date: str, clean_main_title: str, detected_artist: str) -> tuple[str, str]:
    """Smart Artist & Album defaults for Worship recordings and TV Music Shows (e.g. Chill Club)."""
    # 1. Worship / Church Service pattern (e.g. 【網上崇拜】《奧德賽》...｜20261114)
    if "崇拜" in raw_title:
        m_date = re.search(r"(20\d{6})", raw_title)
        date_str = m_date.group(1) if m_date else (upload_date if len(upload_date) == 8 else "")
        ch_base = channel.strip() or detected_artist
        album = f"{ch_base} 崇拜 {date_str}".strip()
        return ch_base, album

    # 2. TV Music Show pattern (e.g. 《Chill Club》 EP 322 - 晚安莉莉)
    m_cc = re.match(r"^(《\s*chill\s*club\s*》(?:\s*ep\s*\d+)?)\s*[-–—💙｜|:\s]*(.*)$", raw_title.strip(), flags=re.IGNORECASE)
    if m_cc:
        show_album = re.sub(r"\s+", " ", m_cc.group(1)).strip()
        rest = m_cc.group(2).strip()
        # Extract performer before song brackets if any
        guest = re.split(r"[《「『]", rest)[0].strip(" -–—💙")
        return (guest or channel), show_album

    return detected_artist, clean_main_title


def extract_metadata_and_initial_chapters(info: dict[str, Any], clean_titles: bool = True) -> dict[str, Any]:
    vid = info.get("id") or ""
    raw_title = info.get("title") or "YouTube Audio"
    channel = clean_channel_name(info.get("artist") or info.get("channel") or info.get("uploader") or "")
    duration = float(info.get("duration") or 0.0)
    upload_date = info.get("upload_date") or ""
    year = upload_date[:4] if len(upload_date) >= 4 else ""
    thumbnail = info.get("thumbnail") or ""
    description = info.get("description") or ""

    clean_main_title, detected_artist = clean_track_title(raw_title, channel) if clean_titles else (raw_title, channel)
    detected_artist, default_album = _derive_show_artist_and_album(
        raw_title, channel, upload_date, clean_main_title, detected_artist
    )
    album = info.get("album") or default_album

    # 1. Native YouTube chapters
    segments: list[dict[str, Any]] = []
    yt_chapters = info.get("chapters") or []
    if isinstance(yt_chapters, list) and len(yt_chapters) >= 2:
        for idx, ch in enumerate(yt_chapters):
            st = float(ch.get("start_time") or 0.0)
            en = float(ch.get("end_time") or duration)
            if en - st < 5.0:
                continue
            raw_ch_title = (ch.get("title") or f"Track {idx + 1:02d}").strip()
            skip = is_likely_non_song_label(raw_ch_title)
            title, tr_artist = (
                clean_track_title(raw_ch_title, detected_artist)
                if clean_titles
                else (raw_ch_title, detected_artist)
            )
            segments.append({
                "start": round(st, 1),
                "end": round(en, 1),
                "title": title,
                "artist": tr_artist,
                "enabled": not skip,
                "kind": "talk" if skip else "song",
                "source": "chapters",
            })

    # 2. Fallback to description timestamps
    if not segments and description and duration > 0:
        segments = parse_timestamps_from_text(description, duration, detected_artist, clean_titles=clean_titles)

    return {
        "video_id": vid,
        "url": canonical_yt_url(vid or info.get("webpage_url") or ""),
        "raw_title": raw_title,
        "title": clean_main_title,
        "artist": detected_artist,
        "album": album,
        "year": year,
        "duration": round(duration, 1),
        "thumbnail": thumbnail,
        "has_chapters": len(segments) >= 2,
        "chapters_source": segments[0]["source"] if segments else None,
        "segments": segments,
    }
