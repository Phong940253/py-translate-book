"""Crawl raw Chinese chapters of a book from deqixss (得奇小说网).

Why another source: ixdzs8 sometimes returns a chapter's paragraphs in the
wrong order (see ``docs/crawl-source-repair.md``), and the mirrors that fix
that are not always reachable. deqixss serves finished 起点 books as plain
pages in reading order, split one chapter per page, with no font obfuscation
and no browser challenge — only the chapter body sits behind the site's own
XHR token dance, which this module reproduces.

Verified endpoints (book 47 = 重燃青葱时代, 962 chapters + author notes):
- Book page: GET https://www.deqixss.com/books/{aid}/   (utf-8)
    ``h1.booktitle``                                  -> title
    ``meta[property="og:novel:author"]``              -> author
    ``div#list-chapterAll a[href="/books/{aid}/{cid}.html"]`` -> TOC, reading
    order (the page also shows a "latest chapters" block above it; that one is
    a short excerpt of the tail and must not be used as the TOC)
- Chapter:  GET /books/{aid}/{cid}.html  (the body is injected by JS, so the
    page is only fetched for the cookie), then
    ``/scripts/chapter.js.php?aid=&cid=&referrer=`` -> ``chapterToken``,
    ``timestamp``, ``nonce``, then
    ``/modules/article/ajax2.php?...`` as XHR -> ``json["data"]["content"]``
    with paragraphs separated by ``<br /><br />`` and the chapter heading as
    the first one. The host resets connections if asked too fast, so every
    request is retried here and the caller keeps a delay between chapters.
"""

from __future__ import annotations

import http.cookiejar
import html as html_mod
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36"
)
BASE = "https://www.deqixss.com"

# Furniture the site (or the author's boilerplate) repeats at a chapter's end.
_JUNK_PARAS = {"(本章完)", "本章完", "（还有耶）", "(还有耶)"}
# Ad lines the mirror injects between real paragraphs. They are whole
# paragraphs of their own, and every shape carries one of these markers; real
# dialogue never does (a genuine "？？？" is full width, the ads use ASCII "?").
_AD_RX = re.compile(
    r"(?:\?{3,}"
    r"|\u22a5"  # an ad line glued together with ⊥ ("最⊥新⊥小⊥说…")
    r"|^(?:（请记住|记住我们网|本书首发|无错版本在读|本小说最新章节在首发"
    r"|【记住全网最快小说站|【写到这里我希望读者记一下)"
    r"|^[?？0-9\s]{0,8}提供最快"
    r")"
)
_CJK_RX = re.compile(r"[\u3400-\u9fff]")
_TITLE_RX = re.compile(r"^\s*第\s*[0-9０-９]+\s*章")
_END_RX = re.compile(r"^[（(]?本章完[）)]?$")
_TOKEN_RX = re.compile(r"chapterToken = '([^']+)'")
_STAMP_RX = re.compile(r"timestamp = (\d+)")
_NONCE_RX = re.compile(r"nonce = '([^']+)'")

# The mirror re-spells a few characters to make its copy look unique: 幺 for
# 么 (17 700 times in one book), 擡 for 抬, 麽 for 么, 著 for the particle 着.
# Left alone they reach the model as wrong words — 幺 reads "yāo", so 怎幺样
# is not 怎么样. A second source of the same chapter differs *only* in this, so
# normalising here is rewriting the mirror's copy, not guessing at the text.
_MO_RX = re.compile(r"([怎什这那多要])幺")
# 著 for the particle 着 survives inside the real 著 words (名著, 显著, 原著,
# 巨著, 土著, 专著, 译著, 著作, 著称, 著述, 编著者); a Chinese sentence has no
# word boundary to tell "合著他" from "著作".
_ZHE_RX = re.compile(r"(?<![名显原巨土专译论遗拙昭卓])著(?![作名称述者])")


def normalize_text(text: str) -> str:
    """Undo the mirror's character substitutions."""
    text = text.replace("擡", "抬").replace("麽", "么")
    text = _MO_RX.sub(r"\1么", text)
    return _ZHE_RX.sub("着", text)


def clean_block(chunk: str) -> str:
    """One ``<br /><br />`` block as text; ``""`` when it is an ad or noise."""
    text = html_mod.unescape(re.sub(r"<[^>]+>", "", chunk))
    text = text.replace("\u3000", " ").replace("\xa0", " ").strip()
    if not text or _AD_RX.search(text):
        return ""
    # anti-copy noise and stray ASCII art (".??m", ">"): a Chinese novel's
    # paragraphs that hold no character at all carry no story text
    if not _CJK_RX.search(text) and len(text) <= 20:
        return ""
    return normalize_text(text)


def _paragraphs(fragment: str) -> list[str]:
    """One paragraph per ``<br /><br />`` block, entities decoded, junk gone.

    Stops at the first ``(本章完)``: a page occasionally carries a second
    chapter after it, and that text belongs to the next TOC entry, which has a
    page of its own.
    """
    out: list[str] = []
    for chunk in re.split(r"<br\s*/?>\s*<br\s*/?>", fragment or ""):
        text = clean_block(chunk)
        if _END_RX.match(text):
            break
        if text and text not in _JUNK_PARAS:
            out.append(text)
    return out


def parse_chapter(fragment: str) -> tuple[str, list[str]]:
    """``(heading, paragraphs)`` for one chapter page.

    The heading is the first block; the body stops at the first ``(本章完)``
    (see :func:`_paragraphs`).
    """
    paras = _paragraphs(fragment)
    if not paras:
        raise RuntimeError("empty chapter body")
    title = paras[0] if _TITLE_RX.match(paras[0]) or len(paras[0]) <= 40 else ""
    body = paras[1:] if title else paras
    if not body:
        raise RuntimeError("empty chapter body")
    return title, body


def parse_toc(html_text: str, aid: str) -> tuple[str, str, list[dict]]:
    """``(title, author, chapters)`` from a deqixss book page."""
    title_m = re.search(r'<h1[^>]*class="booktitle"[^>]*>(.*?)</h1>', html_text, re.S)
    title = html_mod.unescape(_text(title_m.group(1))) if title_m else ""
    author_m = re.search(
        r'<meta[^>]*property="og:novel:author"[^>]*content="([^"]*)"', html_text
    )
    author = html_mod.unescape(author_m.group(1)) if author_m else ""
    box_m = re.search(
        r'id="list-chapterAll"(.*?)(?:<div[^>]*id="|</body>)', html_text, re.S
    )
    if not box_m:
        raise RuntimeError("no div#list-chapterAll on book page")
    chapters: list[dict] = []
    seen: set[str] = set()
    link_rx = re.compile(
        r'href="(?:' + re.escape(BASE) + r')?/books/' + re.escape(aid)
        + r'/(\d+)\.html"[^>]*>(.*?)</a>',
        re.S,
    )
    for m in link_rx.finditer(box_m.group(1)):
        cid = m.group(1)
        if cid in seen:
            continue
        seen.add(cid)
        chapters.append(
            {
                "ordernum": str(len(chapters) + 1),
                "title": normalize_text(html_mod.unescape(_text(m.group(2)))),
                "url": f"{BASE}/books/{aid}/{cid}.html",
            }
        )
    if not chapters:
        raise RuntimeError("empty table of contents")
    return title, author, chapters


def _text(fragment: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", fragment)).strip()


class Session:
    """A cookie-carrying opener with retries, used for one book."""

    def __init__(self) -> None:
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar)
        )

    def get(self, url: str, referer: str | None = None, xhr: bool = False) -> bytes:
        headers = {"User-Agent": UA}
        if xhr:
            headers["X-Requested-With"] = "XMLHttpRequest"
            headers["Origin"] = BASE
        if referer:
            headers["Referer"] = referer
        req = urllib.request.Request(url, headers=headers)
        with self.opener.open(req, timeout=40) as resp:
            return resp.read()

    def _with_retry(self, call, what: str) -> str:
        last: Exception | None = None
        for attempt in range(5):
            try:
                return call()
            except (RuntimeError, urllib.error.URLError, OSError) as exc:
                last = exc
                time.sleep(1.5 * (attempt + 1))
        raise RuntimeError(f"{what}: {last}")

    def chapter(self, aid: str, cid: str) -> str:
        """The raw ``<br /><br />`` body of one chapter."""
        page = f"{BASE}/books/{aid}/{cid}.html"

        def call() -> str:
            self.get(page)
            js_url = (
                f"{BASE}/scripts/chapter.js.php?aid={aid}&cid={cid}"
                f"&referrer={urllib.parse.quote(page, safe=':')}"
            )
            js = self.get(js_url, referer=page).decode("utf-8", "replace")
            token, stamp, nonce = (
                _TOKEN_RX.search(js),
                _STAMP_RX.search(js),
                _NONCE_RX.search(js),
            )
            if not (token and stamp and nonce):
                raise RuntimeError(f"no token for cid={cid}: {js[:120]}")
            api = f"{BASE}/modules/article/ajax2.php?" + urllib.parse.urlencode(
                {
                    "aid": aid,
                    "cid": cid,
                    "token": token.group(1),
                    "timestamp": stamp.group(1),
                    "nonce": nonce.group(1),
                }
            )
            payload = json.loads(self.get(api, referer=page, xhr=True).decode("utf-8"))
            if payload.get("status") != 1:
                raise RuntimeError(f"cid={cid}: {payload.get('message')}")
            return payload["data"]["content"]

        return self._with_retry(call, f"chapter cid={cid}")

    def close(self) -> None:
        self.jar.clear()


def new_session() -> Session:
    return Session()


def fetch_toc(session: Session, bid: str) -> tuple[str, str, list[dict]]:
    """Return ``(book_title, author, chapters)`` for book id ``bid``."""
    url = f"{BASE}/books/{bid}/"
    html_text = session._with_retry(  # noqa: SLF001 - one object, one opener
        lambda: session.get(url).decode("utf-8", "replace"), f"toc {url}"
    )
    return parse_toc(html_text, str(bid))


def fetch_chapter(session: Session, url: str) -> tuple[str, list[str]]:
    """Return ``(page_title, paragraphs)`` for one chapter url."""
    parts = urllib.parse.urlparse(url).path.strip("/").split("/")  # books/{aid}/{cid}.html
    if len(parts) < 3:
        raise RuntimeError(f"not a chapter url: {url}")
    aid = parts[1]
    cid = parts[2].removesuffix(".html")
    return parse_chapter(session.chapter(aid, cid))
