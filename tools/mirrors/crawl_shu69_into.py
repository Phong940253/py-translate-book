# -*- coding: utf-8 -*-
"""Fill chapters of an already-crawled book from 69shuba (Cloudflare mirror).

Used when the original source went bad for part of the book (e.g. bid 133322
= 重生后才发现我有青梅: bqgaa serves real text for ch1-80 and porn-spam filler
for ch81+).  The 69shuba catalogue is mapped to the local chapters.json
**by position** - both list the same 555 chapters, but the tail ordernums
diverge (local 553/554/555 vs 69shuba 554/556/557) and 69shuba truncates
long titles, so keying on ordernum or full title is wrong.

Writes data/<bid>/raw/NNNN.txt in the exact crawler/crawl.py format:
  line 0 : local chapter title (from chapters.json)
  body   : one paragraph per line, prefixed with two ideographic spaces.

Usage:
  python tools/mirrors/crawl_shu69_into.py --bid 133322 --shu-bid 45673 --from 81
  python tools/mirrors/crawl_shu69_into.py --bid 133322 --shu-bid 45673 --from 81 --limit 3
  python tools/mirrors/crawl_shu69_into.py --bid 133322 --shu-bid 45673 --only-junk
  python tools/mirrors/crawl_shu69_into.py --bid 133322 --shu-bid 45673 --rebuild-only

Resume: files that already exist are skipped unless --force / --only-junk
matches them; --rebuild-only skips the network and just rebuilds the EPUB.

--match-by-number pairs chapters by their 第N章 number instead of by list
position, for catalogues where 69shuba carries entries that are not chapters at
all (announcements, 完本感言). With that flag, --from/--to are chapter numbers:

  python tools/mirrors/crawl_shu69_into.py --bid 511279 --shu-bid 49986 --match-by-number --from 363 --force
"""

import argparse
import json
import os
import re
import sys
import time
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from crawler import shu69  # noqa: E402
from crawler.rawfile import safe_filename, write_chapter, write_json  # noqa: E402
from crawler.to_epub import build_epub  # noqa: E402

# bqgaa's paid-chapter filler: a porn spam story with rotating domain
# watermarks (yqcg9○ cc, bqrr· cc, sniuk♀org, qg37♜cc, ...).
JUNK_RE = re.compile(
    r"阿拉伯语专业|女生[一-鿿]{0,4}○|srsp|yqcg|bqrr|sniuk|qg37|看更多\s*$"
)
# watermark / ad lines that mirrors inject into otherwise good chapters
AD_RE = re.compile(
    r"记住本站|天才一秒|请收藏|69shuba|本站最新域名|最新网址|一秒记住"
)


def _key(s):
    """Title key ignoring whitespace and punctuation (69shuba truncates)."""
    return re.sub(r"[^\w一-鿿]+", "", s)


def _chnum(s):
    m = re.search(r"第(\d+)章", s)
    return int(m.group(1)) if m else None


def load_toc(shu_bid, path, refresh=False):
    if refresh or not os.path.exists(path):
        print(f"Fetching TOC 69shuba bid={shu_bid} ...")
        session = shu69.new_session()
        try:
            title, author, chapters = shu69.fetch_toc(session, shu_bid)
        finally:
            session.close()
        write_json(path, {"title": title, "author": author, "chapters": chapters})
        print(f"  {title} | {author} | {len(chapters)} chapters")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _titles_agree(a, b):
    """Same title, allowing for 69shuba cutting long ones short."""
    ka, kb = _key(a), _key(b)
    return ka == kb or bool(kb and (ka.startswith(kb) or kb.startswith(ka)))


def map_positionally(local, remote):
    """Pair local[i] with remote[i]; abort if the catalogues disagree.

    A pair whose titles name different chapters comes back as ``None``: its
    text would otherwise be written under the wrong title.
    """
    if len(local) != len(remote):
        raise SystemExit(
            f"catalogue size mismatch: local {len(local)} vs 69shuba {len(remote)}"
        )
    bad = []
    for i, (a, b) in enumerate(zip(local, remote)):
        if _titles_agree(a["title"], b["title"]):
            continue
        if _chnum(a["title"]) == _chnum(b["title"]) and _chnum(a["title"]) is not None:
            continue  # same chapter, different decoration
        bad.append((i, a["title"], b["title"]))
    if bad:
        print(f"WARNING: {len(bad)} positional mismatches, these are skipped:")
        for i, a, b in bad[:10]:
            print(f"  idx {i}: local={a!r} shu69={b!r}")
        if len(bad) > len(local) * 0.05:
            raise SystemExit("too many mismatches, refusing to map by position")
    skip = {i for i, _a, _b in bad}
    return [None if i in skip else pair for i, pair in enumerate(zip(local, remote))]


def map_by_number(local, remote):
    """Pair each local chapter with the remote entry carrying the same 第N章.

    69shuba catalogues can hold entries that are not chapters ("填坑节外预告",
    "完本感言"), so the two lists stop lining up by position even though every
    numbered chapter exists on both sides. Keying on the number is the only
    mapping that survives that. Where a number occurs more than once (numbering
    restarted per volume) the title has to decide.
    """
    by_num = {}
    for entry in remote:
        number = _chnum(entry.get("title", ""))
        if number is not None:
            by_num.setdefault(number, []).append(entry)
    local_numbers = [_chnum(chapter["title"]) for chapter in local]
    used = Counter(local_numbers)
    pairs, missing = [], []
    for chapter, number in zip(local, local_numbers):
        options = by_num.get(number, []) if number is not None else []
        if len(options) > 1 or used[number] > 1:
            options = [o for o in options if _titles_agree(chapter["title"], o["title"])]
        partner = options[0] if len(options) == 1 else None
        if partner is None:
            missing.append(chapter["title"])
            continue
        pairs.append((chapter, partner))
    if missing:
        print(f"WARNING: {len(missing)} local chapters have no numbered match:")
        for title in missing[:5]:
            print(f"  {title!r}")
        if len(missing) > len(local) * 0.05:
            raise SystemExit("too many local chapters without a numbered match")
    return pairs


def is_junk(path):
    if not os.path.exists(path):
        return True
    with open(path, encoding="utf-8") as f:
        return bool(JUNK_RE.search(f.read()))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bid", required=True, help="local workdir id (data/<bid>)")
    ap.add_argument("--shu-bid", required=True, help="book id on 69shuba")
    ap.add_argument("--from", dest="from_ch", type=int, default=1, help="1-based start")
    ap.add_argument("--to", dest="to_ch", type=int, default=None, help="1-based end")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--delay", type=float, default=0.8)
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--force", action="store_true", help="recrawl even good files")
    ap.add_argument("--only-junk", action="store_true",
                    help="only touch files that are missing or contain spam")
    ap.add_argument("--refresh-toc", action="store_true")
    ap.add_argument("--match-by-number", action="store_true",
                    help="pair by 第N章 (--from/--to are chapter numbers)")
    ap.add_argument("--rebuild-only", action="store_true",
                    help="skip network; rebuild EPUB from raw/*.txt")
    ap.add_argument("-o", "--output", default=None, help="output epub path")
    ap.add_argument("--title", default=None, help="override book title")
    args = ap.parse_args()

    workdir = os.path.join(ROOT, "data", args.bid)
    rawdir = os.path.join(workdir, "raw")
    os.makedirs(rawdir, exist_ok=True)
    meta_path = os.path.join(workdir, "chapters.json")
    with open(meta_path, encoding="utf-8") as f:
        meta = json.load(f)
    local = meta["chapters"]
    book_title = args.title or meta.get("title", args.bid)
    author = meta.get("author", "")

    if not args.rebuild_only:
        toc_path = os.path.join(workdir, f"shu69_{args.shu_bid}_toc.json")
        remote = load_toc(args.shu_bid, toc_path, args.refresh_toc)["chapters"]
        if args.match_by_number:
            by_pos = map_by_number(local, remote)
            numbers = [_chnum(loc["title"]) for loc, _ in by_pos]
            selected = [
                pair for pair, number in zip(by_pos, numbers)
                if number is not None and number >= args.from_ch
                and (args.to_ch is None or number <= args.to_ch)
            ]
        else:
            by_pos = map_positionally(local, remote)
            selected = [p for p in by_pos[args.from_ch - 1: args.to_ch] if p]
        if args.limit:
            selected = selected[: args.limit]

        targets = []
        for pos, (loc, rem) in enumerate(selected, start=args.from_ch):
            path = os.path.join(rawdir, f"{int(loc['ordernum']):04d}.txt")
            if args.only_junk and not is_junk(path):
                continue
            if not args.force and not args.only_junk and not is_junk(path):
                continue  # existing good file, nothing to fix
            targets.append((pos, loc, rem, path))

        print(f"Selected {len(targets)} chapters to crawl (delay={args.delay}s)")
        session = shu69.new_session(headless=args.headless)
        done, failed = [], []
        try:
            for n, (pos, loc, rem, path) in enumerate(targets, 1):
                url = rem["url"]
                try:
                    page_title, paras = shu69.fetch_chapter(session, url)
                except Exception as e:  # noqa: BLE001 - report and continue
                    failed.append((loc["ordernum"], str(e)[:120]))
                    print(f"[{n}/{len(targets)}] ch{loc['ordernum']} FAIL {e}")
                    time.sleep(args.delay)
                    continue
                body = "\n".join(paras)
                if JUNK_RE.search(body):
                    failed.append((loc["ordernum"], "junk content from 69shuba"))
                    print(f"[{n}/{len(targets)}] ch{loc['ordernum']} SKIP junk")
                    time.sleep(args.delay)
                    continue
                if len(body) < 30:
                    # 请假/notice chapters run as short as ~25 chars on
                    # 69shuba, so only an empty body is suspicious here
                    failed.append((loc["ordernum"], f"too short ({len(body)})"))
                    print(f"[{n}/{len(targets)}] ch{loc['ordernum']} SKIP short")
                    time.sleep(args.delay)
                    continue
                clean = [p for p in paras if len(p) > 120 or not AD_RE.search(p)]
                dropped = len(paras) - len(clean)
                # keep the local title: it is the one chapters.json and the
                # existing raw files already use (69shuba may decorate it)
                write_chapter(path, loc["title"], clean)
                done.append(loc["ordernum"])
                note = f" (-{dropped} ad)" if dropped else ""
                print(f"[{n}/{len(targets)}] ch{loc['ordernum']} ok "
                      f"{len(body)} chars{note} | {loc['title'][:28]}")
                time.sleep(args.delay)
        finally:
            session.close()

        # record progress like crawler/crawl.py does
        progress_path = os.path.join(workdir, "progress.json")
        try:
            with open(progress_path, encoding="utf-8") as f:
                progress = json.load(f)
        except Exception:  # noqa: BLE001
            progress = []
        progress = sorted(set(progress) | set(done), key=int)
        write_json(progress_path, progress)

        # NOTE: chapters.json urls are deliberately left alone - the file now
        # mixes two mirrors and `crawler.crawl --source X` re-runs would break
        # on foreign urls.  Provenance lives in shu69_<shu-bid>_toc.json.
        print(f"==== done: ok={len(done)} fail={len(failed)}")
        for order, err in failed:
            print(f"  FAIL ch{order}: {err}")
        if failed:
            raise SystemExit(1)

    # ---- rebuild EPUB from raw/ (same logic as crawler/crawl.py) ----
    chapters = []
    for c in local:
        path = os.path.join(rawdir, f"{int(c['ordernum']):04d}.txt")
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
        chapters.append({
            "title": lines[0] if lines else c["title"],
            "paragraphs": [ln.strip() for ln in lines[1:] if ln.strip()],
        })
    out = args.output or os.path.join(workdir, f"{safe_filename(book_title)}.epub")
    build_epub(book_title, author, chapters, out)
    print(f"EPUB: {out} ({len(chapters)} chapters)")


if __name__ == "__main__":
    main()
