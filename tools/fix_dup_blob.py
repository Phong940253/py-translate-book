# -*- coding: utf-8 -*-
"""Repair crawled raw chapters that duplicate the body as one glued paragraph.

Symptom (xszj, e.g. data/383110/raw/0263.txt): line 2 is the whole chapter
as a single paragraph, and lines 3..N repeat the same text properly split.

Cause: the mirror leaves the chapter's first ``<p>`` unterminated and
html.parser does not auto-close ``<p>``, so the parser's ``get_text()`` on
that wrapper returned the entire chapter as one blob.  The wrapper's own
text (the opening sentence, which no other paragraph carries) is kept.

Fixed in crawler/xszj.py + crawler/crawl.py; this script repairs workdirs
that were crawled before the fix — no network needed.

Usage:
    python tools/fix_dup_blob.py --workdir data/383110           # dry-run
    python tools/fix_dup_blob.py --workdir data/383110 --apply
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from crawler.crawl import split_leading_blob  # noqa: E402

IDEO = "\u3000"


def repair_file(path: str, apply: bool) -> int:
    """Return 1 if the file is (or was) duplicated, 0 otherwise."""
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    if len(lines) < 4:
        return 0
    title, body = lines[0], [ln.strip() for ln in lines[1:] if ln.strip()]
    body = [ln.lstrip(IDEO) for ln in body]
    fixed = split_leading_blob(body)
    if fixed is None:
        return 0
    gained = fixed[0] if len(fixed) and fixed[0] != body[1] else ""
    print(
        f"{os.path.basename(path)}: {len(body)} -> {len(fixed)} paras"
        f" | dropped {len(body[0])} chars | kept prefix {gained[:24]!r}"
    )
    if apply:
        tmp = path + ".part"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(title + "\n")
            for p in fixed:
                f.write(IDEO + IDEO + p + "\n")
        os.replace(tmp, path)
    return 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True, help="crawl workdir with raw/")
    ap.add_argument("--from", dest="from_ch", type=int, default=None)
    ap.add_argument("--to", dest="to_ch", type=int, default=None)
    ap.add_argument("--apply", action="store_true", help="write the fix (default: dry-run)")
    args = ap.parse_args()

    rawdir = os.path.join(os.path.abspath(args.workdir), "raw")
    if not os.path.isdir(rawdir):
        raise SystemExit(f"no raw/ in {args.workdir}")

    lo = args.from_ch or 1
    hi = args.to_ch or 10**9
    hits = 0
    for fn in sorted(os.listdir(rawdir)):
        if not fn.endswith(".txt"):
            continue
        try:
            order = int(fn[:-4])
        except ValueError:
            continue
        if not lo <= order <= hi:
            continue
        hits += repair_file(os.path.join(rawdir, fn), args.apply)

    verb = "repaired" if args.apply else "would repair"
    print(f"==== {verb} {hits} chapter(s)")
    if hits and not args.apply:
        print("re-run with --apply to write")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
