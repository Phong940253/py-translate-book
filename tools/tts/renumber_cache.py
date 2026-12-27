"""Shift the TTS cache of a book after chapters were inserted into its source.

Bundles are keyed by chapter *number* (``<TTS cache>/<xx>/<sha1>.mp3`` where the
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

Each bundle's JSON index names its chapter as well, and a manifest rebuild reads
that, so it is rewritten with the move. Stores renumbered before this was done
can be repaired without moving anything: ``--book NAME --fix-index``.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))

from pytb.paths import TTS_CACHE_DIR  # noqa: E402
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


def _set_index_chapter(path: str, ch: int) -> int | None:
    """Store ``ch`` in one bundle's JSON index; the number it held, if changed."""
    try:
        with open(path, encoding="utf-8") as handle:
            doc = json.load(handle)
    except (OSError, ValueError):
        return None  # no readable index: a manifest rebuild skips it too
    old = doc.get("ch")
    if old == ch:
        return None
    doc["ch"] = ch
    with open(path + ".part", "w", encoding="utf-8") as handle:
        json.dump(doc, handle, ensure_ascii=False)
    os.replace(path + ".part", path)
    return old


def _plan_moves(cache, rows, book: str, anchors: list[int]) -> list[tuple]:
    """``(id, voice, ch, target, old base, new rel)`` for every bundle that moves."""
    moves = []
    for row_id, voice, ch, audio in rows:
        target = new_number(int(ch), anchors)
        if target == int(ch):
            continue
        old = os.path.join(cache.root, (audio or "").replace("\\", os.sep))
        new_rel = os.path.relpath(cache._base(voice, book, target), cache.root)  # noqa: SLF001
        moves.append((row_id, voice, int(ch), target, old, new_rel))
    # Checked before the first move: a target that is itself about to move is
    # free by then, anything else would be overwritten.
    leaving = {os.path.normcase(os.path.abspath(m[4])) for m in moves}
    for *_rest, new_rel in moves:
        new = os.path.join(cache.root, new_rel)
        if os.path.normcase(os.path.abspath(new)) in leaving:
            continue
        for ext in (".mp3", ".json"):
            if os.path.exists(new + ext):
                raise SystemExit(f"refusing to overwrite {new + ext} (nothing was moved)")
    return moves


def _apply_moves(cache, moves: list[tuple]) -> None:
    """Move files and rows together; undo every file when any step fails."""
    db = cache._db  # noqa: SLF001
    undo = []
    try:
        for row_id, _voice, ch, target, old, new_rel in moves:
            new = os.path.join(cache.root, new_rel)
            os.makedirs(os.path.dirname(new), exist_ok=True)
            for ext in (".mp3", ".json"):
                if os.path.exists(old + ext):
                    os.replace(old + ext, new + ext)
                    undo.append((old + ext, new + ext, ch))
            _set_index_chapter(new + ".json", target)
            db.execute("UPDATE chapter SET ch = ?, audio = ? WHERE id = ?",
                       (target, new_rel, row_id))
        db.commit()
    except BaseException:
        db.rollback()
        for old, new, ch in reversed(undo):
            if new.endswith(".json"):
                _set_index_chapter(new, ch)
            os.replace(new, old)
        raise


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--book", required=True)
    ap.add_argument("--root", default=str(TTS_CACHE_DIR), help="default: the app's own store")
    ap.add_argument("--insert", type=int, action="append", default=[], dest="inserts")
    ap.add_argument("--fix-index", action="store_true",
                    help="only write the manifest's chapter numbers into the JSON indexes")
    ap.add_argument("--voice", default=None, help="default: every voice of that book")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    if bool(args.inserts) == args.fix_index:
        ap.error("give --insert (repeatable) or --fix-index")
    if not os.path.isdir(args.root):
        raise SystemExit(f"no TTS cache at {args.root}")

    cache = TTSChapterCache(args.root)
    try:
        with cache._lock:  # noqa: SLF001 - one writer, tools/ owns the store
            cache._ensure_ready_locked()  # noqa: SLF001
            sql = "SELECT id, voice, ch, audio FROM chapter WHERE book = ? AND ver = ?"
            params = [args.book, _CACHE_VER]
            if args.voice:
                sql += " AND voice = ?"
                params.append(args.voice)
            rows = cache._db.execute(sql + " ORDER BY ch DESC", params).fetchall()  # noqa: SLF001
            if not rows:
                print(f"no cached chapters for book {args.book!r} in {args.root}")
                return 1
            if args.fix_index:
                fixed = 0
                for _id, _voice, ch, audio in rows:
                    path = os.path.join(cache.root, (audio or "").replace("\\", os.sep) + ".json")
                    if not args.dry_run and _set_index_chapter(path, int(ch)) is not None:
                        fixed += 1
                print(f"checked {len(rows)} indexes, rewrote {fixed}")
                return 0
            anchors = anchors_of(args.inserts)
            print(f"insert positions {sorted(set(args.inserts))} -> old anchors {anchors}")
            moves = _plan_moves(cache, rows, args.book, anchors)
            for _id, voice, ch, target, _old, new_rel in moves:
                print(f"  {voice} {ch} -> {target}  {new_rel}")
            if not args.dry_run:
                _apply_moves(cache, moves)
    finally:
        cache.close()
    print(f"{'would move' if args.dry_run else 'moved'} {len(moves)} bundles, "
          f"{len(rows) - len(moves)} left alone")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
