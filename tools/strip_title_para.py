# -*- coding: utf-8 -*-
"""Drop a first body paragraph that merely repeats the chapter title.

Symptom (ixdzs, e.g. data/511279: 743 of 756 chapters): raw/NNNN.txt line 2 is
the chapter heading again — "第2章重生的使命是搞钱" — while line 1 already
carries "<book title> <chapter title>" and the EPUB renders the heading as an
``<h2>``.  The reader shows the title three times and every translation job pays
for one more segment per chapter.

Usage:
    python tools/strip_title_para.py --workdir data/511279           # dry-run
    python tools/strip_title_para.py --workdir data/511279 --apply
"""

from __future__ import annotations

import argparse
import os
import re
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from crawler.rawfile import write_text  # noqa: E402

_QUOTES = "“”\"「」『』"
IDEO = "\u3000"


def _norm(text: str) -> str:
    return re.sub(r"[\s\u3000“”\"'‘’]+", "", text)


def repeats_title(title_line: str, first_para: str) -> bool:
    """True when ``first_para`` is the heading, not story text."""
    if first_para[:1] in tuple(_QUOTES) and not any(q in title_line for q in _QUOTES):
        return False  # dialogue that happens to say the title
    body = _norm(first_para)
    if not body or len(body) > 60:
        return False
    full = _norm(title_line)
    if not full.endswith(body) or len(body) < 4:
        return False
    # The leftover prefix is the book title; a real paragraph would not sit that
    # close to a heading. "都重生了谁谈恋爱啊 第2章 重生的使命是搞钱" ends with
    # "第2章重生的使命是搞钱" and leaves 10 characters in front of it.
    return len(full) - len(body) <= 25


def repair(path: str, apply: bool) -> bool:
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    body = [ln for ln in lines[1:] if ln.strip()]
    if len(lines) < 3 or len(body) < 2:
        return False
    first = body[0].strip().lstrip(IDEO)
    if not repeats_title(lines[0], first):
        return False
    if apply:
        # Only the first body paragraph goes: the same words later in the
        # chapter are story text.
        drop = next(i for i, ln in enumerate(lines) if i and ln.strip())
        write_text(path, "\n".join(lines[:drop] + lines[drop + 1:]) + "\n")
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True, help="crawl workdir with raw/")
    ap.add_argument("--apply", action="store_true", help="write the fix (default: dry-run)")
    args = ap.parse_args()

    rawdir = os.path.join(args.workdir, "raw")
    hits = []
    for name in sorted(os.listdir(rawdir)):
        if not re.fullmatch(r"\d{4}\.txt", name):
            continue
        if repair(os.path.join(rawdir, name), args.apply):
            hits.append(name)
    verb = "stripped" if args.apply else "would strip"
    print(f"{verb} {len(hits)} file(s)")
    for name in hits[:5]:
        print("  ", name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
