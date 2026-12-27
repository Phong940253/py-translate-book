"""Crawl raw Chinese chapters of a book from xszj.org (小说之家).

xszj re-hosts finished fanqie/qidian books as plain UTF-8 HTML (no JS
challenge, no font obfuscation), e.g. book 336003 ==
好烦啊，高冷校花天天倒追我 (89 chapters, 完本).

Verified endpoints:
- TOC:   GET https://xszj.org/b/{bid}/cs/1 -> chapter list in the page's
         reading order (200 per page; pagination /cs/1..N, page past the end
         is 404), links /b/{bid}/c/{chapter_id}.
- Meta:  GET https://xszj.org/b/{bid} -> h1 title + author link /z/...
- Page:  GET /b/{bid}/c/{chapter_id} ; a chapter may be split across
         several screens, the "下一页" link points at ?page={N}.
- Body:  div#booktxt > p (clean simplified Chinese, site prefixes
         paragraphs with ideographic spaces).
"""

import html as html_mod
import re
import time
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from crawler.titles import drop_duplicate_numbering

BASE = "https://xszj.org"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)

_MAX_CHAPTER_PAGES = 20  # safety: no real chapter is longer than this

# xszj splits a long chapter across screens mid-sentence and marks the cut
# with a lone "：" paragraph. Also site furniture, not story text.
_JUNK_PARAS = {"：", ":", "本站所有小说均搜集于互联网免费分享"}

# Anti-copy watermark the site appends to random paragraphs: "M.Ι." (Latin M,
# ASCII dots, Greek iota U+0399), a fullwidth "Ｅ", a bare ASCII period, or one
# of its rotating ad tags (book 65837 uses "xＳ壹贰" and "Ｘxs一②", each glued
# to 500+ paragraph ends). Chinese text never ends a sentence with those, so
# trailing runs are safe to strip; the real word "xs弹道" is not at the end and
# keeps its "xs" because only whole trailing tags match.
_WATERMARK_RE = re.compile(r"(?:M\.Ι\.|[.Ｅ]|xＳ壹贰|Ｘxs一②)+\s*$")

# Whole paragraphs the site adds to some batches of books (287409, 重生之逆流十年):
# two "share this book" lines and the book's own URL. They are never story text.
_FURNITURE_RX = re.compile(
    r"^(?:小说之家为广大书友们提供"
    r"|如果您觉得《"
    r"|（?\s?本书网址\s*[：:]"
    r"|本书网址\s*[：:])"
)
# "(本章完)" closes the body, sometimes glued to the last sentence.
_END_MARK_RX = re.compile(r"\s*[（(]本章完[）)]\s*$")

# a paragraph that ends a sentence (used to decide whether a screen boundary
# is a mid-sentence cut that must be stitched back together)
_SENTENCE_END_RE = re.compile(r"[。！？…”〕]$")
# The catalogue writes its own sequence in front of every title ("第11章").
# Book 37677 also has chapters the author numbered himself, in Chinese numerals
# ("第十一章 磨了一中午的剑身"), so the dd reads "第11章 第十一章 磨了一中午的
# 剑身" and keeping both puts the numbering into the EPUB twice.
_SEQ_PREFIX_RE = re.compile(r"^第\s*[0-9０-９]+\s*[章回节]\s+")


def _norm(s):
    return re.sub(r"\s+", "", s)


def new_session():
    s = requests.Session()
    s.headers.update(
        {
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "zh-CN,zh;q=0.9",
        }
    )
    return s


def get(session, url, timeout=20):
    r = session.get(url, timeout=timeout)
    r.encoding = "utf-8"
    r.raise_for_status()
    return r


def parse_toc_html(html, bid):
    """Return chapter list [{ordernum,title,url}] in the page's document order.

    Document order is the reading order the site itself shows: chapter ids do
    NOT always ascend with it (e.g. book 383110 inserts later-written chapters
    out of id order, and sorting by id would shuffle 344 of 911 entries).
    """
    soup = BeautifulSoup(html, "html.parser")
    seen = set()
    chapters = []
    for a in soup.find_all("a", href=True):
        m = re.match(rf"^/b/{re.escape(str(bid))}/c/(\d+)$", a["href"])
        if not m:
            continue
        cid = m.group(1)
        if cid in seen:
            continue
        seen.add(cid)
        dd = a.find("dd")
        title = dd.get_text(strip=True) if dd else a.get_text(strip=True)
        # dd is "第N章 {title}" — drop the site's own sequence prefix only when
        # the real title already carries a "第xx章" of its own.
        title = drop_duplicate_numbering(title)
        chapters.append({"title": title, "url": f"{BASE}/b/{bid}/c/{cid}"})
    for i, ch in enumerate(chapters, start=1):
        ch["ordernum"] = str(i)  # per-page; fetch_toc renumbers across pages
    return chapters


def parse_meta_html(html, bid):
    """Return (book_title, author) from the book page."""
    soup = BeautifulSoup(html, "html.parser")
    h1 = soup.find("h1")
    book_title = h1.get_text(strip=True) if h1 else f"book-{bid}"
    author = ""
    # preferred: the author link inside #info; some book pages (e.g. 383110)
    # have no #info block, so fall back to the first /z/ author link on the page.
    info = soup.find(id="info")
    a = info.find("a", href=re.compile(r"^/z/")) if info else None
    if a is None:
        a = soup.find("a", href=re.compile(r"^/z/"))
    if a is not None:
        author = a.get_text(strip=True)
    return book_title, author


def _own_text(p):
    """Text held by ``p`` itself, excluding ``<p>``/``<div>`` nested inside it.

    Some chapter pages leave the *first* ``<p>`` unterminated, and
    html.parser does not auto-close ``<p>``, so the whole chapter ends up
    nested inside that one tag.  ``p.get_text()`` on such a wrapper returns
    the entire chapter as one blob, which used to be written as a duplicate
    leading paragraph on top of the correctly split ones.
    """
    parts = []
    for child in p.children:
        if getattr(child, "name", None) in ("p", "div"):
            break
        parts.append(child.get_text() if hasattr(child, "get_text") else str(child))
    return "".join(parts).strip()


def parse_chapter_page(html):
    """Return ``(paras, next_url, cut)`` for one screen of a chapter.

    ``cut`` is True when the screen ends with the lone "：" marker — the
    site truncated a sentence here and the next screen continues it.
    """
    soup = BeautifulSoup(html, "html.parser")
    body = soup.find(id="booktxt") or soup.find(id="content")
    paras = []
    cut = False
    if body is not None:
        for p in body.find_all("p"):
            # own text only: a wrapper <p> must not repeat the nested ones
            text = _own_text(p)
            if not text:
                continue
            if text == "：" or text == ":":
                cut = True      # page-boundary marker, not story text
                continue
            text = _WATERMARK_RE.sub("", text).strip()  # anti-copy junk
            text = _END_MARK_RX.sub("", text).strip()
            if not text or text in _JUNK_PARAS or _FURNITURE_RX.match(text):
                continue
            paras.append(text)
    nxt = None
    for a in soup.find_all("a", href=True):
        if a.get_text(strip=True) == "下一页" and a["href"].startswith("/"):
            nxt = a["href"]
            break
    return paras, nxt, cut


def chapter_title_from_html(html):
    """Return the clean chapter title from <title> ("第01章 xxx-书名...").

    The tag reads "{chapter title}-{book title}第{N}章({x}/{y})-小说之家";
    a title may hold dashes itself, so the cut is at the last one before the
    site's own page marker.
    """
    m = re.search(r"<title>([^<]+)</title>", html)
    if not m:
        return ""
    text = html_mod.unescape(m.group(1)).strip()
    full = re.match(r"(.*)-.*?第\s*\d+\s*章\s*[(（]\d+/\d+[)）]", text, re.S)
    if full:
        return full.group(1).strip()
    text = re.sub(r"-小说之家$", "", text)
    return text.rsplit("-", 1)[0].strip()


def fetch_toc(session, bid):
    """Return (book_title, author, chapters).

    The catalogue is split across /cs/1..N (200 chapters per page); follow the
    pagination links and merge in page order.  A page past the end is a 404.
    """
    r = get(session, f"{BASE}/b/{bid}/cs/1")
    chapters = parse_toc_html(r.text, bid)
    if not chapters:
        raise RuntimeError(f"no chapters parsed for book {bid}")
    pages = sorted(
        {int(m) for m in re.findall(rf"/b/{re.escape(str(bid))}/cs/(\d+)", r.text)}
    )
    for page in range(2, max(pages or [1]) + 1):
        time.sleep(0.4)
        r = get(session, f"{BASE}/b/{bid}/cs/{page}")
        more = parse_toc_html(r.text, bid)
        if not more:
            break  # safety: page exists but lists nothing
        chapters.extend(more)
    seen = set()
    merged = []
    for ch in chapters:
        if ch["url"] in seen:
            continue
        seen.add(ch["url"])
        merged.append(ch)
    for i, ch in enumerate(merged, start=1):
        ch["ordernum"] = str(i)
    info = get(session, f"{BASE}/b/{bid}")
    book_title, author = parse_meta_html(info.text, bid)
    return book_title, author, merged


def _fetch_chapter_once(session, url, timeout=20):
    """Return (page_title, paragraphs). Follows ?page=N screens."""
    r = get(session, url, timeout=timeout)
    title = chapter_title_from_html(r.text)
    page_paras, nxt, cut = parse_chapter_page(r.text)
    paras = list(page_paras)
    visited = {url}
    pages = 1
    while nxt and pages < _MAX_CHAPTER_PAGES:
        next_url = urljoin(BASE, nxt)
        if next_url in visited:
            break
        visited.add(next_url)
        time.sleep(0.4)  # be gentle with the extra screens
        r = get(session, next_url, timeout=timeout)
        page_paras, nxt, next_cut = parse_chapter_page(r.text)
        # The site splits mid-sentence and marks the cut with a lone "：";
        # stitch the two halves back into one paragraph.
        if cut and paras and page_paras and not _SENTENCE_END_RE.search(paras[-1]):
            paras[-1] = paras[-1] + page_paras[0]
            page_paras = page_paras[1:]
        paras.extend(page_paras)
        cut = next_cut
        pages += 1
    if not paras:
        raise RuntimeError(f"empty chapter body: {url}")
    return title, paras


# Qidian anti-piracy placeholder served by xszj for some chapters
# ("我是一个失败者，几乎不怎么注意阳光灿烂...").
_DECOY_RE = re.compile(r"我是一个失败者，几乎不怎么注意阳光灿烂")


def fetch_chapter(session, url, timeout=20, attempts=3):
    """Like _fetch_chapter_once, but retries when the site serves the
    anti-piracy decoy placeholder instead of the real chapter text."""
    for i in range(attempts):
        title, paras = _fetch_chapter_once(session, url, timeout=timeout)
        if not any(_DECOY_RE.search(p) for p in paras):
            return title, paras
        if i < attempts - 1:
            time.sleep(3 * (i + 1))  # back off: 3s, 6s
    raise RuntimeError(f"decoy placeholder content: {url}")
