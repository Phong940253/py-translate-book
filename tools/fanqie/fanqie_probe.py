# -*- coding: utf-8 -*-
"""Search fanqienovel.com (Selenium) and enrich results with clean metadata.

The search XHR response text is PUA-obfuscated, but book ids are plain numbers.
Fetching https://fanqienovel.com/page/<bid> via requests yields clean metadata
(bookName, author, abstract, chapter titles), so this script joins the two.

Usage:
    python fanqie_probe.py "query" [query2 ...] [--out DIR] [--wait N] [--head]

Dumps per-query: <out>/<slug>.probe.json
Default out dir: temp/opencode/fq_search
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
import tempfile
import time
import urllib.parse

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fanqie_search as FS  # noqa: E402

DEFAULT_OUT = os.path.join(tempfile.gettempdir(), "opencode", "fq_search")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")


def fetch_page(sess: requests.Session, bid: str):
    """GET /page/{bid} -> clean metadata dict (None on failure)."""
    r = sess.get(f"https://fanqienovel.com/page/{bid}", timeout=25)
    m = re.search(r"window\.__INITIAL_STATE__\s*=\s*", r.text)
    if not m:
        return None
    try:
        state, _ = json.JSONDecoder().raw_decode(r.text[m.end():])
    except Exception:
        return None
    page = state.get("page") or {}
    if not page.get("bookName"):
        return None
    vols = page.get("chapterListWithVolume") or []
    total = sum(len(v) for v in vols)
    return {
        "book_id": str(bid),
        "book_name": page.get("bookName"),
        "author": page.get("author"),
        "abstract": page.get("abstract"),
        "word_number": page.get("wordNumber"),
        "creation_status": page.get("creationStatus"),  # 0=完结, 1=连载
        "last_chapter_title": page.get("lastChapterTitle"),
        "chapters": total,
    }


def search_ids(driver, query: str, wait: float):
    url = "https://fanqienovel.com/search/" + urllib.parse.quote(query)
    driver.get(url)
    time.sleep(wait)
    _, bodies = FS.net_and_bodies(driver, "search_book")
    ids = []
    for b in bodies:
        body = b.get("body") or ""
        if not body:
            continue
        try:
            j = json.loads(body)
        except Exception:
            continue
        data = j.get("data") or {}
        for r in (data.get("search_book_data_list") or []):
            bid = str(r.get("book_id") or "")
            if bid and bid not in ids:
                ids.append(bid)
    return ids


def main() -> int:
    if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument("queries", nargs="+")
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--wait", type=float, default=7.0)
    ap.add_argument("--sleep-page", type=float, default=0.6)
    ap.add_argument("--head", action="store_true")
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    sess = requests.Session()
    sess.headers.update({"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"})

    driver = FS.make_driver(headless=not args.head)
    try:
        for q in args.queries:
            ids = search_ids(driver, q, args.wait)
            print(f"\n===== QUERY: {q} -> {len(ids)} ids")
            rows = []
            for bid in ids:
                info = None
                for _ in range(2):
                    try:
                        info = fetch_page(sess, bid)
                        if info:
                            break
                    except Exception:
                        pass
                    time.sleep(1.0)
                if not info:
                    print(f"  {bid} | (page fetch failed)")
                    continue
                rows.append(info)
                ab = re.sub(r"\s+", " ", (info.get("abstract") or ""))
                print(f"  {bid} | {info['book_name']} | {info['author']} | "
                      f"{info['chapters']}ch | {info['word_number']}字 | "
                      f"status={info['creation_status']} | {info['last_chapter_title']}")
                print(f"      {ab[:180]}")
                time.sleep(args.sleep_page)
            with open(os.path.join(args.out, FS.slugify(q) + ".probe.json"),
                      "w", encoding="utf-8") as f:
                json.dump({"query": q, "books": rows}, f, ensure_ascii=False, indent=1)
    finally:
        driver.quit()
    print("\nprobe dumps saved to", args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
