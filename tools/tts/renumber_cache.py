"""Shift the TTS cache of a book after chapters were inserted into its source.

Bundles are keyed by chapter *number* (``cache/tts/<xx>/<sha1>.mp3`` where the
sha1 hashes ``(ver, voice, book, ch)``), not by the chapter's text, so inserting
chapters renumbers everything after the first insertion point: chapter 330 would
play chapter 259's audio. Re-rendering is the alternative and costs hours, so
this tool moves each bundle's two files to the key its chapter now owns and
updates the manifest row (the ``para`` rows hang off ``chapter.id``, which does
not change, so paragraph lookups keep working untouched).

Insertion points are positions in the *new* numbering — the same numbers given
to ``tools/epub/realign_translated.py --insert``:

    python tools/tts/renumber_cache.py --book 重燃青葱时代 \\
        --insert 167 --insert 170 --insert 176 --insert 260 [--voice NAME] [--dry-run]
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))

from pytb.tts.cache import _CACHE_VER, TTSChapterCache  # noqa: E402


def anchors_of(inserts: list[int]) -> list[int]:
    """Old-numbering position of the chapter just before each insertion.

    ``inserts`` are positions in the *new* numbering; the i-th of them sits
    behind ``p - i`` old chapters, which is the last chapter that does not move
    across it.
    """
    return sorted(pos - i for i, pos in enumerate(sorted(set(inserts)), 1))


def new_number(ch: int, anchors: list[int]) -> int:
    """Where old chapter ``ch`` sits once the chapters at ``anchors`` are added."""
    return ch + sum(1 for a in anchors if a < ch)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--book", required=True)
    ap.add_argument("--root", default="cache/tts")
    ap.add_argument("--insert", type=int, action="append", required=True, dest="inserts")
    ap.add_argument("--voice", default=None, help="default: every voice of that book")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    cache = TTSChapterCache(args.root)
    anchors = anchors_of(args.inserts)
    print(f"insert positions {sorted(set(args.inserts))} -> old anchors {anchors}")
    moved = skipped = 0
    try:
        with cache._lock:  # noqa: SLF001 - one writer, tools/ owns the store
            cache._ensure_ready_locked()  # noqa: SLF001
            db = cache._db
            sql = "SELECT id, voice, ch, audio FROM chapter WHERE book = ? AND ver = ?"
            params = [args.book, _CACHE_VER]
            if args.voice:
                sql += " AND voice = ?"
                params.append(args.voice)
            rows = db.execute(sql + " ORDER BY ch DESC", params).fetchall()
            for _id, voice, ch, audio in rows:
                ch = int(ch)
                target = new_number(ch, anchors)
                if target == ch:
                    skipped += 1
                    continue
                audio = (audio or "").replace("\\", os.sep)
                old = os.path.join(cache.root, audio)
                new_rel = os.path.relpath(cache._base(voice, args.book, target),  # noqa: SLF001
                                          cache.root)
                new = os.path.join(cache.root, new_rel)
                print(f"  {voice} {ch} -> {target}  {new_rel}")
                if args.dry_run:
                    moved += 1
                    continue
                os.makedirs(os.path.dirname(new), exist_ok=True)
                for ext in (".mp3", ".json"):
                    if os.path.exists(old + ext):
                        if os.path.exists(new + ext):
                            raise SystemExit(f"refusing to overwrite {new + ext}")
                        shutil.move(old + ext, new + ext)
                db.execute(
                    "UPDATE chapter SET ch = ?, audio = ? WHERE id = ?",
                    (target, new_rel, _id),
                )
                moved += 1
            if not args.dry_run:
                db.commit()
    finally:
        cache.close()
    print(f"{'would move' if args.dry_run else 'moved'} {moved} bundles, "
          f"{skipped} left alone")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
