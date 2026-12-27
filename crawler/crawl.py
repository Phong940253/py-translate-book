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

from crawler.rawfile import safe_filename, write_chapter, write_json
from crawler.titles import NUMBER_ONLY_RE, clean_chapter_title, same_chapter, without_numbering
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
    # Compare without whitespace, but cut the original string.
    where = [i for i, ch in enumerate(head) if not ch.isspace()]
    flat = "".join(head[i] for i in where)
    for start in range(1, min(4, len(paras))):
        first = _norm(paras[start])
        idx = flat.find(first) if first else -1
        if idx < 0:
            continue
        # a wrapper's own text is short (its opening sentence); if it is not,
        # this was not a wrapper and we leave the paragraph alone
        if idx > 400 or not _is_copy_of(flat[idx:], paras[start:]):
            continue
        prefix = head[: where[idx]].strip()
        return ([prefix] if prefix else []) + paras[1:]
    return None


def _is_copy_of(tail, paras):
    """Whether ``tail`` is made of ``paras`` in order, so dropping it is safe.

    One short line ("……") occurring inside a long opening paragraph is a
    coincidence; cutting there loses story text. A blob repeats several of the
    following paragraphs back to back and holds next to nothing else.
    """
    if len(tail) < 100:
        return False
    pos = covered = matched = 0
    for para in paras:
        text = _norm(para)
        at = tail.find(text, pos, pos + len(text) + 50) if text else -1
        if at < 0:
            continue
        pos = at + len(text)
        covered += len(text)
        matched += 1
    return matched >= 2 and covered >= len(tail) * 0.9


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


_QUOTES = "“”\"「」『』"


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
        forms.add(_heading_key(NUMBER_ONLY_RE.search(title).group(0)))
    forms.discard("")
    quoted_title = any(q in title for q in _QUOTES)
    while paras:
        # Dialogue that says the title is story text ("“你怎么在这！”" under
        # "第5章 你怎么在这？"), unless the title itself is a quotation.
        if not quoted_title and paras[0].strip()[:1] in tuple(_QUOTES):
            break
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

    Without its numbering the title is an ordinary phrase, often a name: under
    "第3章 陈默" the line "陈默走进教室" is story text. That form only counts
    when whitespace sets it off from what follows.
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
        tail = head[positions[len(key) - 1] + 1:].lstrip("）)】》」~～!！?？…")
        if NUMBER_ONLY_RE.match(form) is None and not tail[:1].isspace():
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


_save_json = write_json


def _is_same_entry(old, new):
    """Whether two catalogue entries are the same chapter.

    An unchanged url proves it, except on sources that build the url from the
    position (ixdzs ``p12.html``): there it only says "the 12th entry".
    """
    url = new.get("url") or ""
    if url and url == old.get("url"):
        tail = url.rstrip("/").rsplit("/", 1)[-1]
        if not re.fullmatch(rf"\D*0*{re.escape(str(new['ordernum']))}\D*", tail):
            return True
    return same_chapter(old.get("title", ""), new.get("title", ""))


def merge_toc(old, new, has_raw):
    """The catalogue to crawl with, keeping the numbers ``raw/`` already uses.

    Progress is keyed by position. When chapters were inserted locally (a repair
    from another mirror) the site's own positions no longer fit the files, and
    taking its catalogue as is would relabel them and skip as many new chapters
    at the end. Then the local list stays and only the site's new tail is added.
    Returns ``None`` when the two cannot be lined up.
    """
    by_order = {str(c["ordernum"]): c for c in old}
    clash = any(
        str(c["ordernum"]) in by_order
        and has_raw(str(c["ordernum"]))
        and not _is_same_entry(by_order[str(c["ordernum"])], c)
        for c in new
    )
    if not clash:
        known = {str(c["ordernum"]) for c in new}
        merged = list(new) + [c for c in old if str(c["ordernum"]) not in known]
        return sorted(merged, key=lambda c: int(c["ordernum"]))

    merged = [dict(c) for c in sorted(old, key=lambda c: int(c["ordernum"]))]
    at = 0
    tail = []
    for entry in new:
        hit = next((i for i in range(at, len(merged)) if _is_same_entry(merged[i], entry)), None)
        if hit is None:
            tail.append(entry)
            continue
        if tail:  # new chapters in the middle: only the user can renumber raw/
            return None
        merged[hit]["url"] = entry.get("url", "")
        at = hit + 1
    if at == 0:
        return None
    last = int(merged[-1]["ordernum"])
    for i, entry in enumerate(tail, 1):
        merged.append({**entry, "ordernum": str(last + i)})
    return merged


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
    ap.add_argument("--reset", action="store_true",
                    help="ignore the checkpoint of the selected chapters, recrawl them")
    ap.add_argument(
        "--accept-toc",
        action="store_true",
        help="use the site's catalogue even where it disagrees with the crawled files",
    )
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
            trust = args.accept_toc

            def has_raw(order):
                path = os.path.join(rawdir, f"{int(order):04d}.txt")
                return not trust and os.path.exists(path)

            site_count = len(toc)
            toc = merge_toc(old, toc, has_raw)
            if toc is None:
                raise SystemExit(
                    "the site's catalogue no longer matches the crawled chapters "
                    f"({len(old)} local, {site_count} on the site): positions moved, so "
                    "continuing would mix chapters up. Nothing was changed. Insert the "
                    "missing chapters first (docs/crawl-source-repair.md), or pass "
                    "--accept-toc if raw/ really follows the site's order."
                )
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
        done = {str(k) for k in _load_json(progress_path, [])}
        if args.reset:
            # only what is about to be crawled again: forgetting the rest makes
            # the next run overwrite chapters nobody asked to refetch
            done -= {str(c["ordernum"]) for c in selected}
        empty = []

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
                    if not paras:
                        # Heading only: keep the slot so later chapters do not
                        # move up, but leave it open for the next run.
                        empty.append(key)
                        if not _read_raw_body(rawdir, int(key)):
                            write_chapter(raw_path, title, [])
                        done.discard(key)
                        break
                    write_chapter(raw_path, title, paras)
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
        if empty:
            print(f"WARNING: no text on the page of {len(empty)} chapter(s): "
                  f"{', '.join(empty[:20])} - re-run to try them again")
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
    out = args.output or os.path.join(workdir, f"{safe_filename(book_title)}.epub")
    build_epub(book_title, author, epub_chapters, out)
    print(f"EPUB: {out} ({len(epub_chapters)} chapters)")


if __name__ == "__main__":
    main()
