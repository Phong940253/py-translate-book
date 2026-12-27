# -*- coding: utf-8 -*-
"""Crawl a mianhuatang-style Chinese novel mirror.

These mirrors (mianhuatang123.com, haokanshuba.com, tuihunliu.com, ...) use the
same CMS: a chapter page contains the first part of the chapter in
``div#chaptercontent`` and puts the rest in ``var c="..."``.  A 10-second
countdown in ``/public/js/get20260103.js`` calls ``php_decrypt_js(c)`` and
inserts the decoded HTML into ``#morecontent`` -- but only for mobile clients.
We fetch the partial HTML with plain requests and batch-decode every ``c``
with the site's own JS through Node, so no browser is needed.

Usage:
  python tools/mirrors/crawl_mianhuatang.py --bid 1327709 --book /book/6vk4/
  python tools/mirrors/crawl_mianhuatang.py --bid 1327709 --book /book/6vk4/ --limit 3
  python tools/mirrors/crawl_mianhuatang.py --bid 1327709 --book /book/6vk4/ --rebuild-only

Resume: chapter pages are cached in <workdir>/parts/NNNN.json; re-running
skips parts that already exist.  Decoded fragments are cached in
<workdir>/decoded.json, raw text in <workdir>/raw/NNNN.txt.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time

import requests
from bs4 import BeautifulSoup
from tqdm import tqdm

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from crawler.rawfile import safe_filename, write_chapter  # noqa: E402
from crawler.to_epub import build_epub  # noqa: E402

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/155.0.0.0 Safari/537.36"
)
HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Upgrade-Insecure-Requests": "1",
}

# Lines injected by the mirror.  Keep this list conservative: it is better to
# leave one ad line than to delete story text.
AD_MARKERS = (
    "mianhuatang123.com",
    "haokanshuba.com",
    "tuihunliu.com",
    "新棉花糖小说网",
    "孤独的蜡烛提示您",
    "天才一秒记住",
    "请记住本站",
    "若浏览器显示没有新章节",
    "退出阅读模式",
    "更多内容加载中",
    "本站只支持手机浏览器访问",
    "章节内容加载失败",
    "请收藏本站",
)
# Ordinary words in a novel about readers and writers ("他翻开最新章节…"): an ad
# strings several of them together or consists of nothing else.
WEAK_AD_MARKERS = (
    "好看书吧",
    "退婚流小说",
    "第一时间更新",
    "请大家收藏",
    "最新章节",
    "无弹窗",
    "本章未完",
    "点击下一页",
    "继续阅读",
)
URL_RE = re.compile(r"(?:https?://|www\.)[A-Za-z0-9.-]+")
ZERO_WIDTH_RE = re.compile("[\u200b\u200c\u200d\ufeff]")
PAGE_RE = re.compile(r"\s*[（(]第(\d+)/(\d+)页[）)]\s*")


def log(*args):
    print(*args, flush=True)


def write_json(path, obj):
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def load_json(path, default):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def new_session():
    s = requests.Session()
    s.headers.update(HEADERS)
    s.cookies.set("__sc_clearance", "1")
    return s


def fetch_html(session, url, retries=5):
    last = None
    for attempt in range(retries):
        try:
            r = session.get(url, timeout=30)
            if r.status_code == 200 and "正在检查您的浏览器" not in r.text:
                return r.text
            last = f"HTTP {r.status_code}, {len(r.content)} bytes"
            if "正在检查您的浏览器" in r.text:
                # The site's JS challenge is a trivial cookie; refresh it.
                session.cookies.set("__sc_clearance", "1")
        except Exception as e:  # noqa: BLE001 - retry then fail
            last = repr(e)
        wait = 2.0 * (attempt + 1)
        log(f"  [retry {attempt + 1}/{retries}] {url} ({last}, wait {wait:.0f}s)")
        time.sleep(wait)
    raise RuntimeError(f"fetch failed: {url} ({last})")


def chapter_link(a, base):
    href = a.get("href", "")
    if href.startswith("javascript"):
        m = re.search(r"location\.href=['\"]([^'\"]+)['\"]", a.get("onclick", ""))
        if not m:
            return None
        href = m.group(1)
    if href.startswith("/"):
        return base + href
    if href.startswith("http"):
        return href
    return None


def chapter_number(title):
    m = re.search(r"第(\d+)章", title)
    return int(m.group(1)) if m else None


def clean_title(title):
    title = re.sub(r"\s+", " ", title).strip()
    title = PAGE_RE.sub("", title).strip()
    title = re.sub(r"^第一卷\s*", "", title).strip()
    return title


def add_links(soup, base, chapters, book_prefix=None):
    added = 0
    for a in soup.find_all("a"):
        text = a.get_text(" ", strip=True)
        n = chapter_number(text)
        if n is None:
            continue
        url = chapter_link(a, base)
        if not url:
            continue
        if book_prefix and not url.startswith(book_prefix):
            continue
        title = clean_title(text)
        if n not in chapters:
            chapters[n] = {"ordernum": str(n), "title": title, "url": url}
            added += 1
    return added


def meta_content(soup, prop):
    tag = soup.find("meta", attrs={"property": prop})
    return (tag.get("content") or "").strip() if tag else ""


def fetch_toc(session, base, book_path):
    book_url = base + book_path
    html = fetch_html(session, book_url)
    soup = BeautifulSoup(html, "html.parser")
    title = meta_content(soup, "og:novel:book_name") or meta_content(soup, "og:title")
    author = meta_content(soup, "og:novel:author")
    latest = meta_content(soup, "og:novel:latest_chapter_name")
    if not title:
        title = (soup.title.get_text(strip=True) if soup.title else "").split("全文")[0]
    log(f"TOC: {title} | {author or '?'} | latest={latest or '?'}")

    book_prefix = base + book_path
    chapters = {}
    add_links(soup, base, chapters, book_prefix)
    log(f"  book page: {len(chapters)} chapters")

    stale = 0
    for page in range(1, 20):
        url = f"{base}{book_path}{page}/"
        html = fetch_html(session, url)
        soup = BeautifulSoup(html, "html.parser")
        added = add_links(soup, base, chapters, book_prefix)
        log(f"  page {page}: +{added} (total {len(chapters)})")
        if added == 0:
            stale += 1
            if page >= 2 and stale >= 2:
                break
        else:
            stale = 0

    max_n = max(chapters) if chapters else 0
    latest_n = chapter_number(latest or "")
    if latest_n:
        max_n = max(max_n, latest_n)

    # Fill any gap by walking "上一章" backwards from the next known chapter.
    missing = [n for n in range(1, max_n + 1) if n not in chapters]
    if missing:
        log(f"  gap fill: {len(missing)} missing chapters")
        for n in missing:
            nxt = next((k for k in range(n + 1, max_n + 1) if k in chapters), None)
            if nxt is None:
                continue
            url = chapters[nxt]["url"]
            cur = nxt
            while cur > n and url:
                html = fetch_html(session, url)
                soup = BeautifulSoup(html, "html.parser")
                h1 = soup.find("h1")
                htitle = clean_title(h1.get_text(" ", strip=True)) if h1 else ""
                hn = chapter_number(htitle)
                if hn is not None:
                    chapters.setdefault(hn, {"ordernum": str(hn), "title": htitle, "url": url})
                    cur = hn
                prev = None
                for a in soup.find_all("a"):
                    if "上一章" in a.get_text(" ", strip=True):
                        prev = chapter_link(a, base)
                        if prev:
                            break
                if not prev:
                    break
                url = prev
                time.sleep(0.1)

    missing = [n for n in range(1, max_n + 1) if n not in chapters]
    if missing:
        raise RuntimeError(f"TOC still missing {len(missing)} chapters: {missing[:20]}")

    ordered = [chapters[n] for n in sorted(chapters)]
    return title, author, ordered


def extract_page(html, fallback_title, url):
    soup = BeautifulSoup(html, "html.parser")

    h1 = soup.find("h1")
    raw_title = h1.get_text(" ", strip=True) if h1 else fallback_title
    marker = PAGE_RE.search(raw_title or "")
    if marker:
        page, total = int(marker.group(1)), int(marker.group(2))
    else:
        page, total = 1, 1
        m = re.search(r"_(\d+)\.html(?:$|[?#])", url)
        if m:
            page = int(m.group(1))

    title = clean_title(raw_title) or fallback_title

    node = soup.find("div", id="chaptercontent")
    partial = ""
    if node:
        more = node.find("div", id="morecontent")
        if more:
            more.decompose()
        for br in node.find_all("br"):
            br.replace_with("\n")
        partial = node.get_text("\n")

    m = re.search(r"var\s+c\s*=\s*[\"']([^\"']+)[\"']", html)
    payload = m.group(1) if m else ""

    return {
        "url": url,
        "title": title,
        "partial": partial,
        "c": payload,
        "page": page,
        "total": total,
    }


def next_page_url(html, base, page):
    """Return the URL of the next page of this chapter, or None.

    Paginated chapters have a real ``next_page = "..._2.html"`` link; normal
    chapters point at the next chapter (or javascript:), so the ``_N.html``
    check filters them out.
    """
    candidates = []
    m = re.search(r"(?:const|let|var)\s+next_page\s*=\s*[\"']([^\"']+)[\"']", html)
    if m:
        candidates.append(m.group(1))
    soup = BeautifulSoup(html, "html.parser")
    for a in soup.find_all("a"):
        if "下一章" in a.get_text(" ", strip=True):
            u = chapter_link(a, base)
            if u:
                candidates.append(u)
    for u in candidates:
        if u.startswith("/"):
            u = base + u
        if re.search(rf"_{page + 1}\.html(?:$|[?#])", u):
            return u
    return None


def fetch_chapter_pages(session, url, fallback_title, base):
    html = fetch_html(session, url)
    first = extract_page(html, fallback_title, url)
    pages = [first]
    page, total = first["page"], first["total"]
    while page < total:
        nxt = next_page_url(html, base, page)
        if not nxt:
            log(f"  warning: {url} page {page}/{total} has no next page link")
            break
        html = fetch_html(session, nxt)
        nxt_page = extract_page(html, fallback_title, nxt)
        pages.append(nxt_page)
        if nxt_page["page"] <= page:
            # The title marker is missing; trust the _N.html suffix.
            m = re.search(r"_(\d+)\.html", nxt)
            nxt_page["page"] = int(m.group(1)) if m else page + 1
        page = nxt_page["page"]
        total = max(total, nxt_page["total"])
    return pages[0]["title"], pages


def split_lines(text):
    text = ZERO_WIDTH_RE.sub("", text or "")
    text = text.replace("\xa0", " ").replace("\r", "\n")
    return [ln.strip() for ln in text.splitlines() if ln.strip()]


def is_ad_line(line):
    s = line.strip()
    if not s:
        return True
    if any(marker in s for marker in AD_MARKERS):
        return True
    weak = [marker for marker in WEAK_AD_MARKERS if marker in s]
    if len(weak) > 1 or (weak and re.sub(r"\W+", "", s) == weak[0]):
        return True
    if URL_RE.search(s) and len(s) < 300:
        return True
    return False


def clean_lines(lines):
    out = []
    for line in lines:
        if is_ad_line(line):
            continue
        # The mirror doubles lines, but "“啊！”" said twice is two speakers.
        if out and line == out[-1] and not (line[0] in "“「『\"" and len(line) <= 12):
            continue
        out.append(line)
    return out


def html_to_lines(fragment):
    if not fragment:
        return []
    soup = BeautifulSoup(fragment, "html.parser")
    for br in soup.find_all("br"):
        br.replace_with("\n")
    return split_lines(soup.get_text("\n"))


def trim_overlap(prefix, suffix):
    """Remove a repeated block when the decoded part overlaps the partial text."""
    limit = min(len(prefix), len(suffix), 30)
    for k in range(limit, 1, -1):
        if prefix[-k:] == suffix[:k]:
            return suffix[k:]
    return suffix


def run_decoder(node_exe, script, input_path, output_path, decoder_path):
    cmd = [node_exe, script, input_path, output_path, decoder_path]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    if proc.stderr.strip():
        log(proc.stderr.strip())
    if not os.path.exists(output_path):
        raise RuntimeError(f"decoder failed: {proc.stderr.strip() or proc.returncode}")
    return proc.returncode


def decode_parts(workdir, parts, node_exe, decoder_path, chunk_size=60):
    decoded_path = os.path.join(workdir, "decoded.json")
    decoded = load_json(decoded_path, {})
    todo = {}
    for n, part in parts.items():
        pages = part.get("pages")
        if pages:
            for idx, page in enumerate(pages, 1):
                c = page.get("c")
                if not c:
                    continue
                key = str(n) if idx == 1 else f"{n}_{idx}"
                if key not in decoded:
                    todo[key] = c
        elif part.get("c") and str(n) not in decoded:
            todo[str(n)] = part["c"]
    if not todo:
        log(f"Decode: nothing to do ({len(decoded)} cached)")
        return decoded

    script = os.path.join(ROOT, "tools", "mirrors", "mht_decode.js")
    if not os.path.exists(script):
        raise RuntimeError(f"missing decoder driver: {script}")

    def key_order(k):
        m = re.match(r"(\d+)(?:_(\d+))?$", k)
        return (int(m.group(1)), int(m.group(2) or 1)) if m else (10**9, 0)

    keys = sorted(todo, key=key_order)
    log(f"Decode: {len(keys)} chapters in chunks of {chunk_size}")
    for start in range(0, len(keys), chunk_size):
        chunk = keys[start : start + chunk_size]
        input_path = os.path.join(workdir, "decode_input.json")
        output_path = os.path.join(workdir, "decode_output.json")
        write_json(input_path, {k: todo[k] for k in chunk})
        # A file left by the previous chunk would pass for this one's result.
        if os.path.exists(output_path):
            os.remove(output_path)
        rc = run_decoder(node_exe, script, input_path, output_path, decoder_path)
        out = load_json(output_path, {})
        got = 0
        for k in chunk:
            value = out.get(k, "")
            if value:
                decoded[k] = value
                got += 1
        write_json(decoded_path, decoded)
        log(f"  chunk {start // chunk_size + 1}: {got}/{len(chunk)} ok (rc={rc})")
        if got < len(chunk):
            bad = [k for k in chunk if not out.get(k)]
            log(f"  decode failures: {bad[:10]}{' ...' if len(bad) > 10 else ''}")
    return decoded


def missing_pages(part):
    """Whether the site announced more pages than were fetched."""
    pages = part.get("pages") or []
    if not pages:
        return False
    return max(p.get("page") or 1 for p in pages) < max(p.get("total") or 1 for p in pages)


def undecoded_pages(n, part, decoded):
    """Keys of the page remainders that are still encrypted."""
    pages = part.get("pages") or [part]
    keys = [str(n) if idx == 1 else f"{n}_{idx}" for idx in range(1, len(pages) + 1)]
    return [k for k, page in zip(keys, pages) if page.get("c") and not decoded.get(k)]


def build_raw(workdir, toc, parts, decoded, allow_partial=False):
    """Write ``raw/`` from the cached parts; return ``(written, chars, problems)``.

    A chapter with a missing half is reported as ``incomplete`` and not written:
    a chapter that stops midway looks finished to everything downstream.
    """
    rawdir = os.path.join(workdir, "raw")
    os.makedirs(rawdir, exist_ok=True)
    written = 0
    total_chars = 0
    problems = []
    for ch in toc:
        n = int(ch["ordernum"])
        part = parts.get(n)
        if not part:
            problems.append(f"missing part {n}")
            continue
        if not allow_partial and (missing_pages(part) or undecoded_pages(n, part, decoded)):
            problems.append(f"incomplete {n}")
            continue
        pages = part.get("pages")
        if pages:
            collected = []
            for idx, page in enumerate(pages, 1):
                p_lines = clean_lines(split_lines(page.get("partial", "")))
                key = str(n) if idx == 1 else f"{n}_{idx}"
                # Pages patched from another source (e.g. ixdzs8) have no
                # obfuscated remainder; don't append a stale cached fragment.
                r_lines = clean_lines(html_to_lines(decoded.get(key, ""))) if page.get("c") else []
                r_lines = trim_overlap(p_lines, r_lines)
                collected.extend(p_lines + r_lines)
            lines = clean_lines(collected)
        else:
            p_lines = clean_lines(split_lines(part.get("partial", "")))
            r_lines = clean_lines(html_to_lines(decoded.get(str(n), "")))
            r_lines = trim_overlap(p_lines, r_lines)
            lines = clean_lines(p_lines + r_lines)
        if not lines:
            problems.append(f"no text {n}")
            continue
        title = part.get("title") or ch["title"]
        # Drop a duplicated title line if the site left one in the body.
        while lines and lines[0] == title:
            lines = lines[1:]
        if not lines:
            problems.append(f"title-only {n}")
            continue
        path = os.path.join(rawdir, f"{n:04d}.txt")
        write_chapter(path, title, lines)
        written += 1
        total_chars += sum(len(ln) for ln in lines)
    return written, total_chars, problems


def load_progress(path):
    """Fetched chapter numbers; the file holds strings, older ones held ints."""
    return {int(n) for n in load_json(path, [])}


def save_progress(path, done):
    """Write progress in the string form ``crawler.crawl`` uses."""
    write_json(path, [str(n) for n in sorted(done)])


def build_book(workdir, title, author, toc):
    rawdir = os.path.join(workdir, "raw")
    chapters = []
    for ch in toc:
        n = int(ch["ordernum"])
        path = os.path.join(rawdir, f"{n:04d}.txt")
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
        if not lines:
            continue
        chapters.append(
            {
                "title": lines[0].strip(),
                "paragraphs": [ln.strip() for ln in lines[1:] if ln.strip()],
            }
        )
    out = os.path.join(workdir, f"{safe_filename(title)}.epub")
    build_epub(title, author, chapters, out)
    return out, len(chapters)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--base", default="https://www.mianhuatang123.com")
    ap.add_argument("--book", default="/book/6vk4/", help="book path, e.g. /book/6vk4/")
    ap.add_argument("--bid", default="1327709", help="workdir name under data/")
    ap.add_argument("--title", default=None)
    ap.add_argument("--author", default=None)
    ap.add_argument("--workdir", default=None)
    ap.add_argument("--from", dest="from_ch", type=int, default=1)
    ap.add_argument("--to", dest="to_ch", type=int, default=None)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--delay", type=float, default=0.35)
    ap.add_argument("--node", default="node")
    ap.add_argument("--reset", action="store_true", help="refetch selected chapters")
    ap.add_argument("--rebuild-only", action="store_true", help="no network; rebuild raw + epub")
    ap.add_argument("--no-decode", action="store_true", help="leave chapters partial")
    ap.add_argument("--allow-partial", action="store_true",
                    help="write chapters even when a page or its decoded half is missing")
    ap.add_argument("--no-epub", action="store_true")
    args = ap.parse_args()

    workdir = args.workdir or os.path.join(ROOT, "data", str(args.bid))
    partsdir = os.path.join(workdir, "parts")
    os.makedirs(partsdir, exist_ok=True)

    if args.rebuild_only:
        meta = load_json(os.path.join(workdir, "chapters.json"), {})
        title = args.title or meta.get("title")
        author = args.author or meta.get("author", "")
        toc = meta.get("chapters", [])
        if not toc:
            raise SystemExit(f"no chapters.json in {workdir}")
        parts = {}
        for ch in toc:
            n = int(ch["ordernum"])
            parts[n] = load_json(os.path.join(partsdir, f"{n:04d}.json"), {})
            parts[n].setdefault("title", ch["title"])
        decoded = load_json(os.path.join(workdir, "decoded.json"), {})
    else:
        session = new_session()
        log(f"TOC from {args.base}{args.book}")
        title, author, toc = fetch_toc(session, args.base, args.book)
        title = args.title or title
        author = args.author or author
        if args.to_ch is not None:
            toc = [c for c in toc if args.from_ch <= int(c["ordernum"]) <= args.to_ch]
        elif args.from_ch > 1 or args.limit is not None:
            toc = [c for c in toc if int(c["ordernum"]) >= args.from_ch]
        if args.limit is not None:
            toc = toc[: args.limit]
        log(f"Book: {title} | {author or '?'} | selected {len(toc)} chapters")

        # Keep the full TOC metadata even for a limited crawl.
        full_toc_path = os.path.join(workdir, "chapters.json")
        full_meta = load_json(full_toc_path, {})
        if full_meta.get("chapters"):
            merged = {c["ordernum"]: c for c in full_meta["chapters"]}
            for c in toc:
                merged[c["ordernum"]] = c
            full_toc = [merged[k] for k in sorted(merged, key=int)]
        else:
            full_toc = toc
        write_json(
            full_toc_path,
            {"title": title, "author": author, "chapters": full_toc},
        )

        progress_path = os.path.join(workdir, "progress.json")
        done = load_progress(progress_path)
        if args.reset:
            done -= {int(c["ordernum"]) for c in toc}
        for ch in tqdm(toc, desc="Crawling"):
            n = int(ch["ordernum"])
            part_path = os.path.join(partsdir, f"{n:04d}.json")
            if n in done and os.path.exists(part_path):
                continue
            ctitle, pages = fetch_chapter_pages(session, ch["url"], ch["title"], args.base)
            write_json(
                part_path,
                {
                    "ordernum": str(n),
                    "title": ctitle,
                    "url": ch["url"],
                    "pages": pages,
                },
            )
            if missing_pages({"pages": pages}):
                done.discard(n)  # fetch it again next time
            else:
                done.add(n)
            save_progress(progress_path, done)
            time.sleep(args.delay)

        parts = {}
        for ch in toc:
            n = int(ch["ordernum"])
            part = load_json(os.path.join(partsdir, f"{n:04d}.json"), {})
            if part:
                parts[n] = part
        meta = load_json(full_toc_path, {})
        decoded = load_json(os.path.join(workdir, "decoded.json"), {})
        if not args.no_decode:
            # Decode every cached part, not only the selected range, so a
            # limited test does not throw away work from an earlier run.
            all_parts = {}
            for fn in sorted(os.listdir(partsdir)):
                if fn.endswith(".json"):
                    part = load_json(os.path.join(partsdir, fn), {})
                    if part:
                        all_parts[int(part["ordernum"])] = part
            decoder_path = os.path.join(workdir, "decoder.js")
            if not os.path.exists(decoder_path):
                js = fetch_html(session, args.base + "/public/js/get20260103.js?v=20260103")
                with open(decoder_path, "w", encoding="utf-8") as f:
                    f.write(js)
                log(f"Saved decoder: {decoder_path} ({len(js)} bytes)")
            decoded = decode_parts(workdir, all_parts, args.node, decoder_path)
        meta["chapters"] = [
            {**c, "title": parts.get(int(c["ordernum"]), {}).get("title", c["title"])}
            for c in meta["chapters"]
        ]
        write_json(full_toc_path, meta)
        toc = full_toc if args.to_ch is None and args.limit is None and args.from_ch == 1 else toc

    written, total_chars, problems = build_raw(
        workdir, toc, parts, decoded, allow_partial=args.allow_partial or args.no_decode)
    log(f"Raw: {written}/{len(toc)} chapters, {total_chars:,} chars")
    if problems:
        log(f"Problems: {len(problems)}: {problems[:10]}")
    if any(p.startswith("incomplete") for p in problems):
        # An EPUB without them would give every later chapter the wrong number.
        raise SystemExit("some chapters are incomplete, no EPUB written: run again to "
                         "retry them, or pass --allow-partial")

    if args.no_epub:
        return
    epub_path, count = build_book(workdir, title, author, toc)
    log(f"EPUB: {epub_path} ({count} chapters)")


if __name__ == "__main__":
    main()
