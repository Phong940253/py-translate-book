# -*- coding: utf-8 -*-
"""Detect raw chapters with a glued-in duplicate paragraph and re-crawl them.

Symptom: one paragraph is the chapter text (or a screen of it) collapsed into
a single line *and* the same text also appears split into real paragraphs —
see tools/fix_dup_blob.py for the cause (an unterminated ``<p>`` on the mirror
page makes html.parser nest the body inside it).

Rather than patch such a file by guessing, this re-downloads the chapter from
the URL recorded in chapters.json, which is authoritative once the parser is
fixed (crawler/xszj.py ``_own_text``).

Usage:
    python tools/refetch_chapters.py --workdir data/383110 --detect
    python tools/refetch_chapters.py --workdir data/383110 --detect --apply
    python tools/refetch_chapters.py --workdir data/383110 --orders 244,262 --apply

Affected files are backed up to ``<workdir>/raw.bak-refetch-<stamp>/`` before
being deleted, and progress.json is updated as each chapter is re-crawled
successfully; failures leave the old file untouched.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import shutil
import sys
import time

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from crawler.crawl import SOURCES, _norm, strip_leading_blob  # noqa: E402
from crawler.rawfile import write_chapter, write_json  # noqa: E402
from crawler.titles import clean_chapter_title  # noqa: E402

IDEO = "\u3000"


def find_glued(body):
    """Return ``(i, j)`` where paragraph i swallows paragraph j, else None."""
    n = len(body)
    for i in range(n):
        head = body[i]
        if len(head) < 150:
            continue
        for j in range(n):
            if i == j:
                continue
            cand = body[j]
            if 15 <= len(cand) < len(head) and cand in head:
                return i, j
    return None


def read_raw(path):
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    return lines[0], [ln.strip().lstrip(IDEO) for ln in lines[1:] if ln.strip()]


def scan(rawdir):
    """Return {order: (i, j)} for every raw file with a glued paragraph."""
    bad = {}
    for fn in sorted(os.listdir(rawdir)):
        if not fn.endswith(".txt"):
            continue
        try:
            order = int(fn[:-4])
        except ValueError:
            continue
        _title, body = read_raw(os.path.join(rawdir, fn))
        hit = find_glued(body)
        if hit:
            bad[order] = hit
    return bad


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--source", default="xszj", choices=sorted(SOURCES))
    ap.add_argument("--orders", default=None, help="comma-separated, skips detection")
    ap.add_argument("--detect", action="store_true", help="scan raw/ for glued paragraphs")
    ap.add_argument("--apply", action="store_true", help="re-crawl (default: report only)")
    ap.add_argument("--delay", type=float, default=0.5)
    args = ap.parse_args()

    workdir = os.path.abspath(args.workdir)
    rawdir = os.path.join(workdir, "raw")
    if not os.path.isdir(rawdir):
        raise SystemExit(f"no raw/ in {args.workdir}")

    meta = json.load(open(os.path.join(workdir, "chapters.json"), encoding="utf-8"))
    by_order = {int(c["ordernum"]): c for c in meta.get("chapters", [])}

    if args.orders:
        orders = [int(x) for x in args.orders.split(",") if x.strip()]
    else:
        hits = scan(rawdir)
        print(f"glued-dup chapters: {len(hits)}")
        for order, (i, j) in sorted(hits.items()):
            _title, body = read_raw(os.path.join(rawdir, f"{order:04d}.txt"))
            print(f"  ch{order:04d}: para#{i} ({len(body[i])} chars) contains #{j}")
        orders = sorted(hits)

    if not orders:
        return 0
    missing = [o for o in orders if o not in by_order or not by_order[o].get("url")]
    for o in missing:
        print(f"  SKIP ch{o}: no url in chapters.json")
    orders = [o for o in orders if o not in missing and by_order[o].get("url")]
    if not orders:
        return 1
    if not args.apply:
        print(f"would re-crawl {len(orders)} chapter(s); re-run with --apply")
        return 0

    src = importlib.import_module(SOURCES[args.source]["module"])
    stamp = time.strftime("%Y%m%d-%H%M%S")
    bakdir = os.path.join(workdir, f"raw.bak-refetch-{stamp}")
    os.makedirs(bakdir, exist_ok=True)

    progress_path = os.path.join(workdir, "progress.json")
    done = set(json.load(open(progress_path, encoding="utf-8"))) if os.path.exists(
        progress_path
    ) else set()

    ok, failed = [], []
    session = src.new_session()
    try:
        for n, order in enumerate(orders, 1):
            fn = f"{order:04d}.txt"
            raw_path = os.path.join(rawdir, fn)
            url = by_order[order]["url"]
            try:
                page_title, paras = src.fetch_chapter(session, url)
                title = clean_chapter_title(
                    page_title, meta.get("title", ""), by_order[order]["title"]
                )
                while paras and _norm(paras[0]) == _norm(title):
                    paras = paras[1:]
                paras = strip_leading_blob(paras)
                hit = find_glued(paras)
                if hit:
                    raise RuntimeError(f"still glued at para #{hit[0]}/#{hit[1]}")
                if len(paras) < 3:
                    raise RuntimeError(f"only {len(paras)} paragraphs")
                # The old file stays until the new text is in hand: a missing
                # raw file moves every later chapter up one on the next rebuild.
                if os.path.exists(raw_path):
                    shutil.copy2(raw_path, os.path.join(bakdir, fn))
                write_chapter(raw_path, title, paras)
                done.add(str(order))
                ok.append(order)
                chars = sum(len(p) for p in paras)
                print(f"[{n}/{len(orders)}] ch{order:04d} ok {chars} chars | {title[:30]}")
            except Exception as e:  # noqa: BLE001 - report and continue
                failed.append((order, str(e)[:160]))
                print(f"[{n}/{len(orders)}] ch{order:04d} FAIL {e}")
            finally:
                write_json(progress_path, sorted(done, key=int))
            time.sleep(args.delay)
    finally:
        session.close()

    print(f"==== re-crawled ok={len(ok)} fail={len(failed)}")
    for order, err in failed:
        print(f"  FAIL ch{order}: {err}")
    if os.path.isdir(bakdir) and not os.listdir(bakdir):
        os.rmdir(bakdir)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
