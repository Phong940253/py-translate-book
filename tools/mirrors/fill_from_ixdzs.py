# -*- coding: utf-8 -*-
"""Fill missing / truncated raw chapters from an ixdzs mirror.

This is useful when a Fanqie crawl gets most chapters from the Internet
Archive dump but the dump predates the final extras (or a chapter page only
returns a logged-out preview).  The existing ``data/<bid>/chapters.json`` is
the source of truth for chapter order and titles; the ixdzs mirror only
provides the body text.

Usage:
    python tools/mirrors/fill_from_ixdzs.py \
        --workdir data/7207072067127086118 --bid 544844 \
        --from 1396 --to 1441

    # also replace existing preview-sized raw files
    python tools/mirrors/fill_from_ixdzs.py \
        --workdir data/7207072067127086118 --bid 544844 \
        --replace-if-shorter-than 500

The script writes the same raw format as crawler.crawl (title on line 1,
paragraphs prefixed with two ideographic spaces), updates progress.json, and
never touches chapters outside the requested range.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from crawler import ixdzs  # noqa: E402
from crawler.titles import same_chapter  # noqa: E402


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s)


def _body_chars(path: str) -> int:
    if not os.path.exists(path):
        return -1
    with open(path, encoding="utf-8") as f:
        lines = [ln.strip() for ln in f.read().splitlines() if ln.strip()]
    return sum(len(ln) for ln in lines[1:])


def _clean_paras(paras: list[str]) -> list[str]:
    junk_markers = (
        "app2;",
        "chaptererror;",
        "请记住本站",
        "记住本站",
        "最新网址",
        "手机版阅读网址",
        "加入书签",
        "章节错误",
        "更新最快",
        "www.ixdzs",
        "ixdzs8",
    )
    out = []
    for p in paras:
        text = p.replace("\u3000", " ").strip()
        if not text:
            continue
        if len(text) <= 120 and any(m.lower() in text.lower() for m in junk_markers):
            continue
        out.append(text)
    return out


def _load_json(path: str, default):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _save_json(path: str, obj) -> None:
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True, help="crawl workdir with chapters.json + raw/")
    ap.add_argument("--bid", required=True, help="ixdzs book id, e.g. 544844")
    ap.add_argument("--from", dest="from_ch", type=int, default=None, help="first order number (inclusive)")
    ap.add_argument("--to", dest="to_ch", type=int, default=None, help="last order number (inclusive)")
    ap.add_argument(
        "--replace-if-shorter-than",
        type=int,
        default=0,
        help="also refetch existing files with fewer body chars than N (0 = only missing)",
    )
    ap.add_argument("--overwrite", action="store_true", help="refetch every chapter in range")
    ap.add_argument("--delay", type=float, default=0.5, help="seconds between chapter requests")
    ap.add_argument("--force-titles", action="store_true",
                    help="write a chapter even when the mirror's title is a different one")
    args = ap.parse_args()

    workdir = os.path.abspath(args.workdir)
    chapters_path = os.path.join(workdir, "chapters.json")
    rawdir = os.path.join(workdir, "raw")
    progress_path = os.path.join(workdir, "progress.json")
    os.makedirs(rawdir, exist_ok=True)

    meta = _load_json(chapters_path, None)
    if not meta or not meta.get("chapters"):
        raise SystemExit(f"missing chapters.json: {chapters_path}")
    chapters = meta["chapters"]
    by_order = {int(c["ordernum"]): c for c in chapters}

    session = ixdzs.new_session()
    try:
        mirror_title, mirror_author, mirror_chapters = ixdzs.fetch_toc(session, str(args.bid))
        print(f"mirror: {mirror_title} | {mirror_author} | {len(mirror_chapters)} chapters")
        mirror_by_order = {int(c["ordernum"]): c for c in mirror_chapters}

        lo = args.from_ch if args.from_ch is not None else 1
        hi = args.to_ch if args.to_ch is not None else max(by_order)
        targets = []
        for order in sorted(by_order):
            if order < lo or order > hi:
                continue
            raw_path = os.path.join(rawdir, f"{order:04d}.txt")
            existing = _body_chars(raw_path)
            if args.overwrite or existing < 0 or (args.replace_if_shorter_than and existing < args.replace_if_shorter_than):
                targets.append((order, raw_path, existing))
        print(f"targets: {len(targets)} chapters in range {lo}..{hi}")

        done = set(_load_json(progress_path, []))
        ok = 0
        failed = []
        for idx, (order, raw_path, existing) in enumerate(targets, 1):
            ch = by_order[order]
            mch = mirror_by_order.get(order)
            if not mch:
                failed.append((order, "not present in mirror TOC"))
                print(f"[{idx}/{len(targets)}] ch{order:04d} FAIL not in mirror TOC")
                continue
            try:
                page_title, paras = ixdzs.fetch_chapter(session, mch["url"])
                page_title = page_title or mch.get("title", "")
                paras = _clean_paras(paras)
                if len(paras) < 3:
                    raise RuntimeError(f"only {len(paras)} paragraphs")
                chars = sum(len(p) for p in paras)
                if chars < 400:
                    raise RuntimeError(f"too short: {chars} chars")
                if page_title and _norm(page_title) != _norm(ch["title"]):
                    # The mirror skips chapters, so the same position can be
                    # another chapter; its text must not go under this title.
                    if not args.force_titles and not same_chapter(ch["title"], page_title):
                        raise RuntimeError(
                            f"mirror has another chapter here: {page_title!r}, "
                            f"wanted {ch['title']!r} (--force-titles to write it anyway)"
                        )
                    print(f"  note: title differs: local={ch['title']!r} mirror={page_title!r}")
                tmp = raw_path + ".part"
                with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                    f.write(ch["title"] + "\n")
                    for p in paras:
                        f.write("\u3000\u3000" + p + "\n")
                os.replace(tmp, raw_path)
                done.add(str(order))
                ok += 1
                before = "missing" if existing < 0 else f"{existing} chars"
                print(f"[{idx}/{len(targets)}] ch{order:04d} ok {chars} chars (was {before})")
            except Exception as e:  # noqa: BLE001 - continue and report all failures
                failed.append((order, str(e)[:160]))
                print(f"[{idx}/{len(targets)}] ch{order:04d} FAIL {e}")
            time.sleep(args.delay)

        _save_json(progress_path, sorted(done, key=int))
        print(f"==== done: ok={ok} fail={len(failed)}")
        for order, err in failed:
            print(f"  FAIL ch{order}: {err}")
        return 1 if failed else 0
    finally:
        session.close()


if __name__ == "__main__":
    raise SystemExit(main())
