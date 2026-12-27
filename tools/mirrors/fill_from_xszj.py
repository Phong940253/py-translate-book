"""Fill chapters a workdir never received from the xszj mirror (小说之家).

A mirror sometimes serves the *previous* chapter's body under the next
chapter's title, so the chapter itself is never fetched and the local copy has
a hole at that number. xszj carries the real text, one screen per page, with
paragraphs in ``div#booktxt``; its own catalogue is in scrambled order, so the
fill is driven by a plan of titles and anchors, never by xszj's numbers:

    [{"after": 166, "title": "第165章 李珞，你欺负我"}]

``after`` is the ordernum in the local chapters.json that the new chapter
follows, and ``title`` is the chapter title as xszj's catalogue spells it —
matched exactly after whitespace/entity normalisation.

    python tools/mirrors/fill_from_xszj.py --workdir data/47 --xszj-bid 385726 \
        --plan .tmp/fill_47.json [--dry-run] [--delay 2.5]

Every chapter from the first insertion point on is renumbered (+1 per inserted
chapter), so ``raw/NNNN.txt``, chapters.json and progress.json stay consistent.
The EPUB is rebuilt by ``crawler.crawl --rebuild-only`` afterwards; a translated
EPUB and the TTS cache need the same shift — see ``docs/crawl-source-repair.md``.
"""

from __future__ import annotations

import argparse
import html as html_mod
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from crawler import xszj  # noqa: E402 - repo root is on sys.path above
from crawler.rawfile import chapter_text, rebuild_rawdir  # noqa: E402
from crawler.deqixss import normalize_text  # noqa: E402 - same substitution table

TOC_NAME = "xszj_{bid}_toc.json"


def _key(title: str) -> str:
    return re.sub(r"\s+", "", html_mod.unescape(title or "")).replace("　", "")


def save_json(path: str, obj) -> None:
    with open(path + ".part", "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(path + ".part", path)


def load_toc(workdir: str, xszj_bid: str, session, delay: float) -> list[dict]:
    """The xszj catalogue, cached in the workdir (``xszj_<bid>_toc.json``)."""
    path = os.path.join(workdir, TOC_NAME.format(bid=xszj_bid))
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)["chapters"]
    title, author, chapters = xszj.fetch_toc(session, xszj_bid)
    save_json(path, {"title": title, "author": author, "chapters": chapters})
    time.sleep(delay)
    return chapters


def fetch_body(session, url: str, delay: float, retries: int = 4) -> list[str]:
    """Paragraphs of one xszj chapter, with the mirror's substitutions undone."""
    last: Exception | None = None
    for attempt in range(retries):
        try:
            _title, paras = xszj.fetch_chapter(session, url)
            time.sleep(delay)
            return [normalize_text(p.strip()) for p in paras if p.strip()]
        except Exception as exc:  # noqa: BLE001 - 429 / reset, wait it out
            last = exc
            wait = delay * (attempt + 2)
            print(f"  retry {attempt + 1}/{retries}: {exc} (wait {wait:.0f}s)")
            time.sleep(wait)
    raise SystemExit(f"FAILED {url}: {last}")


def inserted_titles(entries: list[dict], plan: list[dict]) -> list[dict]:
    """``entries`` with one placeholder per planned chapter after its anchor."""
    anchor = {str(int(item["after"])) for item in plan}
    known = {c["ordernum"] for c in entries}
    missing = anchor - known
    if missing:
        raise SystemExit(f"anchors not in chapters.json: {sorted(missing)}")
    wanted = {(_key(item["title"]), str(int(item["after"]))) for item in plan}
    out, placed = [], set()
    for c in entries:
        out.append(c)
        for item in plan:
            key = (_key(item["title"]), str(int(item["after"])))
            if key in wanted and str(int(item["after"])) == c["ordernum"] \
                    and key not in placed:
                placed.add(key)
                out.append(
                    {
                        "ordernum": "",
                        "title": html_mod.unescape(item["title"]).strip(),
                        "url": item["url"],
                        "_body": item["paragraphs"],
                    }
                )
    if len(placed) != len(wanted):
        raise SystemExit("a plan entry was not placed (duplicate title or anchor)")
    return out


def apply_entries(entries: list[dict], rawdir: str, finish=lambda: None) -> dict[str, str]:
    """Rebuild ``raw/`` under the new numbering; return old->new ordernum map.

    ``finish`` runs once the new folder is in place (it saves chapters.json).
    The old folder is kept as a backup next to it.
    """
    remap: dict[str, str] = {}
    keep: dict[str, str] = {}
    texts: dict[str, str] = {}
    raw_files = {fn for fn in os.listdir(rawdir) if re.fullmatch(r"\d+\.txt", fn)}
    claimed = set()
    for n, entry in enumerate(entries, 1):
        name = f"{n:04d}.txt"
        body = entry.pop("_body", None)
        if body is not None:
            texts[name] = chapter_text(entry["title"], body)
        else:
            old = f"{int(entry['ordernum']):04d}.txt"
            claimed.add(old)
            if old in raw_files:  # a chapter not crawled yet has no file
                keep[name] = old
            remap[entry["ordernum"]] = str(n)
        entry["ordernum"] = str(n)
    strays = sorted(raw_files - claimed)
    if strays:
        raise SystemExit(
            f"raw/ holds chapters that chapters.json does not list: {strays[:5]}. "
            "Add them to chapters.json first, or their place in the book is lost."
        )
    backup = rebuild_rawdir(rawdir, keep, texts, finish)
    print(f"previous raw/ kept as {backup}")
    return remap


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--xszj-bid", required=True, dest="xszj_bid")
    ap.add_argument("--plan", required=True, help="JSON list of {after, title}")
    ap.add_argument("--delay", type=float, default=2.5)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    meta_path = os.path.join(args.workdir, "chapters.json")
    with open(meta_path, encoding="utf-8") as f:
        meta = json.load(f)
    with open(args.plan, encoding="utf-8") as f:
        plan = json.load(f)

    session = xszj.new_session()
    try:
        toc = load_toc(args.workdir, args.xszj_bid, session, args.delay)
        by_title = {}
        for c in toc:
            by_title.setdefault(_key(c["title"]), c)
        for item in plan:
            hit = by_title.get(_key(item["title"]))
            if hit is None:
                raise SystemExit(f"xszj has no chapter titled {item['title']!r}")
            item["url"] = hit["url"]
            print(f"fetch {item['title']} <- {hit['url']}")
            item["paragraphs"] = (
                ["DRY RUN"] if args.dry_run
                else fetch_body(session, hit["url"], args.delay)
            )
    finally:
        session.close()

    entries = inserted_titles(meta["chapters"], plan)
    print(f"chapters: {len(meta['chapters'])} -> {len(entries)} ({len(plan)} inserted)")
    if args.dry_run:
        for i, c in enumerate(entries, 1):
            tag = "INSERT" if "_body" in c else "keep  "
            print(f"  {tag} #{i:04d} {c['title'][:34]}")
        return 0

    meta["chapters"] = entries
    remap = apply_entries(entries, os.path.join(args.workdir, "raw"),
                          lambda: save_json(meta_path, meta))

    progress_path = os.path.join(args.workdir, "progress.json")
    if os.path.exists(progress_path):
        with open(progress_path, encoding="utf-8") as f:
            done = json.load(f)
        # The inserted chapters are complete, and their url belongs to another
        # mirror: a later crawl must not fetch them again.
        added = {c["ordernum"] for c in entries} - set(remap.values())
        save_json(progress_path, sorted({remap.get(str(d), str(d)) for d in done} | added,
                                        key=int))

    print(f"raw saved: {os.path.join(args.workdir, 'raw')} ({len(entries)} chapters)")
    print("next: python -m crawler.crawl --bid <id> --rebuild-only")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
