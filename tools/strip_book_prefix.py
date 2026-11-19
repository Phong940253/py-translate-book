# -*- coding: utf-8 -*-
"""Remove the book name that a mirror put in front of every chapter title.

Symptom (workdir ``data/511279``, 756/756 chapters; also ``data/378110``,
669/669): line 1 of ``raw/NNNN.txt`` reads

    都重生了谁谈恋爱啊 第1章 钱呢？我的钱呢？

because the chapter page's own ``<h1>`` carries the book name. That line is the
chapter title in the rebuilt EPUB, so the reader shows the book name above every
chapter and translation pays for it again. The TOC in ``chapters.json`` has the
clean form (``第1章 钱呢？我的钱呢？``), and after removing the prefix the two
agree — checked on 400 chapters of the affected book.

The crawler no longer writes such titles (``crawler.titles``), but the raw files
of an existing book still carry them; this rewrites them in place. Rebuild the
EPUB afterwards with ``python -m crawler.crawl --workdir <dir> --rebuild-only``.

Usage:
    python tools/strip_book_prefix.py --workdir data/511279            # dry-run
    python tools/strip_book_prefix.py --workdir data/511279 --apply
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from crawler.titles import clean_chapter_title  # noqa: E402


def plan(workdir: str) -> list[tuple[str, str, str]]:
    """``(path, old title, new title)`` for every raw file that needs a rewrite."""
    meta_path = os.path.join(workdir, "chapters.json")
    with open(meta_path, encoding="utf-8") as handle:
        meta = json.load(handle)
    book = meta.get("title") or ""
    toc = {str(chapter["ordernum"]): chapter.get("title") or "" for chapter in meta.get("chapters") or []}
    rawdir = os.path.join(workdir, "raw")
    changes = []
    for name in sorted(os.listdir(rawdir)):
        if not name.endswith(".txt"):
            continue
        path = os.path.join(rawdir, name)
        with open(path, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
        old = (lines[0] if lines else "").strip()
        seen = toc.get(str(int(name[:-4])), "")
        new = clean_chapter_title(old, book, seen)
        if lines and new and new != old:
            changes.append((path, old, new))
    return changes


def apply_changes(changes: list[tuple[str, str, str]]) -> int:
    """Rewrite line 1 of each file; the body is never touched."""
    for path, old, new in changes:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        lines = text.splitlines()
        if not lines:
            continue
        lines[0] = new
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    return len(changes)


def main() -> int:
    ap = argparse.ArgumentParser(description="Strip the book name from raw chapter titles")
    ap.add_argument("--workdir", required=True, help="crawl workdir with chapters.json + raw/")
    ap.add_argument("--apply", action="store_true", help="write the changes (default: dry-run)")
    ap.add_argument("--examples", type=int, default=5, help="how many examples to print")
    args = ap.parse_args()

    if not os.path.isdir(os.path.join(args.workdir, "raw")):
        print(f"no raw/ in {args.workdir}")
        return 2
    changes = plan(args.workdir)
    for path, old, new in changes[: args.examples]:
        print(f"{os.path.basename(path)}: {old!r} -> {new!r}")
    if len(changes) > args.examples:
        print(f"... {len(changes) - args.examples} more")
    if not changes:
        print("nothing to do: every title already matches the table of contents")
        return 0
    if not args.apply:
        print(f"dry-run: {len(changes)} file(s) would change (use --apply)")
        return 0
    print(f"rewrote {apply_changes(changes)} title line(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
