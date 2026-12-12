"""CLI: crawl raw Chinese book -> raw txt per chapter + merged EPUB.

Sources (--source):
  ixdzs   ixdzs mirror, plain requests           default bid 546610
  shu69   69shuba behind Cloudflare, driven by   default bid 84642
          an undetected Chrome window
  xszj    小说之家, plain requests, utf-8        default bid 336003
  zongheng Zongheng official TOC + reader pages
  fanqie  番茄小说 official: TOC from fanqie, text  default bid 7478055015341378585
          from the archive.org dump when available,
          else PUA-decoded reader pages
  deqixss 得奇小说网, plain pages in reading    default bid 47
          order (body behind its own XHR token)

Examples:
  # test 2 chapters first
  python -m crawler.crawl --bid 546610 --limit 2
  # full book (~455 chapters)
  python -m crawler.crawl --bid 546610
  # another source
  python -m crawler.crawl --source shu69 --bid 84642 --limit 2
  # chapter range + custom output
  python -m crawler.crawl --bid 546610 --from 1 --to 50 --delay 1.0 -o out/book.epub

Resume: progress is checkpointed in <workdir>/progress.json + chapters.json,
re-running continues from the last unfinished chapter.
"""

import argparse
import importlib
import inspect
import json
import os
import re
import time

from tqdm import tqdm

from crawler.titles import clean_chapter_title, without_numbering
from crawler.to_epub import build_epub

SOURCES = {
    "ixdzs": {"module": "crawler.ixdzs", "default_bid": "546610"},
    "shu69": {"module": "crawler.shu69", "default_bid": "84642"},
    "xszj": {"module": "crawler.xszj", "default_bid": "336003"},
    "fanqie": {"module": "crawler.fanqie", "default_bid": "7478055015341378585"},
    "deqixss": {"module": "crawler.deqixss", "default_bid": "47"},
    "zongheng": {"module": "crawler.zongheng", "default_bid": "1341217"},
}


def _norm(s):
    return re.sub(r"\s+", "", s)


def split_leading_blob(paras):
    """Return the fixed paragraph list, or ``None`` when there is no blob.

    Some mirrors ship malformed HTML: an unterminated ``<p>`` swallows the
    whole body, so a parser that calls ``get_text()`` on every ``<p>`` emits
    the entire chapter as one blob paragraph *and then* the real paragraphs.

    The wrapper also held the chapter's opening sentence(s) before its first
    nested ``<p>``, so those are real text that no later paragraph carries —
    keep just that prefix and drop the rest of the blob.
    """
    if len(paras) < 3:
        return None
    head = paras[0]
    if len(head) < 200:
        return None
    for cand in paras[1:4]:
        cand = cand.strip()
        if not cand or len(cand) >= len(head):
            continue
        idx = head.find(cand)
        if idx < 0:
            continue
        prefix = head[:idx].strip()
        # a wrapper's own text is short (its opening sentence); if it is not,
        # this was not a wrapper and we leave the paragraph alone
        if len(prefix) > 400:
            return None
        return ([prefix] if prefix else []) + paras[1:]
    return None


def strip_leading_blob(paras):
    """``split_leading_blob`` for callers that just want paragraphs back."""
    fixed = split_leading_blob(paras)
    return paras if fixed is None else fixed


def _normalized_with_map(text):
    """``(normalized, raw index of each normalized character)``."""
    chars, positions = [], []
    for i, ch in enumerate(text):
        if ch.isspace() or ch in "《》〈〉【】[]()（） \t:：·|—-－_、,，.。":
            continue
        chars.append(ch)
        positions.append(i)
    return "".join(chars), positions


# characters a heading may or may not carry ("年年姐姐亲亲~" vs "年年姐姐亲亲")
_HEADING_NOISE_RE = re.compile(r"[\s《》〈〉【】\[\]()（）:：·|—\-－_、,，.。~～…？！?!*×\"'“”]")


_NUMBER_ONLY_RE = re.compile(r"^\s*第\s*[0-9０-９零一二三四五六七八九十百千两]+\s*[章回节]")


def _heading_key(text):
    return _HEADING_NOISE_RE.sub("", text or "")


def drop_heading_paragraphs(title, paras):
    """Drop leading paragraphs that are the heading itself.

    The mirror may repeat the heading with or without the catalogue's own
    numbering: "第419章 六一书单推荐" over a body that starts with
    "六一书单推荐". Both forms are the heading, not story text.

    xszj also splits the heading across two paragraphs ("第78章" and then
    "901家庭大合影"), so the numbering on its own counts as the heading too.
    """
    if not paras:
        return paras
    forms = {_heading_key(title), _heading_key(without_numbering(title))}
    if without_numbering(title) != title:
        forms.add(_heading_key(_NUMBER_ONLY_RE.search(title).group(0)))
    forms.discard("")
    while paras:
        key = _heading_key(paras[0])
        if key in forms:
            paras = paras[1:]
            continue
        # a heading that arrived with *stale* numbering in front of it:
        # "第1183章叶学长，你不是人啊！" above the title "第1186章 叶学长，你不是人啊！"
        inner = _heading_key(without_numbering(paras[0]))
        if inner and inner != key and inner in forms:
            paras = paras[1:]
            continue
        break
    return paras


def strip_glued_title(title, paras):
    """Drop a heading that the mirror glued onto the first paragraph.

    xszj (book 287409, 重生之逆流十年) sometimes puts the chapter heading
    *inside* the body's first ``<p>``, so the line reads
    "第50章 晚饭抢鸡腿临近傍晚的时候，徐岁岁总算玩累了…" — the heading is
    repeated onto the story text and the paragraph's real start is lost.

    The comparison ignores spaces and the punctuation a heading may or may not
    carry, and needs a real remainder: a paragraph that *is* the heading is
    dropped by the caller's exact-match rule, not here.
    """
    if not paras or not title:
        return paras
    head = paras[0]
    head_key, positions = _normalized_with_map(head)
    # the heading may or may not carry the catalogue's numbering on the page
    # ("第79章 知知拍了拍你" over a body starting "知知拍了拍你 人果然…")
    for form in (title, without_numbering(title)):
        key, _ = _normalized_with_map(form)
        if not key or not head_key.startswith(key):
            continue
        if len(head_key) - len(key) < 2:  # the paragraph *is* the heading
            continue
        # the title's closing wrappers/spaces are not story text (they were
        # dropped from the normalized form, so they are still in the raw string)
        rest = head[positions[len(key) - 1] + 1:].lstrip(
            " \t\u3000:：·|—-－_、,，.。;；)）】》」"
        ).strip()
        if rest:
            return [rest] + paras[1:]
    return paras


def strip_previous_chapter_overlap(prev, paras):
    """Drop a leading block the mirror repeated from the previous chapter.

    xszj (book 37677, 我女友是up主) serves some chapter pages with the previous
    page's text in front of their own: ``raw/0123.txt`` opened with all 72
    paragraphs of ``raw/0122.txt``, and ``raw/0036.txt`` with the first 9 of
    ``raw/0035.txt``. Left alone, the reader shows the same passage twice and
    every translation job pays for it twice.

    Only a block that starts at the chapter's *first* paragraph counts, and at
    least one paragraph of the chapter is always kept — a chapter never ends up
    empty because it happened to repeat its neighbour.
    """
    if not prev or len(paras) < 4:
        return paras
    limit = min(len(prev), len(paras) - 1)
    common = 0
    while common < limit and _norm(paras[common]) == _norm(prev[common]):
        common += 1
    return paras[common:] if common >= 3 else paras


def _read_raw_body(rawdir, order):
    """Paragraphs of an already-crawled chapter, or ``[]`` when it is absent."""
    path = os.path.join(rawdir, f"{order:04d}.txt")
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()[1:]
    return [ln.strip() for ln in lines if ln.strip()]


def _load_json(path, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def _save_json(path, obj):
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default="ixdzs", choices=sorted(SOURCES), help="where to crawl from")
    ap.add_argument("--bid", default=None, help="book id on that source (e.g. ixdzs 546610, shu69 84642)")
    ap.add_argument("--headless", action="store_true", help="shu69: run Chrome headless")
    ap.add_argument("--limit", type=int, default=None, help="crawl only first N chapters")
    ap.add_argument("--from", dest="from_ch", type=int, default=1, help="1-based start")
    ap.add_argument("--to", dest="to_ch", type=int, default=None, help="1-based end inclusive")
    ap.add_argument("--delay", type=float, default=1.2, help="seconds between requests")
    ap.add_argument("--workdir", default=None, help="raw/progress dir (default data/<bid>)")
    ap.add_argument(
        "--title",
        default=None,
        help="override book title (chapters.json + epub filename), e.g. the "
        "original title when the source renamed the book",
    )
    ap.add_argument("-o", "--output", default=None, help="output epub path")
    ap.add_argument("--no-epub", action="store_true", help="skip epub, keep raw only")
    ap.add_argument("--reset", action="store_true", help="ignore checkpoint, recrawl")
    ap.add_argument(
        "--rebuild-only",
        action="store_true",
        help="skip network; rebuild EPUB from workdir/raw/*.txt (for appended chapters)",
    )
    args = ap.parse_args()

    if args.bid is None:
        args.bid = SOURCES[args.source]["default_bid"]
    src = importlib.import_module(SOURCES[args.source]["module"])

    workdir = args.workdir or os.path.join("data", str(args.bid))
    os.makedirs(workdir, exist_ok=True)
    rawdir = os.path.join(workdir, "raw")
    os.makedirs(rawdir, exist_ok=True)

    session = None
    if not args.rebuild_only:
        kwargs = {}
        if args.headless and "headless" in inspect.signature(src.new_session).parameters:
            kwargs["headless"] = True
        session = src.new_session(**kwargs)
    try:
        if args.rebuild_only:
            meta = _load_json(os.path.join(workdir, "chapters.json"), {})
            book_title = args.title or meta.get("title", str(args.bid))
            if args.title and meta.get("title") != args.title:
                # keep the renamed title across rebuilds
                meta["title"] = args.title
                _save_json(os.path.join(workdir, "chapters.json"), meta)
            author = meta.get("author", "")
            toc = meta.get("chapters", [])
            # pick up any raw/*.txt not listed in chapters.json (manually appended)
            known = {f"{int(c['ordernum']):04d}.txt" for c in toc}
            for fn in sorted(os.listdir(rawdir)):
                if fn.endswith(".txt") and fn not in known:
                    with open(os.path.join(rawdir, fn), encoding="utf-8") as f:
                        first = f.readline().strip()
                    toc.append(
                        {
                            "ordernum": str(int(fn.split(".")[0])),
                            "title": first,
                            "url": "",
                        }
                    )
            toc.sort(key=lambda c: int(c["ordernum"]))
        else:
            print(f"Fetching TOC ({args.source}) bid={args.bid} ...")
            for attempt in range(4):
                try:
                    book_title, author, toc = src.fetch_toc(session, args.bid)
                    break
                except Exception as e:  # noqa: BLE001 - retry then fail loudly
                    wait = 2.0 * (attempt + 1)
                    print(f"\n[retry {attempt+1}/4] toc {e} (wait {wait}s)")
                    time.sleep(wait)
            else:
                raise SystemExit(f"FAILED TOC ({args.source} bid={args.bid})")
            source_title = book_title
            if args.title:
                book_title = args.title
                if source_title != book_title:
                    print(f"(source title: {source_title})")
            print(f"Book: {book_title} | Author: {author} | Chapters: {len(toc)}")
            # Preserve manually appended chapters (e.g. from another mirror)
            # that the fresh TOC does not list.
            old = _load_json(os.path.join(workdir, "chapters.json"), {}).get("chapters", [])
            known_orders = {c["ordernum"] for c in toc}
            for c in old:
                if c["ordernum"] not in known_orders:
                    toc.append(c)
            toc.sort(key=lambda c: int(c["ordernum"]))
            meta = {"title": book_title, "author": author, "chapters": toc}
            if args.title and source_title != book_title:
                meta["source_title"] = source_title
            _save_json(os.path.join(workdir, "chapters.json"), meta)

        if args.rebuild_only:
            selected = []
        else:
            selected = toc[args.from_ch - 1 : args.to_ch]
            if args.limit is not None:
                selected = selected[: args.limit]
        print(f"Selected {len(selected)} chapters (delay={args.delay}s)")

        progress_path = os.path.join(workdir, "progress.json")
        done = set() if args.reset else set(_load_json(progress_path, []))

        for ch in tqdm(selected, desc="Crawling"):
            key = ch["ordernum"]
            raw_path = os.path.join(rawdir, f"{int(key):04d}.txt")
            if key in done and os.path.exists(raw_path):
                continue
            for attempt in range(4):
                try:
                    page_title, paras = src.fetch_chapter(session, ch["url"])
                    prev_paras = _read_raw_body(rawdir, int(key) - 1)
                    paras = strip_previous_chapter_overlap(prev_paras, paras)
                    # A mirror's <h1> often carries the book name in front of
                    # the chapter title ("<book> 第1章 …"); the TOC title is the
                    # source's own numbering, so the heading is reduced to it.
                    title = clean_chapter_title(page_title, book_title, ch["title"])
                    # safety net: drop leading dup of the final title as well
                    paras = drop_heading_paragraphs(title, paras)
                    paras = strip_glued_title(title, paras)
                    paras = strip_leading_blob(paras)
                    with open(raw_path, "w", encoding="utf-8") as f:
                        f.write(title + "\n" + "\n".join("　　" + p for p in paras) + "\n")
                    done.add(key)
                    _save_json(progress_path, sorted(done, key=int))
                    break
                except Exception as e:  # noqa: BLE001 - retry then fail loudly
                    wait = 2.0 * (attempt + 1)
                    print(f"\n[retry {attempt+1}/4] p{key} {e} (wait {wait}s)")
                    time.sleep(wait)
            else:
                raise SystemExit(f"FAILED chapter p{key} {ch['url']}")
            time.sleep(args.delay)

        print(f"Raw saved: {rawdir} ({len(done)} chapters)")
    finally:
        if session is not None:
            session.close()

    if args.no_epub:
        return

    epub_chapters = []
    for ch in toc:
        key = ch["ordernum"]
        raw_path = os.path.join(rawdir, f"{int(key):04d}.txt")
        if not os.path.exists(raw_path):
            continue  # not in selected range
        with open(raw_path, encoding="utf-8") as f:
            lines = f.read().splitlines()
        # Rebuilds run over raw files written by older runs, so the heading is
        # normalised here too — a rebuild must be able to repair a title.
        title = clean_chapter_title(lines[0] if lines else "", book_title, ch["title"])
        epub_chapters.append(
            {"title": title, "paragraphs": [ln.strip() for ln in lines[1:] if ln.strip()]}
        )
    out = args.output or os.path.join(workdir, f"{book_title}.epub")
    build_epub(book_title, author, epub_chapters, out)
    print(f"EPUB: {out} ({len(epub_chapters)} chapters)")


if __name__ == "__main__":
    main()
