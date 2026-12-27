# -*- coding: utf-8 -*-
"""Apply official Zongheng titles to a crawled mirror book.

Mirrors often rename chapters (especially the spicy ones) while keeping the
same chapter order.  Zongheng's public chapter-list API provides the canonical
titles, word counts, and chapter IDs.  This script:

1. downloads/flattens the official TOC (or reads a saved JSON),
2. replaces the first line of every ``raw/NNNN.txt`` with the official title,
3. optionally replaces selected chapters with text from ixdzs8 (useful when a
   mirror is missing the real final chapter),
4. updates ``chapters.json`` and ``parts/NNNN.json`` so ``--rebuild-only``
   reproduces the same result, then rebuilds the raw EPUB.

Usage:
  python tools/mirrors/apply_official_meta.py --bid 1327709 \
      --workdir data/1327709 \
      --replace 524=https://ixdzs8.com/read/552252/p523.html

  # metadata only, no chapter replacement
  python tools/mirrors/apply_official_meta.py --bid 1327709 --workdir data/1327709
"""

import argparse
import json
import os
import re
import shutil
import sys
import urllib.parse

import requests
from bs4 import BeautifulSoup

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from crawler.rawfile import safe_filename, write_chapter, write_json  # noqa: E402
from crawler.titles import chapter_number  # noqa: E402
from crawler.to_epub import build_epub  # noqa: E402
from crawl_mianhuatang import clean_lines, split_lines  # noqa: E402

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/155.0.0.0 Safari/537.36"
)
ZONGHENG_API = "https://bookapi.zongheng.com/api/chapter/getChapterList"
IXDZS_CHALLENGE = "正在验证浏览器"


def log(*args):
    print(*args, flush=True)


def fetch_official_toc(book_id):
    r = requests.post(
        ZONGHENG_API,
        data={"bookId": str(book_id)},
        headers={
            "User-Agent": UA,
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": "https://www.zongheng.com",
            "Referer": f"https://www.zongheng.com/detail/{book_id}?tabsName=catalogue",
        },
        timeout=30,
    )
    r.raise_for_status()
    data = r.json()
    if data.get("code") != 0:
        raise RuntimeError(f"Zongheng API error: {data.get('message')}")
    return data


def flatten_official(data):
    chapters = []
    for volume in data["result"]["chapterList"]:
        chapters.extend(volume["chapterViewList"])
    return chapters


def ixdzs_get(session, url):
    r = session.get(url, timeout=30)
    if IXDZS_CHALLENGE in r.text:
        m = re.search(r'let\s+token\s*=\s*"([^"]+)"', r.text)
        if not m:
            raise RuntimeError(f"ixdzs challenge without token: {url}")
        r = session.get(url + "?challenge=" + urllib.parse.quote(m.group(1)), timeout=30)
    if IXDZS_CHALLENGE in r.text:
        raise RuntimeError(f"ixdzs challenge not solved: {url}")
    r.raise_for_status()
    return r.text


def fetch_ixdzs_chapter(session, url, expected_title):
    html = ixdzs_get(session, url)
    soup = BeautifulSoup(html, "html.parser")
    article = soup.find("article")
    if not article:
        raise RuntimeError(f"ixdzs article not found: {url}")
    lines = split_lines(article.get_text("\n"))
    if not lines:
        raise RuntimeError(f"ixdzs empty article: {url}")

    # Drop the page's own title/header if present.
    while lines and re.match(r"^第\d+章", lines[0]):
        lines.pop(0)
    lines = clean_lines(lines)
    if not lines:
        raise RuntimeError(f"ixdzs no body after cleaning: {url}")
    return expected_title, lines


def check_inputs(workdir, mirror, official, force=False):
    """Stop before the first write when the titles cannot be applied by position."""
    if len(mirror) != len(official):
        raise SystemExit(f"chapter count mismatch: mirror={len(mirror)} official={len(official)}")
    if [int(c["ordernum"]) for c in mirror] != list(range(1, len(mirror) + 1)):
        raise SystemExit("chapters.json is not numbered 1..N, titles cannot go by position")
    missing = [i for i in range(1, len(official) + 1)
               if not os.path.exists(os.path.join(workdir, "raw", f"{i:04d}.txt"))]
    if missing:
        raise SystemExit(f"missing raw chapters: {missing[:10]} ({len(missing)} in all)")
    numbers = [(chapter_number(a.get("title", "")), chapter_number(b["chapterName"].strip()))
               for a, b in zip(mirror, official)]
    off = [i for i, (a, b) in enumerate(numbers, 1) if None not in (a, b) and a != b]
    # Mirrors rename chapters, so titles may differ; shifted numbers may not.
    if len(off) > len(official) * 0.05 and not force:
        raise SystemExit(f"{len(off)} chapters carry another number than the official one "
                         f"(first: {off[0]}); --force applies the titles anyway")


def read_raw(path):
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    if not lines:
        return "", []
    return lines[0].strip(), [ln.strip() for ln in lines[1:] if ln.strip()]


def build_book(workdir, title, author, official):
    chapters = []
    for i, item in enumerate(official, 1):
        path = os.path.join(workdir, "raw", f"{i:04d}.txt")
        if not os.path.exists(path):
            raise RuntimeError(f"missing raw chapter: {path}")
        _, paragraphs = read_raw(path)
        chapters.append({"title": item["chapterName"].strip(), "paragraphs": paragraphs})
    out = os.path.join(workdir, f"{safe_filename(title)}.epub")
    build_epub(title, author, chapters, out)
    return out, len(chapters)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--bid", default="1327709")
    ap.add_argument("--workdir", default=None)
    ap.add_argument("--toc-json", default=None, help="saved official TOC JSON")
    ap.add_argument("--save-toc", action="store_true", help="save fetched TOC into workdir")
    ap.add_argument(
        "--replace",
        action="append",
        default=[],
        metavar="N=URL",
        help="replace raw chapter N with text from an ixdzs8 chapter URL (repeatable)",
    )
    ap.add_argument("--force", action="store_true",
                    help="apply titles even when chapter numbers disagree")
    ap.add_argument("--no-epub", action="store_true")
    args = ap.parse_args()

    workdir = args.workdir or os.path.join(ROOT, "data", str(args.bid))
    meta_path = os.path.join(workdir, "chapters.json")
    with open(meta_path, encoding="utf-8") as f:
        meta = json.load(f)
    book_title = meta["title"]
    author = meta.get("author", "")

    if args.toc_json:
        with open(args.toc_json, encoding="utf-8") as f:
            toc_data = json.load(f)
    else:
        log(f"Fetching official TOC for book {args.bid} ...")
        toc_data = fetch_official_toc(args.bid)
    official = flatten_official(toc_data)
    if args.save_toc:
        save_path = os.path.join(workdir, "official_toc.json")
        write_json(save_path, toc_data)
        log(f"Saved official TOC: {save_path}")

    mirror = meta.get("chapters", [])
    check_inputs(workdir, mirror, official, args.force)

    replacements = {}
    replacement_urls = {}
    session = requests.Session()
    session.headers.update({"User-Agent": UA})
    for spec in args.replace:
        if "=" not in spec:
            raise SystemExit(f"bad --replace value: {spec}")
        num_s, url = spec.split("=", 1)
        n = int(num_s)
        if not 1 <= n <= len(official):
            raise SystemExit(f"--replace {n}: the book has {len(official)} chapters")
        title = official[n - 1]["chapterName"].strip()
        log(f"Fetching replacement for chapter {n}: {url}")
        replacements[n] = fetch_ixdzs_chapter(session, url, title)
        replacement_urls[n] = url
        log(f"  {title}: {len(replacements[n][1])} paragraphs")

    changed_titles = []
    for i, item in enumerate(official, 1):
        official_title = item["chapterName"].strip()
        path = os.path.join(workdir, "raw", f"{i:04d}.txt")
        old_title, _ = read_raw(path)
        if official_title != old_title:
            changed_titles.append((i, old_title, official_title))

        if i in replacements:
            _, paragraphs = replacements[i]
            write_chapter(path, official_title, paragraphs)
        elif official_title != old_title:
            _, paragraphs = read_raw(path)
            write_chapter(path, official_title, paragraphs)

    # Keep the crawl cache reproducible: --rebuild-only reads titles and page
    # text from parts/NNNN.json, so it must see the official title and any
    # replacement chapter too.
    parts_dir = os.path.join(workdir, "parts")
    decoded_path = os.path.join(workdir, "decoded.json")
    decoded = {}
    if os.path.exists(decoded_path):
        with open(decoded_path, encoding="utf-8") as f:
            decoded = json.load(f)
    decoded_changed = False
    for i, item in enumerate(official, 1):
        official_title = item["chapterName"].strip()
        part_path = os.path.join(parts_dir, f"{i:04d}.json")
        if not os.path.exists(part_path):
            continue
        with open(part_path, encoding="utf-8") as f:
            part = json.load(f)
        part["title"] = official_title
        if i in replacements:
            _, paragraphs = replacements[i]
            part["pages"] = [
                {
                    "url": replacement_urls[i],
                    "title": official_title,
                    "partial": "\n".join(paragraphs),
                    "c": "",
                    "page": 1,
                    "total": 1,
                    "source": "ixdzs8",
                }
            ]
            part.pop("partial", None)
            part.pop("c", None)
            for key in list(decoded):
                if key == str(i) or key.startswith(f"{i}_"):
                    decoded.pop(key, None)
                    decoded_changed = True
        write_json(part_path, part)
    if decoded_changed:
        write_json(decoded_path, decoded)

    for i, item in enumerate(official, 1):
        mirror[i - 1]["title"] = item["chapterName"].strip()
    write_json(meta_path, meta)

    log(f"Official chapters: {len(official)} | titles changed: {len(changed_titles)}")
    for row in changed_titles[:30]:
        log(f"  {row[0]}: {row[1]} -> {row[2]}")
    if len(changed_titles) > 30:
        log(f"  ... {len(changed_titles) - 30} more")

    if args.no_epub:
        return
    epub_backup = os.path.join(workdir, f"{safe_filename(book_title)}.epub.bak-official-meta")
    epub_path = os.path.join(workdir, f"{safe_filename(book_title)}.epub")
    if os.path.exists(epub_path) and not os.path.exists(epub_backup):
        shutil.copy2(epub_path, epub_backup)  # the old book stays if the build fails
        log(f"Backup EPUB: {epub_backup}")
    out, count = build_book(workdir, book_title, author, official)
    log(f"EPUB: {out} ({count} chapters)")


if __name__ == "__main__":
    main()
