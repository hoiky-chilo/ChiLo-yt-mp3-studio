# Song memory & bundled song database

When a song has no title card on screen, ChiLo YT-MP3 Studio can still name it from the lyrics shown on screen.
It compares the OCR'd lyric lines with songs it already knows. Everything runs offline on the CPU, and a lookup takes well under a millisecond.

| Store | File | In git? | Contains lyrics? |
|---|---|---|---|
| Local memory | `song_memory.json` (repo root) | No (`.gitignore`) | Yes, private to this PC |
| Bundled database | `data/song_db.json` | Yes, shipped with the repo | **No**: fingerprints and credits only |

The app reads both. If the same song id is in both, the local copy wins.

## How the local memory learns

- **Title cards**: each song titled from an on-screen card is remembered together with the lyric lines shown during it.
- **Your edits**: re-exporting after you type or correct a title in the workbench remembers that song (source `user`).
- Songs that the memory itself named are **not** learned again, so a wrong match cannot reinforce itself.

## Record format (bundled database)

```json
{
  "format": "chilo-song-db",
  "format_version": 1,
  "db_version": "2026.12.1",
  "fingerprint": "cjk4-sha1-32",
  "songs": [
    {
      "id": "3f1c0a9b7d2e",
      "title": "願祢公義降臨",
      "composer": "方文聰",
      "copyright": "Worship Nations",
      "artist": "Worship Nations",
      "fp": [10422, 88213, 409912773],
      "sources": [{"type": "card", "ref": "VIDEO_ID", "at": "2026-11-30"}],
      "updated": "2026-11-30"
    }
  ]
}
```

- `fp` lists the lyric fingerprint hashes as sorted unique integers.
- `sources[].type` is `card` (on-screen title card; `ref` = YouTube video id), `user` (manual edit), or `web` (`ref` = the http(s) URL the lyrics and credits came from).

## Fingerprint `cjk4-sha1-32`

1. Normalise each lyric line: keep CJK ideographs and `[a-z0-9]` only, lowercased, with full-width letters and digits made half-width. Do **not** convert characters (祢 stays 祢).
2. Grams: every overlapping 4-character window of each CJK run, and every overlapping 3-word window of Latin words. Lines shorter than one gram contribute nothing.
3. Hash: `int(sha1(("v1|" + gram).encode("utf-8")).hexdigest()[:8], 16)`.

A match needs at least 12 shared hashes. The shared hashes must also cover at least 30% of the query, and the best song must have at least 1.6× the runner-up's hits. Short 4-character windows survive OCR errors of one or two characters per line. They cannot be turned back into the lyrics.

## Rules for the public database

1. **No lyrics, ever.** No `lyrics`, `lines` or `text` keys, and no credit field containing a run of 20 or more CJK characters. Lyrics are copyrighted, and many worship songs are licensed through CCLI.
2. **Titles and credits as published.** Use the title card or the publisher's own page, in Traditional Chinese as shown, with 祢/你 exactly as printed. Do not invent or "tidy" credits.
3. **Every song has a source.** A `web` source must be the URL the data came from. Fill credits from the web only when two independent sources agree.
4. `python -m backend.song_memory validate data/song_db.json` must pass.

## Tools

```bash
python -m backend.learn_video URL [URL ...]   # learn from title cards, no MP3 export
python -m backend.learn_video --rescan        # re-learn all cached videos with the current code
python -m backend.song_memory add --title T --composer C --copyright P --lyrics-file lyrics.txt --source https://...
python -m backend.song_memory export data/song_db.json --db-version 2026.12.1
python -m backend.song_memory validate data/song_db.json
```

- `learn_video` costs one YouTube lookup plus keyframe fetches per new video; cached videos cost nothing. **Leave hours between new videos.** Scanning many videos quickly makes YouTube block the IP ("Sign in to confirm you're not a bot"). If that happens, stop for 24 hours.
- `add` keeps the lyrics in the local memory only. Keep the lyrics text file outside the repo.
- `export` writes every local-memory song, without lyrics. Keep the same local memory between batches, so each export is a superset of the previous one.

## Release workflow for database updates

1. Work in a clone, not in someone's running install.
2. Learn (`learn_video` and/or `add`), then `export` with the next `db_version` (`YYYY.MM.N`), then `validate`.
3. Commit **only** `data/song_db.json` on a branch `song-db/YYYY.MM.N`. Push it and open a pull request to `main`. List the songs added or changed and their sources in the PR.
4. A maintainer reviews and merges, then tags `song-db-YYYY.MM.N`. Users get it with `git pull`.
