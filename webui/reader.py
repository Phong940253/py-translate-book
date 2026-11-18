"""EPUB reader backend: lazy book/chapter loading, sanitized XHTML for the
reader iframe, and the local TTS engine.

Serves the ``/read`` page:

* ``load_book`` reads only ``container.xml`` + the OPF plus a cheap regex scan
  per spine document (title, emptiness, character count) — a 1000-chapter book
  opens in ~0.15 s instead of parsing every document up front. Chapter XHTML is
  parsed on demand (nh3 → BeautifulSoup) and cached (LRU).
* ``BookDoc.doc_html`` returns a self-contained document for the chapter:
  URLs rewritten to ``/api/reader/res`` / ``/api/reader/doc``, dangerous markup
  removed by nh3 (html5ever semantics → the browser builds the same DOM), a
  strict CSP and an injected style sheet. The client loads it in a sandboxed
  same-origin iframe and keeps DOM access for highlighting and CFI positions.
* ``TTSEngine`` wraps VieNeu-TTS (local, CPU/ONNX). It is loaded lazily in a
  background thread so the first page load never blocks, and synthesis is
  serialized behind a lock (one request at a time; the reader prefetches the
  next paragraph while the current one plays).
"""

import concurrent.futures
import hashlib
import io
import json
import logging
import os
import queue
import re
import sqlite3
import struct
import tempfile
import threading
import time
import urllib.parse
import warnings
import wave
import zipfile
from collections import OrderedDict
from html import unescape as html_unescape

import nh3
from bs4 import BeautifulSoup, Tag
from bs4 import XMLParsedAsHTMLWarning

from webui.books import is_translation_output

# The NCX/XHTML navigation files are XML; html.parser handles them fine (we only
# read structure) but warns loudly. lxml itself is available for the OPF.
warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)

# Items the reader treats as "blocks": they get their own element in the DOM,
# can be clicked/jumped to, and are spoken as one TTS unit.
_BLOCK_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6", "p", "blockquote", "pre", "li"}
# nh3 flattens <head> into the top level, so head-ish tags must be skipped
# explicitly or the chapter <title> shows up as a readable paragraph.
_SKIP_TAGS = {"script", "style", "noscript", "nav", "head", "title", "meta", "link"}
_IMG_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".bmp")

# Cache: at most a few books parsed at once (a novel is a few MB of text).
_CACHE: dict = {}
_CACHE_LOCK = threading.Lock()
_CACHE_MAX = 4
# Parsed chapters kept per book (items + rendered HTML).
_CH_CACHE_MAX = 8
# A chapter that still reads as Chinese/Japanese was never translated: the
# TTS cache must not spend minutes synthesizing source-language audio. The check
# runs per chapter *while* the job renders, never up front: a translation job
# writes its output EPUB chapter by chapter, so a range requested now may be
# translated by the time the pre-render reaches it.
_CJK_CHAR_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")


def checkpoint_info(path: str):
    """``<book>.checkpoint.json`` as ``{last_completed, completed, to_chapter}``.

    The translation job writes it next to its output file, once per finished
    chapter, so it doubles as the progress signal a waiting pre-render polls.
    Returns None when there is no (readable) checkpoint.
    """
    if not path:
        return None
    try:
        with open(f"{path}.checkpoint.json", "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    if not isinstance(data, dict):
        return None

    def _int(key):
        try:
            return int(data.get(key) or 0)
        except (TypeError, ValueError):
            return 0

    return {
        "last_completed": _int("last_completed_chapter"),
        "completed": bool(data.get("completed")),
        "to_chapter": _int("to_chapter"),
    }


def looks_untranslated(text: str) -> bool:
    """True when ``text`` is still (mostly) CJK prose, i.e. not translated.

    Vietnamese text may keep a few CJK characters (names, signs), so anything
    under 2% is treated as translated. Empty/whitespace text counts as
    translated — there is nothing to read aloud either way.
    """
    body = (text or "").strip()
    if not body:
        return False
    cjk = len(_CJK_CHAR_RE.findall(body))
    return cjk > max(2, len(body) * 0.02)


# Plain chapter texts kept per book for search (a whole novel fits easily).
_PLAIN_MAX = 4096

# Endpoints the sanitizer rewrites in-chapter URLs to. Must match app.py.
_RES_URL = "/api/reader/res"
_DOC_URL = "/api/reader/doc"

# Served inside the chapter page AND as a response header: the iframe runs
# sandboxed without allow-scripts, this blocks external requests on top of that.
CHAPTER_CSP = (
    "default-src 'none'; img-src 'self' data: blob:; font-src 'self' data:; "
    "style-src 'self' 'unsafe-inline'; script-src 'none'; connect-src 'none'; "
    "media-src 'self' blob:; object-src 'none'; frame-src 'none'; "
    "form-action 'none'; base-uri 'none'"
)

# nh3 allowlist. Anything missing is unwrapped (text kept) except
# clean_content_tags below, whose *content* is dropped as well.
_ALLOWED_TAGS = {
    # document (re-wrapped by us after sanitizing)
    "html", "head", "body", "title", "style", "link",
    # text
    "h1", "h2", "h3", "h4", "h5", "h6", "p", "div", "span", "br", "hr",
    "blockquote", "pre", "code", "kbd", "samp", "var", "cite", "q", "dfn",
    "abbr", "b", "i", "u", "s", "strong", "em", "small", "mark", "sub", "sup",
    # lists
    "ul", "ol", "li", "dl", "dt", "dd",
    # tables
    "table", "caption", "colgroup", "col", "thead", "tbody", "tfoot", "tr",
    "td", "th",
    # links / media
    "a", "img", "picture", "source", "audio", "video", "track",
    # sections
    "article", "aside", "section", "header", "footer", "main", "nav",
    "details", "summary", "figure", "figcaption",
    # ruby
    "ruby", "rt", "rp", "rtc",
    # mathml (subset)
    "math", "mi", "mn", "mo", "ms", "mtext", "mfrac", "msqrt", "mroot",
    "msub", "msup", "msubsup", "munder", "mover", "mtable", "mtr", "mtd",
    "mstyle", "mspace", "mphantom", "menclose", "maction", "annotation",
    "annotation-xml",
    # svg (subset — case is restored by the browser's foreign-content rules)
    "svg", "g", "path", "rect", "circle", "ellipse", "line", "polyline",
    "polygon", "defs", "use", "symbol", "marker", "lineargradient",
    "radialgradient", "stop", "clippath", "mask", "pattern", "text", "tspan",
    "foreignobject", "switch", "desc", "view",
}
_ALLOWED_ATTRS = frozenset({
    "class", "id", "style", "title", "lang", "xml:lang", "dir", "role",
    "href", "src", "srcset", "alt", "width", "height", "loading", "decoding",
    "colspan", "rowspan", "span", "start", "type", "rel", "media", "sizes",
    "charset", "xmlns", "xlink:href", "viewbox", "preserveaspectratio", "fill",
    "stroke", "stroke-width", "transform", "d", "opacity", "points", "cx",
    "cy", "r", "rx", "ry", "x", "y", "x1", "y1", "x2", "y2", "offset",
    "stop-color", "stop-opacity", "text-anchor", "font-size", "font-family",
    "aria-label", "aria-hidden", "open", "datetime", "cite", "abbr",
    "controls", "loop", "muted", "preload", "value", "label", "headers",
    "scope", "align", "valign", "bgcolor", "border", "summary",
})
_URL_ATTRS = {"href", "src", "poster", "xlink:href"}
_DROPPED_ATTRS = {
    "srcdoc", "formaction", "action", "ping", "http-equiv", "integrity",
    "crossorigin", "onclickvalue",
}
_CSS_URL_RX = re.compile(r"""url\(\s*(['"]?)([^'")]+)\1\s*\)""", re.IGNORECASE)
_CSS_IMPORT_RX = re.compile(r"""@import\s+(['"])([^'"]+)\1""", re.IGNORECASE)

_MIME = {
    ".css": "text/css",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".bmp": "image/bmp",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
}

# Cheap per-document scan (regex, no DOM): title / emptiness / char count.
_H_RX = re.compile(r"<h[1-4][^>]*>(.*?)</h[1-4]>", re.IGNORECASE | re.DOTALL)
_TITLE_RX = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_TAG_RX = re.compile(r"<[^>]+>")
_NAV_OPEN_RX = re.compile(r"<nav\b([^>]*)>", re.IGNORECASE)
_TYPE_RX = re.compile(r"""(?:epub:)?type\s*=\s*["']([^"']*)["']""", re.IGNORECASE)
_SCHEME_RX = re.compile(r"^([A-Za-z][A-Za-z0-9+.\-]*):")
_SCRIPT_STYLE_RX = re.compile(
    r"<(script|style)\b[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL
)


def _collapse(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        try:
            return data.decode("gb18030")
        except UnicodeDecodeError:
            return data.decode("utf-8", "replace")


def _quick_scan(text: str):
    """Classify a spine document without building a DOM.

    Returns ``(kind, title, chars)`` where kind is ``"nav"`` (the table of
    contents page), ``"empty"`` (nothing readable) or ``"doc"``.
    Mirrors the old ``_is_nav_doc`` + "no items" checks so chapter numbering
    stays identical to the previous full-parse implementation.
    """
    m = _NAV_OPEN_RX.search(text)
    if m:
        tm = _TYPE_RX.search(m.group(1))
        kind = tm.group(1).lower() if tm else ""
        if (not kind) or ("toc" in kind) or ("landmarks" in kind) or (
            "page-list" in kind
        ):
            return "nav", None, 0

    stripped = _TAG_RX.sub(" ", text)
    has_text = bool(stripped.strip())
    low = text.lower()
    has_media = ("<img" in low) or ("<image" in low) or ("<svg" in low)
    if not (has_text or has_media):
        return "empty", None, 0

    title = None
    m = _H_RX.search(text) or _TITLE_RX.search(text)
    if m:
        title = _collapse(html_unescape(_TAG_RX.sub(" ", m.group(1))))
        if not title:
            title = None
    return "doc", title, len(_collapse(stripped))


def _plain_of(text: str) -> str:
    """Visible text of a chapter document for search: tags out, ws collapsed."""
    text = _SCRIPT_STYLE_RX.sub(" ", text)
    return _collapse(html_unescape(_TAG_RX.sub(" ", text)))


def _normalize_ref(base_dir: str, href: str):
    """Resolve ``href`` against ``base_dir`` → ``(zip_path, fragment)``.

    Returns ``("", "")`` for empty or scheme-qualified (external) hrefs.
    """
    href = (href or "").strip()
    if not href:
        return "", ""
    if _SCHEME_RX.match(href):
        return "", ""
    if href.startswith("#"):
        return "", href[1:]
    file_part, _, frag = href.partition("#")
    file_part = file_part.split("?", 1)[0]
    if not file_part:
        return "", frag
    joined = urllib.parse.urljoin(
        "http://b/" + base_dir.strip("/") + "/", file_part
    )
    path = urllib.parse.unquote(joined[len("http://b/"):])
    return path.replace("\\", "/"), frag


# --------------------------------------------------------------------------
# Sanitizing (nh3) + URL rewriting
# --------------------------------------------------------------------------


def _sanitize(text: str, book_path: str, cur_n: int, base_dir: str, n_by_zip):
    """nh3-clean a chapter and rewrite every URL to a same-origin endpoint.

    nh3 (html5ever) normalizes markup exactly like the browser will, so the
    DOM the client builds from this output matches what we extracted.
    """
    book_q = urllib.parse.quote(book_path, safe="")
    res_prefix = _RES_URL + "?path=" + book_q + "&ref="
    doc_prefix = _DOC_URL + "?path=" + book_q + "&n="

    def rewrite(tag, name, value):
        n = name.lower()
        if n.startswith("on") or n in _DROPPED_ATTRS:
            return None
        if n == "srcset":
            return _rewrite_srcset(value)
        if n in _URL_ATTRS:
            return _rewrite_url(tag, value)
        return value

    def _rewrite_url(tag, value):
        v = (value or "").strip()
        if not v:
            return None
        low = v.lower()
        if v.startswith("#"):
            return v  # same-document reference (footnotes, svg use ids)
        sm = _SCHEME_RX.match(v)
        if sm:
            scheme = sm.group(1).lower()
            if scheme in ("http", "https", "mailto"):
                return v  # external: the client intercepts <a>, CSP blocks the rest
            if scheme == "data":
                if low.startswith("data:image/") and tag in (
                    "img", "image", "source", "video", "audio"
                ):
                    return v
                return None
            return None  # javascript:, vbscript:, file:, ...
        ref, frag = _normalize_ref(base_dir, v)
        if not ref:
            return ("#" + frag) if frag else None
        if tag == "a":
            cn = (n_by_zip or {}).get(ref)
            if cn is None:
                return None  # non-spine target: dead link instead of raw XHTML
            if cn == cur_n:
                return "#" + frag
            return doc_prefix + str(cn) + (("#" + frag) if frag else "")
        return res_prefix + urllib.parse.quote(ref, safe="/")

    def _rewrite_srcset(value):
        if "data:" in value:
            return value  # data URLs contain commas; leave them alone
        out = []
        for cand in re.split(r"\s*,\s*", value.strip()):
            if not cand:
                continue
            parts = cand.split(None, 1)
            url = _rewrite_url("img", parts[0])
            if url is None:
                continue
            out.append(url + ((" " + parts[1]) if len(parts) > 1 else ""))
        return ", ".join(out) or None

    return nh3.clean(
        text,
        tags=_ALLOWED_TAGS,
        attributes={t: _ALLOWED_ATTRS for t in _ALLOWED_TAGS},
        attribute_filter=rewrite,
        generic_attribute_prefixes={"epub:", "data-", "aria-"},
        url_schemes={"http", "https", "mailto", "data"},
        strip_comments=True,
        link_rel=None,
        clean_content_tags={
            "script", "noscript", "iframe", "frame", "frameset", "object",
            "embed", "applet",
        },
    )


# In-page stylesheet: themes/appearance are driven by CSS variables the parent
# sets on <html> of the iframe document; pagination toggles html.pg.
_INJECT_CSS = """
:root{--rd-fg:#1b1e22;--rd-bg:#fff;--rd-size:18px;--rd-lh:1.75;
--rd-fam:Cambria,'Times New Roman',serif;--rd-w:760px;--rd-ls:0px;
--rd-padx:16px;--rd-pad-y:24px;--rd-align:left;--rd-ow:normal;
--rd-pgw:640px;--rd-pggap:32px}
*{box-sizing:border-box}
html,body{margin:0;padding:0;background:var(--rd-bg);color:var(--rd-fg)}
body{font-family:var(--rd-fam);font-size:var(--rd-size);line-height:var(--rd-lh);
letter-spacing:var(--rd-ls);text-align:var(--rd-align);overflow-wrap:var(--rd-ow);
-webkit-text-size-adjust:100%}
.rd-content{max-width:var(--rd-w);margin:0 auto;padding:20px var(--rd-padx) 72px}
.rd-content>:first-child{margin-top:0}
h1,h2,h3,h4,h5,h6{line-height:1.3;margin:1.1em 0 .6em}
p{margin:0 0 .8em}
img,picture{max-width:100%;height:auto}
table{max-width:100%;border-collapse:collapse}
pre{overflow-x:auto;white-space:pre-wrap}
a{color:inherit}
/* paragraph affordance + card-style highlight (matches the pre-P1 reader:
   padding, rounded corners, left border; hover only on selectable blocks) */
.rd-content :is(p,h1,h2,h3,h4,h5,h6,blockquote,pre,li){border-radius:5px;
  transition:background .12s ease}
.rd-content :is(p,h1,h2,h3,h4,h5,h6,blockquote,pre,li):not(.rd-cur):not(.rd-speaking):hover{
  background:rgb(127 127 127 / .10)}
.rd-cur{padding:4px 8px;margin-left:-8px;margin-right:-8px;
  background:rgb(127 127 127 / .18);box-shadow:inset 3px 0 0 currentColor;
  border-radius:5px}
.rd-speaking{padding:4px 8px;margin-left:-8px;margin-right:-8px;
  background:rgb(127 145 255 / .20);box-shadow:inset 3px 0 0 #6f8cff;
  border-radius:5px}
.rd-fnmark{background:rgb(255 200 80 / .35);border-radius:3px}
/* search hits (transient) + saved annotation highlights */
.rd-qhit{background:rgb(255 196 64 / .50);border-radius:3px;
  box-shadow:0 0 0 1px rgb(255 170 40 / .45)}
.rd-qhit.rd-qcur{background:rgb(255 160 40 / .75);
  box-shadow:0 0 0 2px rgb(255 140 20)}
/* current TTS sentence — follows the playhead during read-aloud */
.rd-sent{background:rgb(111 140 255 / .38);border-radius:3px;
  box-shadow:0 0 0 1px rgb(111 140 255 / .45)}
.rd-hl{border-radius:3px;padding:1px 0;box-decoration-break:clone;
  -webkit-box-decoration-break:clone}
.rd-hl-yellow{background:rgb(255 214 91 / .55)}
.rd-hl-green{background:rgb(120 220 140 / .45)}
.rd-hl-blue{background:rgb(110 180 255 / .45)}
.rd-hl-pink{background:rgb(255 140 200 / .45)}
.rd-content .rd-hl[data-ann]{cursor:pointer}
html.rd-force body,html.rd-force body *:not(svg):not(svg *):not(img){
  font-family:var(--rd-fam) !important}
html.pg{overflow:hidden;height:100%}
html.pg body{height:100vh;overflow-x:auto;overflow-y:hidden;scrollbar-width:none}
html.pg body::-webkit-scrollbar{display:none}
html.pg .rd-content{max-width:none;height:100vh;padding:var(--rd-pad-y) var(--rd-padx);
column-width:var(--rd-pgw);column-gap:var(--rd-pggap);column-fill:auto}
html.pg .rd-content img{max-height:calc(100vh - 2 * var(--rd-pad-y));object-fit:contain}
"""

_SKELETON = (
    '<!DOCTYPE html><html><head><meta charset="utf-8">'
    '<meta name="viewport" content="width=device-width, initial-scale=1">'
    "</head><body></body></html>"
)

# Content language of a translation output. Translation jobs write the target
# text but keep the source OPF metadata (dc:language stays "zh"), and the
# reader used to declare that on the page — the browser then applies CJK font
# fallback and line-breaking rules to Vietnamese: every accented glyph falls
# back to another family and the text renders with gaps after each diacritic.
# Target of the pipeline: main.py --to-lang / webui job param default (VI).
TARGET_LANG = "vi"


def _content_lang(path: str, book_lang: str) -> str:
    """Language to declare on the chapter page (not in the OPF metadata)."""
    if is_translation_output(path):
        return TARGET_LANG
    return book_lang or ""


def _build_page(soup: BeautifulSoup, title: str, lang: str) -> str:
    """Wrap sanitized chapter content in the reader's own document shell."""
    doc = BeautifulSoup(_SKELETON, "html.parser")
    if lang:
        doc.html["lang"] = lang
    csp = doc.new_tag("meta")
    csp["http-equiv"] = "Content-Security-Policy"
    csp["content"] = CHAPTER_CSP
    doc.head.append(csp)
    style = doc.new_tag("style")
    style.string = _INJECT_CSS
    if title:
        t = doc.new_tag("title")
        t.string = title
        doc.head.append(t)

    # nh3 flattens html/head/body: hoist stylesheet tags, body the rest.
    for child in list(soup.contents):
        if isinstance(child, Tag) and child.name in ("style", "link"):
            doc.head.append(child)
        elif isinstance(child, Tag) and child.name == "title":
            child.decompose()  # we emit our own <title> above
        else:
            doc.body.append(child)

    # Our sheet goes last so the reader's theme/size win ties against the book.
    doc.head.append(style)

    wrap = doc.new_tag("div")
    wrap["class"] = "rd-content"
    for child in list(doc.body.contents):
        wrap.append(child)
    doc.body.append(wrap)
    doc.body["class"] = "rd-doc"
    return str(doc)


# --------------------------------------------------------------------------
# Chapter items (paragraph-level, for TTS + position mapping)
# --------------------------------------------------------------------------


def _res_ref(src: str):
    """Extract the ``ref`` from a rewritten ``/api/reader/res?...`` URL."""
    if not src or not src.startswith(_RES_URL + "?"):
        return None
    m = re.search(r"[?&]ref=([^&]+)", src)
    if not m:
        return None
    return urllib.parse.unquote(m.group(1))


def _collect_images(node, items):
    for img in node.find_all("img"):
        ref = _res_ref(img.get("src") or "")
        if ref:
            items.append({"type": "img", "src": ref})


def _extract_items(soup, base_file: str):
    """Flatten a chapter body into blocks (paragraphs + images) in document order.

    The outermost block wins (a ``blockquote``/``li`` becomes one item, its inner
    ``<p>``s are not emitted twice); images nested anywhere are always collected.
    A wrapper with no block children (``<div>line<br>line</div>``) is itself a
    paragraph, otherwise its text would be lost. ``base_file`` is kept for
    signature stability — srcs arrive already rewritten to resource URLs.
    """
    del base_file
    body = soup.body or soup
    items = []

    def has_block_descendant(node):
        for t in node.find_all(True):
            if (t.name or "").lower() in _BLOCK_TAGS:
                return True
        return False

    def walk(node):
        for child in node.children:
            if not isinstance(child, Tag):
                continue
            name = (child.name or "").lower()
            if name in _SKIP_TAGS:
                continue
            if name == "img":
                ref = _res_ref(child.get("src") or "")
                if ref:
                    items.append({"type": "img", "src": ref})
                continue
            if name in _BLOCK_TAGS:
                text = _collapse(child.get_text(" ", strip=True))
                if text:
                    items.append({"type": "p", "text": text})
                _collect_images(child, items)
                continue  # nested blocks belong to the parent
            if not has_block_descendant(child) and not child.find("img"):
                text = _collapse(child.get_text(" ", strip=True))
                if text:
                    items.append({"type": "p", "text": text})
                continue
            walk(child)

    walk(body)
    return items


# --------------------------------------------------------------------------
# OPF / navigation parsing
# --------------------------------------------------------------------------


def _container_opf(zf: zipfile.ZipFile):
    """``(opf_zip_path, opf_dir)`` from META-INF/container.xml (fallback: search)."""
    try:
        data = zf.read("META-INF/container.xml")
    except KeyError:
        data = b""
    m = re.search(rb"""full-path\s*=\s*["']([^"']+)["']""", data)
    if m:
        opf = urllib.parse.unquote(m.group(1).decode("utf-8", "replace"))
        return opf, os.path.dirname(opf).replace("\\", "/")
    for name in zf.namelist():
        if name.lower().endswith(".opf"):
            return name, os.path.dirname(name).replace("\\", "/")
    raise ValueError("no OPF package file in EPUB")


def _html_soup(text: str):
    """html.parser, silencing bs4's XML-prolog complaint (NCX/nav are XHTML)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", XMLParsedAsHTMLWarning)
        return BeautifulSoup(text, "html.parser")


def _walk_ol(ol, map_href, want_type=False):
    """Nested TOC entries from an EPUB3 nav ``<ol>``."""
    nodes = []
    for li in ol.find_all("li", recursive=False):
        a = li.find("a", recursive=False) or li.find("a")
        title = _collapse(a.get_text(" ", strip=True)) if a else ""
        href = a.get("href") if a else None
        n, frag = map_href(href)
        node = {"title": title, "n": n, "frag": frag, "children": []}
        if want_type and a is not None:
            node["type"] = (a.get("epub:type") or a.get("type") or "").lower()
        child_ol = li.find("ol", recursive=False)
        if child_ol:
            node["children"] = _walk_ol(child_ol, map_href, want_type)
        nodes.append(node)
    return nodes


def _parse_nav_doc(text: str, nav_dir: str, n_by_zip):
    """EPUB3 navigation document → ``(toc, landmarks, page_list)``."""
    def map_href(href):
        if not href:
            return None, None
        ref, frag = _normalize_ref(nav_dir, href)
        n = n_by_zip.get(ref) if ref else None
        return n, frag or None

    soup = _html_soup(text)   # nav doc (XHTML)
    toc, landmarks, pages = [], [], []
    for nav_el in soup.find_all("nav"):
        kind = (nav_el.get("epub:type") or nav_el.get("type") or "").lower()
        ol = nav_el.find("ol")
        if ol is None:
            continue
        if (not toc) and "toc" in kind:
            toc = _walk_ol(ol, map_href)
        elif "landmark" in kind:
            landmarks = _walk_ol(ol, map_href, want_type=True)
        elif "page-list" in kind:
            pages = _walk_ol(ol, map_href)
    return toc, landmarks, pages


def _parse_ncx(text: str, ncx_dir: str, n_by_zip):
    """EPUB2 NCX navMap → nested TOC entries."""

    def map_href(href):
        if not href:
            return None, None
        ref, frag = _normalize_ref(ncx_dir, href)
        n = n_by_zip.get(ref) if ref else None
        return n, frag or None

    soup = _html_soup(text)   # NCX is XML but flat-tagged; html.parser is fine
    navmap = soup.find("navmap")
    if navmap is None:
        return []

    def walk(container):
        out = []
        for np in container.find_all("navpoint", recursive=False):
            label = np.find("text")
            content = np.find("content")
            href = content.get("src") if content else None
            n, frag = map_href(href)
            out.append({
                "title": _collapse(label.get_text(" ", strip=True)) if label else "",
                "n": n,
                "frag": frag,
                "children": walk(np),
            })
        return out

    return walk(navmap)


def _retitle(nodes, chapters):
    """Prefer the document's own (migrated) title over the nav label."""
    for nd in nodes:
        if nd.get("n"):
            doc_title = chapters[nd["n"] - 1]["title"]
            if doc_title:
                nd["title"] = doc_title
        if nd.get("children"):
            _retitle(nd["children"], chapters)


def _count_nodes(nodes) -> int:
    return sum(1 + _count_nodes(n["children"]) for n in nodes)


class BookDoc:
    """Lazily parsed EPUB: metadata + light chapter index up front, XHTML on demand.

    ``root`` is to the OPF's folder inside the zip (``OEBPS``): resource lookup
    needs it again because manifest hrefs are OPF-relative.
    """

    def __init__(self, path, title, author, language, chapters, toc, landmarks,
                 pages, root=""):
        self.path = path
        self.title = title
        self.author = author
        self.language = language
        self.chapters = chapters   # [{"n", "title", "zip", "chars"}]
        self.toc = toc             # nested [{title, n, frag, children}]
        self.landmarks = landmarks
        self.pages = pages
        self.root = root
        self._n_by_zip = {c["zip"]: c["n"] for c in chapters}
        self._ch: "OrderedDict[int, dict]" = OrderedDict()
        self._ch_lock = threading.Lock()
        # Plain (searchable) chapter text, filled on demand by full-book scans.
        self._plain: "OrderedDict[int, str]" = OrderedDict()
        self._plain_lock = threading.Lock()

    def meta(self):
        return {
            "path": self.path,
            "title": self.title,
            "author": self.author,
            "language": self.language,
            "total": len(self.chapters),
            "chars": sum(c["chars"] for c in self.chapters),
            "chapters": [{"n": c["n"], "title": c["title"]} for c in self.chapters],
        }

    def toc_payload(self):
        return {
            "toc": self.toc,
            "landmarks": self.landmarks,
            "pages": self.pages,
        }

    def _check(self, n):
        if not isinstance(n, int) or not (1 <= n <= len(self.chapters)):
            raise ValueError(f"Chapter {n} out of range (1..{len(self.chapters)})")
        return n

    def _chapter_data(self, n):
        with self._ch_lock:
            data = self._ch.get(n)
            if data is not None:
                self._ch.move_to_end(n)
                return data
            data = self._build_chapter(n)
            self._ch[n] = data
            while len(self._ch) > _CH_CACHE_MAX:
                self._ch.popitem(last=False)
            return data

    def _build_chapter(self, n):
        ch = self.chapters[n - 1]
        try:
            with zipfile.ZipFile(self.path) as zf:
                raw = zf.read(ch["zip"])
        except KeyError as e:
            raise ValueError(f"Missing document {ch['zip']} in EPUB") from e
        text = _decode(raw)
        cleaned = _sanitize(text, self.path, n, os.path.dirname(ch["zip"]), self._n_by_zip)
        soup = BeautifulSoup(cleaned, "html.parser")
        items = _extract_items(soup, ch["zip"])
        page = _build_page(soup, ch["title"], _content_lang(self.path, self.language))
        return {"items": items, "html": page}

    def chapter(self, n):
        n = self._check(n)
        data = self._chapter_data(n)
        return {
            "n": n,
            "title": self.chapters[n - 1]["title"],
            "items": data["items"],
            "chars": self.chapters[n - 1]["chars"],
            "prev": n - 1 if n > 1 else None,
            "next": n + 1 if n < len(self.chapters) else None,
            "total": len(self.chapters),
        }

    def chapter_is_translated(self, n):
        """False while a chapter is still source-language prose."""
        data = self._chapter_data(self._check(n))
        text = chr(10).join(
            it.get("text") or ""
            for it in data["items"]
            if isinstance(it, dict) and it.get("type") == "p"
        )
        return not looks_untranslated(text)

    def chapter_ready(self, n):
        """True when chapter ``n`` has a translation to read aloud.

        The checkpoint wins (the job declared the chapter finished), otherwise
        the chapter text is inspected: a chapter still written in Chinese has
        no translation yet. Later chapters are judged on their own, so a gap in
        the middle of a book never hides a finished chapter behind it.
        """
        info = checkpoint_info(getattr(self, "path", ""))
        if info and info["last_completed"] >= n:
            return True
        return self.chapter_is_translated(n)

    def doc_html(self, n):
        n = self._check(n)
        return self._chapter_data(n)["html"]

    def plain_text(self, n) -> str:
        """Visible text of chapter ``n`` for search (regex strip, no DOM).

        Cached per book — a first full-book scan fills it, later searches are
        memory-only. Text matches the items pipeline closely: tags removed,
        entities decoded, whitespace collapsed to single spaces.
        """
        n = self._check(n)
        with self._plain_lock:
            text = self._plain.get(n)
            if text is not None:
                self._plain.move_to_end(n)
                return text
        ch = self.chapters[n - 1]
        try:
            with zipfile.ZipFile(self.path) as zf:
                raw = zf.read(ch["zip"])
        except KeyError as e:
            raise ValueError(f"Missing document {ch['zip']} in EPUB") from e
        text = _plain_of(_decode(raw))
        with self._plain_lock:
            self._plain[n] = text
            while len(self._plain) > _PLAIN_MAX:
                self._plain.popitem(last=False)
        return text


def parse_book(path: str) -> BookDoc:
    """Parse the EPUB index (metadata + spine + TOC). Throws on a broken file."""
    with zipfile.ZipFile(path) as zf:
        opf_name, opf_dir = _container_opf(zf)
        opf = BeautifulSoup(_decode(zf.read(opf_name)), "xml")

        def meta(name):
            el = opf.find(name)
            return _collapse(el.get_text()) if el else None

        manifest = {}
        for it in opf.find_all("item"):
            iid = it.get("id")
            href = it.get("href")
            if not iid or not href:
                continue
            ref, _ = _normalize_ref(opf_dir, href)
            manifest[iid] = {
                "zip": ref,
                "mt": (it.get("media-type") or "").lower(),
                "props": set((it.get("properties") or "").lower().split()),
            }

        spine_el = opf.find("spine")
        idrefs = []
        if spine_el is not None:
            idrefs = [el.get("idref") for el in spine_el.find_all("itemref")
                      if el.get("idref")]
        if not idrefs:  # broken/absent spine → fall back to manifest order
            idrefs = list(manifest)

        chapters = []
        nav_ref = None
        ncx_ref = None
        n_by_zip = {}
        # Some generators write <itemref idref="ch1.xhtml"/> (an href) instead of
        # the manifest id — accept both or those spines read as empty books.
        by_ref = {}
        for entry in manifest.values():
            by_ref.setdefault(entry["zip"], entry)
            by_ref.setdefault(os.path.basename(entry["zip"]), entry)
        for iid in idrefs:
            entry = manifest.get(iid) or by_ref.get(iid) or by_ref.get(
                os.path.basename(iid)
            )
            if not entry:
                continue
            if "nav" in entry["props"]:
                nav_ref = entry["zip"]
                continue
            if entry["mt"] == "application/x-dtbncx+xml":
                ncx_ref = entry["zip"]
                continue
            try:
                text = _decode(zf.read(entry["zip"]))
            except KeyError:
                continue
            kind, title, chars = _quick_scan(text)
            if kind != "doc":
                continue
            n_by_zip[entry["zip"]] = len(chapters) + 1
            chapters.append({
                "n": len(chapters) + 1,
                "title": title or f"Chương {len(chapters) + 1}",
                "zip": entry["zip"],
                "chars": chars,
            })

        if not ncx_ref:
            for entry in manifest.values():
                if entry["mt"] == "application/x-dtbncx+xml":
                    ncx_ref = entry["zip"]
                    break

        toc, landmarks, pages = [], [], []
        if nav_ref:
            try:
                toc, landmarks, pages = _parse_nav_doc(
                    _decode(zf.read(nav_ref)), os.path.dirname(nav_ref), n_by_zip
                )
            except KeyError:
                pass
        if not toc and ncx_ref:
            try:
                toc = _parse_ncx(
                    _decode(zf.read(ncx_ref)), os.path.dirname(ncx_ref), n_by_zip
                )
            except KeyError:
                pass
        for group in (toc, landmarks, pages):
            _retitle(group, chapters)

        _, root = _container_opf(zf)

    if not chapters:
        raise ValueError("no readable chapters in EPUB")

    return BookDoc(
        path=path,
        title=meta("title") or os.path.basename(path),
        author=meta("creator"),
        language=meta("language"),
        chapters=chapters,
        toc=toc,
        landmarks=landmarks,
        pages=pages,
        root=root,
    )


def load_book(path: str) -> BookDoc:
    """Cached ``parse_book`` — re-parses only when the file changed on disk."""
    try:
        mtime = os.path.getmtime(path)
    except OSError as e:
        raise ValueError(f"Cannot stat EPUB: {e}") from e

    key = (os.path.abspath(path), mtime)
    with _CACHE_LOCK:
        doc = _CACHE.get(key)
    if doc is not None:
        return doc

    doc = parse_book(path)

    with _CACHE_LOCK:
        while len(_CACHE) >= _CACHE_MAX:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[key] = doc
    return doc


# --------------------------------------------------------------------------
# Full-book search (plain-text scan over the spine)
# --------------------------------------------------------------------------


def search_book(doc: BookDoc, query: str, *, max_hits: int = 200,
                per_chapter: int = 8) -> dict:
    """Scan every chapter for ``query`` (case-insensitive).

    Returns ``{query, total, truncated, chapters: [{n, title, count, hits:
    [{off, snip}]}]}`` — snippets carry ~40/60 chars of context with ellipses.
    The client re-finds the match in the rendered chapter itself, so ``off`` is
    only used for ordering.
    """
    query = _collapse(query)
    if not query:
        raise ValueError("q is required")
    if len(query) > 200:
        raise ValueError("q too long (max 200)")
    needle = query.casefold()
    max_hits = max(1, min(int(max_hits), 1000))
    chapters = []
    total = 0
    truncated = False

    for ch in doc.chapters:
        text = doc.plain_text(ch["n"])
        low = text.casefold()
        count = 0
        hits = []
        start = 0
        while True:
            i = low.find(needle, start)
            if i < 0:
                break
            count += 1
            total += 1
            if len(hits) < per_chapter:
                a = max(0, i - 40)
                b = min(len(text), i + len(query) + 60)
                snip = (("…" if a > 0 else "") + text[a:b]
                        + ("…" if b < len(text) else ""))
                hits.append({"off": i, "snip": snip})
            start = i + max(1, len(needle))
            if total >= max_hits:
                truncated = True
                break
        if count:
            chapters.append(
                {"n": ch["n"], "title": ch["title"], "count": count, "hits": hits}
            )
        if truncated:
            break

    return {
        "query": query,
        "total": total,
        "truncated": truncated,
        "chapters": chapters,
    }


# --------------------------------------------------------------------------
# Resources (CSS / images / fonts) out of the zip
# --------------------------------------------------------------------------


def _find_entry(path: str, ref: str, root: str):
    """Locate ``ref`` inside the zip (exact, OPF-prefixed, then suffix)."""
    ref = (ref or "").replace("\\", "/").strip().lstrip("/")
    if not ref or ".." in ref.split("/"):
        return None
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        candidates = [ref]
        if root:
            candidates.append(f"{root}/{ref}")
        entry = next((c for c in candidates if c in names), None)
        if entry is None:
            entry = next((n for n in names if n.endswith("/" + ref)), None)
        return entry


def find_image(doc: BookDoc, src: str):
    """Sanitize a reader ``src`` into an OPF-relative image href (or ``None``)."""
    src = (src or "").split("#")[0].split("?")[0].strip().lstrip("/")
    if not src or ".." in src.split("/"):
        return None
    if not src.lower().endswith(_IMG_EXTS):
        return None
    return src


def read_image(path: str, src: str):
    """Read an image straight out of the EPUB zip. Returns ``(bytes, media_type)``.

    ebooklib reports item paths relative to the OPF (``Images/x.jpg``) while the
    zip stores them under the OPF folder (``OEBPS/Images/x.jpg``), so try the
    exact path, the OPF-prefixed path, and finally any suffix match.
    """
    doc = load_book(path)
    name = find_image(doc, src)
    if not name:
        return None, None
    entry = _find_entry(path, name, doc.root)
    if entry is None:
        return None, None
    with zipfile.ZipFile(path) as zf:
        data = zf.read(entry)
    ext = os.path.splitext(entry)[1].lower()
    return data, _MIME.get(ext, "application/octet-stream")


def _rewrite_css_urls(css: str, css_dir: str) -> str:
    """Point ``url(...)`` / ``@import`` inside a stylesheet at the resource endpoint."""

    def repl(m):
        quote, value = m.group(1), m.group(2).strip()
        return "url(" + _css_value(value, css_dir) + ")"

    def imp(m):
        return "@import " + _css_value(m.group(2).strip(), css_dir)

    out = _CSS_URL_RX.sub(repl, css)
    return _CSS_IMPORT_RX.sub(imp, out)


def _css_value(value: str, css_dir: str) -> str:
    if not value or value.startswith("#") or _SCHEME_RX.match(value):
        return value  # fragments and external/data URLs stay as they are
    ref, _ = _normalize_ref(css_dir, value)
    if not ref:
        return value
    return _RES_URL + "?ref=" + urllib.parse.quote(ref, safe="/")


def read_resource(path: str, ref: str):
    """Read a CSS/image/font out of the EPUB. Returns ``(bytes, media_type)``.

    Chapter documents (xhtml/html/js/…) are refused: the reader gets those from
    ``/api/reader/doc`` (sanitized), never raw.
    """
    doc = load_book(path)
    ref = (ref or "").split("#", 1)[0].split("?", 1)[0]
    ext = os.path.splitext(ref)[1].lower()
    if ext not in _MIME:
        return None, None
    entry = _find_entry(path, ref, doc.root)
    if entry is None:
        return None, None
    with zipfile.ZipFile(path) as zf:
        data = zf.read(entry)
    mime = _MIME[ext]
    if ext == ".css":
        css_dir = os.path.dirname(entry).replace("\\", "/")
        data = _rewrite_css_urls(_decode(data), css_dir).encode("utf-8")
    return data, mime


# --------------------------------------------------------------------------
# Reading state sidecar (<book>.reader.json)
# --------------------------------------------------------------------------

_STATE_MAX_BYTES = 512 * 1024


def state_path_for(path: str) -> str:
    return os.path.splitext(path)[0] + ".reader.json"


_STATE_LOCK = threading.Lock()


def state_rev(path: str) -> int:
    """Cheap change token for the state sidecar (mtime in ns, 0 when absent).

    Two devices read the same sidecar; a client polls this value to notice that
    the other one moved. It costs one ``stat``, never a read.
    """
    try:
        return int(os.stat(state_path_for(path)).st_mtime_ns)
    except OSError:
        return 0


def update_state(path: str, patch: dict) -> int:
    """Merge ``patch`` into the sidecar and return the new revision.

    The PUT used to write the whole blob the browser had loaded, so a device with
    a stale copy (a phone left open for an hour) silently reverted whatever the
    other device saved in the meantime. A PUT now carries only the keys its owner
    actually owns — ``pos`` and ``settings`` — and everything else survives.
    """
    if not isinstance(patch, dict):
        raise ValueError("state object is required")
    with _STATE_LOCK:
        current = load_state(path)
        for key, value in patch.items():
            if key == "rev":
                continue
            current[key] = value
        save_state(path, current)
        return state_rev(path)


def load_state(path: str) -> dict:
    try:
        with open(state_path_for(path), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(path: str, data: dict) -> None:
    raw = json.dumps(data, ensure_ascii=False)
    if len(raw.encode("utf-8")) > _STATE_MAX_BYTES:
        raise ValueError("reader state too large")
    _atomic_write(state_path_for(path), raw)


def _atomic_write(target: str, raw: str) -> None:
    """Crash-safe JSON write: unique temp file + replace with backoff retries.

    Unique temp name per writer: two concurrent writers (the debounced save
    racing a keepalive flush on unload) used to share one ".part" file, so the
    second os.replace raised FileNotFoundError -> HTTP 500.
    """
    fd, part = tempfile.mkstemp(
        dir=os.path.dirname(os.path.abspath(target)) or ".",
        prefix=".rdstate-",
        suffix=".part",
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(raw)
        last: OSError | None = None
        for i in range(6):
            try:
                os.replace(part, target)
                return
            except OSError as e:  # target momentarily locked by a reader/writer
                last = e
                time.sleep(0.05 * (i + 1))
        raise last  # type: ignore[misc]
    finally:
        if os.path.exists(part):
            try:
                os.remove(part)
            except OSError:
                pass


# --------------------------------------------------------------------------
# Annotations sidecar (<book>.ann.json): highlights + notes
# --------------------------------------------------------------------------

_ANN_COLORS = ("yellow", "green", "blue", "pink")
_ANN_MAX = 2000
_ANN_FILE_MAX = 2 * 1024 * 1024
_QUOTE_MAX = 500
_NOTE_MAX = 2000
_CTX_MAX = 80
# Read-modify-write of the annotations list is serialized process-wide: two
# quick saves (color tweak + note edit) would otherwise drop one of them.
_ANN_LOCK = threading.Lock()


def ann_path_for(path: str) -> str:
    return os.path.splitext(path)[0] + ".ann.json"


def load_anns(path: str) -> list:
    try:
        with open(ann_path_for(path), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    if isinstance(data, dict):
        data = data.get("anns")
    return data if isinstance(data, list) else []


def save_anns(path: str, anns: list) -> None:
    if len(anns) > _ANN_MAX:
        raise ValueError("too many annotations")
    raw = json.dumps({"v": 1, "anns": anns}, ensure_ascii=False)
    if len(raw.encode("utf-8")) > _ANN_FILE_MAX:
        raise ValueError("annotations too large")
    _atomic_write(ann_path_for(path), raw)


def ann_validate(ann, *, total: int) -> dict:
    """Normalized annotation copy (raises ValueError with a clean message)."""
    if not isinstance(ann, dict):
        raise ValueError("annotation object is required")
    quote = ann.get("quote")
    if not isinstance(quote, str) or not quote.strip():
        raise ValueError("quote is required")
    if len(quote) > _QUOTE_MAX:
        raise ValueError(f"quote too long (max {_QUOTE_MAX})")
    ch = ann.get("ch")
    if not isinstance(ch, int) or isinstance(ch, bool) or not (1 <= ch <= total):
        raise ValueError(f"ch must be between 1 and {total}")
    color = ann.get("color", "yellow")
    if color not in _ANN_COLORS:
        raise ValueError("bad color")
    note = ann.get("note", "")
    if not isinstance(note, str):
        note = ""
    item = ann.get("item")
    if not isinstance(item, int) or isinstance(item, bool) or item < 0:
        item = None

    def ctx(key):
        v = ann.get(key)
        return v[:_CTX_MAX] if isinstance(v, str) and v else ""

    out = {
        "quote": quote.strip()[:_QUOTE_MAX],
        "ch": ch,
        "color": color,
        "note": note[:_NOTE_MAX],
        "item": item,
        "pre": ctx("pre"),
        "post": ctx("post"),
    }
    if isinstance(ann.get("id"), str) and ann["id"]:
        out["id"] = ann["id"][:32]
    return out


# --------------------------------------------------------------------------
# TTS (VieNeu-TTS, local CPU)
# --------------------------------------------------------------------------

# One infer call is capped: ONNX blows up ("bad allocation") when a single
# call is handed several hundred characters at once. Text is cut at sentence
# and comma boundaries first; any span still over this cap is cut at spaces.
_CHUNK_CHARS = 180
MAX_TEXT = 6000
_SAMPLE_RATE = 48_000
_GAP_SECS = 0.12           # silence between synthesized pieces: _to_wav bakes it
                           # into the whole-paragraph WAV, reader.js (PLAYER_GAP)
                           # reproduces it when scheduling streamed pieces
# A pre-render smaller than this is not worth loading a second engine instance
# (~9 s of load). ~1200 chars render for ~31 s on one engine, so two engines
# already pay the load back inside a single chapter.
_PARALLEL_MIN_CHARS = 1200
# Auto-scaling caps: 2 engines pay for themselves on any medium chapter, a third
# adds ~10% on a long one, and more than that is memory-bandwidth bound (each
# instance is another ~0.7 GB of weights).
_AUTO_CHARS_FOR_THREE = 4000
_AUTO_WORKERS_CAP = 3
_CACHE_MAX_ENTRIES = 64
_CACHE_MAX_BYTES = 64 * 1024 * 1024   # cap the synthesis LRU at 64 MB

# Cut after every sentence end AND after every comma/semicolon — the split the
# reader shipped with. c47d63c narrowed this to sentence-first (clauses only on
# overflow), which measurably changed the delivery: on a fixed 4-sentence ch373
# passage the same voice read at ~146 Hz mean pitch instead of ~173 Hz, with
# piece-to-piece jumps of 188 → 84 Hz (f0 std 40 vs 30), and an A/B of the
# rendered WAVs picked the pre-c47d63c cut as "the original voice". Clause
# fragments also keep each infer() call short, where the model resets its
# intonation the way the listener remembers.
_SPLIT_RX = re.compile(r"(?<=[.!?…:])\s+|(?<=[。！？；])|(?<=[,;])\s+")


def split_for_tts_seg(text: str, limit: int = _CHUNK_CHARS):
    """[(piece, start, end)] — synthesis pieces with offsets into the
    collapsed text (trim-adjusted), same cut algorithm as split_for_tts.

    Positions come from finditer spans: re.split would discard the matched
    separators and shift every later offset."""
    text = _collapse(text)
    if not text:
        return []
    spans, pos = [], 0
    for m in _SPLIT_RX.finditer(text):
        spans.append((pos, m.start()))
        pos = m.end()
    spans.append((pos, len(text)))

    out = []
    for s0, s1 in spans:
        raw = text[s0:s1]
        work = raw.strip()
        if work:
            base = s0 + (len(raw) - len(raw.lstrip()))
            w, W = 0, len(work)
            while True:
                if W - w <= limit:
                    sub = work[w:]
                    lead = len(sub) - len(sub.lstrip())
                    sub = sub.strip()
                    if sub:
                        out.append((sub, base + w + lead, base + w + lead + len(sub)))
                    break
                cut = work.rfind(" ", w, w + limit)
                if cut < w + limit // 2:
                    cut = w + limit
                sub = work[w:cut]
                lead = len(sub) - len(sub.lstrip())
                sub = sub.strip()
                if sub:
                    out.append((sub, base + w + lead, base + w + lead + len(sub)))
                w = cut
    return out


def split_for_tts(text: str, limit: int = _CHUNK_CHARS):
    """Split into synthesis-sized pieces, breaking on sentence/punctuation."""
    return [p for p, _, _ in split_for_tts_seg(text, limit)]


# Anti-hallucination guard: normal speech runs ≈0.048–0.060 s/char plus
# ~0.3 s of lead/tail silence, but the model occasionally speaks a phrase one
# time more than the text does (a free-running copy adds ≈+0.9–1.3 s). The
# threshold keeps ≈25–30 % headroom over normal speech so only such overruns
# trip it — calibrated on 164 measured piece renders (0 false positives, the
# one real extra-copy render flagged).
_GUARD_SEC_PER_CHAR = 0.065
_GUARD_OVERHEAD = 0.3
_GUARD_FLOOR = 0.75

# Text the Vietnamese phonemizer cannot read (leftover Chinese paragraphs, a
# lone full-width "？", …) synthesizes to zero frames. Shipping that out as a
# header-only WAV makes the browser fire audio.onerror and kill the whole
# read-aloud session, so unreadable pieces become proportional silence
# instead — playback and the sentence highlight simply move past them.
_MIN_AUDIO_SEC = 0.05          # model output below this is effectively empty
_SILENCE_SEC_PER_CHAR = 0.05   # reading pace for unreadable text
_SILENCE_MIN = 0.4             # even a single "？" holds the line briefly


def _suspects_extra_copy(part: str, seconds: float) -> bool:
    """True when *seconds* of audio for *part* is long enough that the model
    very likely repeated a phrase the text does not repeat (extra copy ≈
    +0.9–1.3 s). Used to re-synthesize a suspect piece once."""
    if seconds <= 0:
        return False
    expected = max(len(part) * _GUARD_SEC_PER_CHAR + _GUARD_OVERHEAD,
                   _GUARD_FLOOR)
    return seconds > expected


def _retry_frame_cap(part: str):
    """Frame cap for a short piece the model is repeating.

    VieNeu v3 Turbo often fills the whole generation budget on very short
    clauses: "Đi thôi." comes back as "Đi thôi. Đi thôi." even though the
    model's own babble guard cannot see it (two speech bursts = two
    syllables, so ``bursts > syllables`` never fires).  Its generic cap is
    also generous enough to fit both copies.  Re-rendering with a tight cap
    based on the word count stops after the first copy while leaving normal
    pieces alone.  ``None`` means "not short enough to cap" — longer text
    keeps the normal retry path.
    """
    words = len(re.findall(r"[^\W\d_]+", part or "", re.UNICODE))
    if not words or words > 6:
        return None
    return max(10, min(24, 3 * words + 3))


def _infer_with_cap(tts, part: str, voice, max_new_frames):
    """``tts.infer`` with an optional frame cap.

    Test stubs and older TTS wrappers may not accept the keyword; fall back
    to their normal signature rather than failing the paragraph.
    """
    if max_new_frames is not None:
        try:
            return tts.infer(part, voice=voice,
                             max_new_frames=max_new_frames)
        except TypeError:
            pass
    return tts.infer(part, voice=voice)


def _to_wav(chunks, sample_rate: int) -> bytes:
    """Concatenate float32 waveforms (+ short gaps) into 16-bit mono WAV bytes."""
    import numpy as np

    gap = np.zeros(int(_GAP_SECS * sample_rate), dtype=np.float32)
    joined = []
    for i, wav in enumerate(chunks):
        if i:
            joined.append(gap)
        joined.append(np.asarray(wav, dtype=np.float32).reshape(-1))
    audio = np.concatenate(joined) if joined else np.zeros(0, dtype=np.float32)
    pcm = np.clip(audio, -1.0, 1.0)
    pcm = (pcm * 32767.0).astype("<i2")

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


# --------------------------------------------------------------------------
# Disk cache: chapter audio survives restarts and can be pre-rendered
# --------------------------------------------------------------------------

# Part of every cache key — bump when a render change should invalidate the
# whole store (voice model updates, bundle layout changes). Old bundles are
# simply never looked up again; legacy PCM (.wav) pieces are pruned on the
# first walk.
# v4: MP3 quality raised from 0.5 (~58 kbps, audibly gritty) to 0.0.
_CACHE_VER = "v4"
# Two hex chars of the digest as a subdirectory: keeps any single folder
# small once a few novels' worth of chapters are cached.
_CACHE_SUBDIR = 2
# Per cached chapter: ONE audio file (concatenated per-paragraph MP3 streams)
# plus ONE JSON index (byte range + piece timing of every paragraph) — a
# whole novel costs ~2 files per chapter instead of one per speech piece.
# MP3 keeps it in a couple of GB (~9% of the old 48 kHz PCM WAV, ~11x fewer
# bytes written to the SSD); the browser never touches this format — the
# engine decodes to samples and re-frames WAV on the fly.
_AUDIO_EXT = ".mp3"
_INDEX_EXT = ".json"
# The manifest: one sqlite file per store. It is the lookup structure (a
# paragraph is a B-tree seek, a chapter listing is a seek, a delete is a range
# delete, the size counters are one row) instead of an in-memory index rebuilt
# by walking 4600 files. The JSON indexes stay as the rebuild source.
_DB_NAME = "cache.sqlite3"
_DB_SCHEMA = 1
_DB_TIMEOUT = 10.0
# ``os.path.isfile`` costs ~40 us on Windows, which doubled the price of a
# lookup. A chapter only ever touches one or two bundles, so the answer is kept
# for a moment: a bundle deleted behind the app's back (by hand, or by another
# process clearing the store) is still noticed within this window.
_BUNDLE_TTL = 10.0
_DB_SQL = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS chapter(
    id      INTEGER PRIMARY KEY,
    book    TEXT NOT NULL,
    voice   TEXT NOT NULL,
    ch      INTEGER NOT NULL,
    ver     TEXT NOT NULL,
    audio   TEXT NOT NULL,
    bytes   INTEGER NOT NULL DEFAULT 0,
    pieces  INTEGER NOT NULL DEFAULT 0,
    sr      REAL NOT NULL,
    mtime   REAL NOT NULL,
    UNIQUE(book, voice, ch, ver)
);
CREATE TABLE IF NOT EXISTS para(
    voice TEXT NOT NULL,
    hash  TEXT NOT NULL,
    chap  INTEGER NOT NULL,
    off   INTEGER NOT NULL,
    len   INTEGER NOT NULL,
    parts BLOB,
    ok    INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY(voice, hash)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS para_chap ON para(chap);
CREATE TABLE IF NOT EXISTS total(
    id    INTEGER PRIMARY KEY CHECK(id = 1),
    files INTEGER NOT NULL DEFAULT 0,
    bytes INTEGER NOT NULL DEFAULT 0
);
INSERT OR IGNORE INTO total(id, files, bytes) VALUES(1, 0, 0);
"""
_PREFERRED_VOICE = "Ngọc Huyền"
# 0.5 produced only ~58 kbps on speech; sibilants and quiet consonants picked
# up a gritty "rè" edge that the raw 48 kHz render does not have. 0.0 is the
# best quality libsndfile exposes (~104 kbps on this voice); the bundle grows
# by less than 2x, which is still far smaller than PCM WAV and worth it.
_PIECE_LEVEL = 0.0


class TTSChapterCache:
    """Chapter audio bundles on disk plus a SQLite manifest for the lookups.

    Store layout (unchanged, so playback keeps reading byte ranges):

        <root>/<xx>/<sha1>.mp3    one chapter's audio: one MP3 stream per
                                  paragraph, concatenated
        <root>/<xx>/<sha1>.json   per-chapter index, kept as the rebuild source
        <root>/cache.sqlite3      the manifest (WAL)

    The manifest is what makes the operations cheap; every query is an index
    seek instead of a scan of the store:

    =========================  ==========================================
    paragraph lookup           ``para`` primary key (voice, hash) → O(log n)
    chapter listing            ``chapter`` unique key (book, voice, ch, ver)
                               → O(log n + rows of that book)
    delete one chapter         index seek + range delete on ``para(chap)``
                               + the two unlinks → O(k + log n)
    store size                 one row of ``total`` → O(1)
    start-up                   nothing to scan → O(1) once migrated
    =========================  ==========================================

    Playback never depends on the cache: a missing row, a missing file, a torn
    read or a stale version simply reads as a miss and the paragraph is
    synthesized again. The JSON index files are still written (they are what a
    manifest rebuild reads), so a store created before the manifest existed is
    migrated on its first use — one walk, once, ever.
    """

    def __init__(self, root: str):
        self.root = root
        self._db_path = os.path.join(root, _DB_NAME)
        # One re-entrant lock for both the sqlite connection and the few file
        # operations that go with its rows (put/delete). A pre-render and live
        # playback share this object, so the writes must stay serialized.
        self._lock = threading.RLock()
        self._db = None
        self._ready = False
        self._present = {}       # audio rel path -> (exists, checked_at)

    # -- manifest ----------------------------------------------------------
    def close(self) -> None:
        """Drop the sqlite connection (tests and a cleared store)."""
        with self._lock:
            db = self._db
            self._db = None
            self._ready = False
            if db is not None:
                try:
                    db.close()
                except sqlite3.Error:
                    pass

    def __del__(self):
        try:
            self.close()
        except Exception:  # noqa: BLE001 — interpreter shutdown
            pass

    def _connect_locked(self):
        if self._db is not None:
            return self._db
        try:
            os.makedirs(self.root, exist_ok=True)
        except OSError:
            pass
        db = sqlite3.connect(self._db_path, timeout=_DB_TIMEOUT,
                             check_same_thread=False)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
        db.execute(f"PRAGMA busy_timeout={int(_DB_TIMEOUT * 1000)}")
        db.executescript(_DB_SQL)
        db.commit()
        self._db = db
        return db

    def _ensure_ready_locked(self) -> None:
        """Open the manifest, migrating a pre-manifest store on first use."""
        if self._ready:
            return
        try:
            db = self._connect_locked()
            row = self._db.execute(
                "SELECT value FROM meta WHERE key = 'schema'").fetchone()
        except sqlite3.DatabaseError:
            # A torn/corrupt manifest is disposable: the bundles and their
            # JSON indexes are the truth, so rebuild from them.
            self._drop_db_locked()
            db = self._connect_locked()
            row = None
        if row is None:
            self._migrate_locked(db)
        self._ready = True

    def _drop_db_locked(self) -> None:
        db = self._db
        self._db = None
        self._ready = False
        if db is not None:
            try:
                db.close()
            except sqlite3.Error:
                pass
        for path in (self._db_path, self._db_path + "-wal",
                     self._db_path + "-shm"):
            try:
                os.remove(path)
            except OSError:
                pass

    def warm_async(self) -> None:
        """Migrate in the background so a first start never blocks on it.

        The walk over a 19 GB store costs ~17 s; the TTS engine loads for
        ~9-30 s around the same moment, so this runs behind it instead of in
        front of the first request.
        """
        def run():
            try:
                self.warm_index()
            except Exception:  # noqa: BLE001 — a cache must never break TTS
                logging.exception("TTS cache: the manifest could not be built")

        threading.Thread(target=run, name="tts-manifest", daemon=True).start()

    def _migrate_locked(self, db) -> None:
        """Build the manifest from the per-chapter JSON indexes (one walk).

        This is the only O(n) pass left in the store's life: it runs when the
        manifest does not exist yet, and writes the schema row last so an
        interrupted migration simply starts over.

        Rows are inserted with ``executemany`` after the walk (26 s → 17 s on
        the 19 GB store) and durability is off for the duration: the source of
        truth is still on disk, so a crash mid-way just repeats the walk.
        """
        chapters = []
        paras = {}
        files = 0
        total_bytes = 0
        try:
            db.execute("PRAGMA synchronous=OFF")
        except sqlite3.Error:
            pass
        try:
            for dirpath, _dirs, names in os.walk(self.root):
                for name in names:
                    path = os.path.join(dirpath, name)
                    if name.endswith(".wav"):      # leftovers from the PCM era
                        try:
                            os.remove(path)
                        except OSError:
                            pass
                        continue
                    if name == _DB_NAME or name.endswith(("-wal", "-shm")):
                        continue
                    try:
                        size = os.path.getsize(path)
                    except OSError:
                        continue
                    files += 1
                    total_bytes += size
                    if not name.endswith(_INDEX_EXT):
                        continue
                    try:
                        with open(path, encoding="utf-8") as fh:
                            doc = json.load(fh)
                    except (OSError, ValueError):
                        continue
                    if not isinstance(doc, dict) or doc.get("v") != _CACHE_VER:
                        continue
                    try:
                        self._collect_doc(path, doc, chapters, paras)
                    except (OSError, ValueError, TypeError, AttributeError):
                        continue
        except OSError:
            pass

        db.executemany(
            "INSERT OR REPLACE INTO chapter(book, voice, ch, ver, audio,"
            " bytes, pieces, sr, mtime) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
            chapters)
        ids = {(book, voice, ch): row_id for (book, voice, ch, row_id)
               in db.execute("SELECT book, voice, ch, id FROM chapter")}
        db.executemany(
            "INSERT OR REPLACE INTO para(voice, hash, chap, off, len, parts,"
            " ok) VALUES(?, ?, ?, ?, ?, ?, ?)",
            [(voice, h, ids.get((book, voice, ch)), off, length, parts, ok)
             for (voice, h, book, ch, off, length, parts, ok) in paras.values()
             if ids.get((book, voice, ch)) is not None])
        db.execute("UPDATE total SET files = ?, bytes = ? WHERE id = 1",
                   (files, total_bytes))
        db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('schema', ?)",
                   (str(_DB_SCHEMA),))
        db.commit()
        try:
            db.execute("PRAGMA synchronous=NORMAL")
        except sqlite3.Error:
            pass

    def _collect_doc(self, path: str, doc: dict, chapters: list,
                     paras: dict) -> None:
        """Queue one per-chapter index file for the migration insert."""
        base = path[:-len(_INDEX_EXT)]
        book = doc.get("book") or ""
        voice = doc.get("voice") or ""
        ch = int(doc.get("ch") or 0)
        items = doc.get("items") or {}
        try:
            audio_bytes = os.path.getsize(base + _AUDIO_EXT)
        except OSError:
            audio_bytes = 0
        chapters.append((book, voice, ch, _CACHE_VER,
                         os.path.relpath(base, self.root), audio_bytes,
                         len(items), float(doc.get("sr") or _SAMPLE_RATE),
                         time.time()))
        for h, entry in items.items():
            if not isinstance(entry, dict):
                continue
            key = (voice, h)
            ok = 1 if entry.get("ok") else 0
            known = paras.get(key)
            # A repaired copy carries "ok" and beats an older one; otherwise
            # the first bundle wins (the paragraph plays the same from either).
            if known is not None and (known[7] or not ok):
                continue
            paras[key] = (
                voice, h, book, ch,
                int(entry.get("off") or 0), int(entry.get("len") or 0),
                _pack_parts(entry.get("parts") or []), ok)

    # -- inventory ---------------------------------------------------------
    def warm_index(self) -> None:
        """Open/migrate the manifest before the first playback request."""
        with self._lock:
            self._ensure_ready_locked()

    def stats(self) -> dict:
        """File count + total bytes of the store (one row, O(1))."""
        with self._lock:
            self._ensure_ready_locked()
            row = self._db.execute(
                "SELECT files, bytes FROM total WHERE id = 1").fetchone()
        files, total = (row or (0, 0))
        return {"files": int(files or 0), "bytes": int(total or 0)}

    # -- paths -------------------------------------------------------------
    @staticmethod
    def _para_hash(text: str) -> str:
        return hashlib.sha1(text.encode("utf-8")).hexdigest()

    def _base(self, voice, book: str, ch) -> str:
        h = hashlib.sha1(
            ("%s\x00%s\x00%s\x00%s"
             % (_CACHE_VER, voice or "", book or "", ch)).encode("utf-8")
        ).hexdigest()
        return os.path.join(self.root, h[:_CACHE_SUBDIR], h)

    # -- reads -------------------------------------------------------------
    def _refresh_after_miss_locked(self) -> None:
        """Kept for callers: a miss needs no rescan any more.

        The manifest is shared through SQLite (WAL), so a paragraph written by
        another process is visible to the next query without a walk — the 20 s
        index refresh and the listing TTL existed only for the file-scan
        design.
        """
        return None

    def _bundle_present_locked(self, audio_rel: str) -> bool:
        """Is the bundle's audio file still on disk? Answer cached for a bit."""
        now = time.monotonic()
        known = self._present.get(audio_rel)
        if known is not None and now - known[1] < _BUNDLE_TTL:
            return known[0]
        exists = os.path.isfile(os.path.join(self.root, audio_rel) + _AUDIO_EXT)
        if len(self._present) > 8192:        # bounded: a store has a few thousand
            self._present.clear()
        self._present[audio_rel] = (exists, now)
        return exists

    def _entry(self, voice, text: str, refresh: bool = True):
        """``(base, entry, sample_rate)`` of a cached paragraph, or None.

        One index seek on (voice, paragraph hash). ``refresh`` is accepted for
        compatibility and ignored: there is nothing to refresh.
        """
        h = self._para_hash(text)
        with self._lock:
            self._ensure_ready_locked()
            row = self._db.execute(
                "SELECT c.audio, p.off, p.len, p.parts, p.ok, c.sr"
                " FROM para AS p JOIN chapter AS c ON c.id = p.chap"
                " WHERE p.voice = ? AND p.hash = ?",
                (voice or "", h),
            ).fetchone()
            if row is None:
                return None
            audio_rel, off, length, parts, ok, sr = row
            if not self._bundle_present_locked(audio_rel):
                # The audio went away behind our back: drop the dangling row.
                self._db.execute(
                    "DELETE FROM para WHERE voice = ? AND hash = ?",
                    (voice or "", h))
                self._db.commit()
                return None
            base = os.path.join(self.root, audio_rel)
        entry = {"off": int(off or 0), "len": int(length or 0),
                 "parts": _unpack_parts(parts)}
        if ok:
            entry["ok"] = 1
        return base, entry, sr

    def _forget(self, voice, text: str) -> None:
        """Drop a bad entry so the next ``put_item`` can replace it.

        The bundle keeps its old bytes (other paragraphs still point into it);
        only the manifest row goes, so nothing serves the stale copy again."""
        with self._lock:
            self._ensure_ready_locked()
            self._db.execute("DELETE FROM para WHERE voice = ? AND hash = ?",
                             (voice or "", self._para_hash(text)))
            self._db.commit()

    @staticmethod
    def _entry_is_clean(text: str, parts, sr) -> bool:
        """Reject a legacy cache entry whose audio is longer than the text can be.

        Older pre-renders contain the free-running duplicate this module now
        avoids at synthesis time.  The guard already catches that overrun on
        live playback; applying it to the cache keeps 1.4 GB of good audio
        usable instead of invalidating the whole store with a version bump.
        Entries written after the fix carry ``ok`` and skip this check, so a
        naturally slow short take is not re-rendered on every read.
        """
        pieces = split_for_tts_seg(text)
        if len(pieces) != len(parts):
            return False
        try:
            sr = float(sr or _SAMPLE_RATE)
        except (TypeError, ValueError):
            return False
        for (_s, _e, n), (part, _ps, _pe) in zip(parts, pieces):
            try:
                seconds = float(n) / sr
            except (TypeError, ValueError, ZeroDivisionError):
                return False
            if seconds <= 0 or _suspects_extra_copy(part, seconds):
                return False
        return True

    def has_item(self, voice, text: str, pieces: int,
                 refresh: bool = True) -> bool:
        """True when the paragraph is bundled with exactly its pieces."""
        hit = self._entry(voice, text, refresh=refresh)
        if hit is None:
            return False
        _base, entry, sr = hit
        parts = entry.get("parts") or []
        # Entries written by the guarded renderer are trusted. Only legacy
        # entries (no "ok" marker) go through the duration check; otherwise a
        # slightly slow but legitimate short take would be re-rendered on
        # every read because its replacement is just as long.
        if (len(parts) != pieces
                or (not entry.get("ok")
                    and not self._entry_is_clean(text, parts, sr))):
            self._forget(voice, text)
            return False
        return True

    def get_item(self, voice, text: str, pieces: int):
        """The decoded piece waveforms of a cached paragraph, or None."""
        import numpy as np
        import soundfile as sf

        hit = self._entry(voice, text)
        if hit is None:
            return None
        base, entry, sr = hit
        parts = entry.get("parts") or []
        if len(parts) != pieces:
            return None
        if not entry.get("ok") and not self._entry_is_clean(text, parts, sr):
            self._forget(voice, text)
            return None
        try:
            off = int(entry["off"])
            length = int(entry["len"])
            with open(base + _AUDIO_EXT, "rb") as fh:
                fh.seek(off)
                payload = fh.read(length)
            if len(payload) != length:
                raise ValueError("short read")
            audio, _sr = sf.read(io.BytesIO(payload), dtype="float32")
        except Exception:  # noqa: BLE001 — torn/foreign data reads as a miss
            audio = None
        if audio is not None:
            audio = np.asarray(audio, dtype=np.float32).reshape(-1)
            out = []
            pos = 0
            for _s, _e, n in parts:
                chunk = audio[pos:pos + int(n)]
                if chunk.size == 0:      # a 0-frame WAV would stop playback
                    out = None
                    break
                out.append(chunk)
                pos += int(n)
            if out is not None:
                return out
        # Broken beyond use: forget the entry so a fresh render can append a
        # replacement segment (the stale bytes just sit unreferenced).
        self._forget(voice, text)
        return None

    # -- writes ------------------------------------------------------------
    def put_item(self, voice, book: str, ch, text: str, pieces, samples,
                 sr: float) -> bool:
        """Encode one finished paragraph as a single self-contained MP3 and
        append it (plus its manifest rows) to the chapter bundle.

        ``pieces`` are ``(part, s, e)`` triples, ``samples`` the matching
        waveforms. No-op when the paragraph is already bundled (another
        writer won the race). Never raises — any failure degrades to a later
        cache miss."""
        if not text or not book or not ch:
            return False
        pieces = list(pieces or [])
        samples = list(samples or [])
        if not pieces or len(pieces) != len(samples):
            return False
        h = self._para_hash(text)
        voice = voice or ""
        book = book or ""
        with self._lock:
            self._ensure_ready_locked()
            if self._db.execute("SELECT 1 FROM para WHERE voice = ? AND hash = ?",
                                (voice, h)).fetchone() is not None:
                return False                    # already bundled
            try:
                import numpy as np
                import soundfile as sf

                audio = np.nan_to_num(np.concatenate(
                    [np.asarray(x, dtype=np.float32).reshape(-1)
                     for x in samples]))
                if audio.size == 0:
                    return False
                buf = io.BytesIO()
                sf.write(buf, np.clip(audio, -1.0, 1.0), int(sr),
                         format="MP3", subtype="MPEG_LAYER_III",
                         compression_level=_PIECE_LEVEL)
                blob = buf.getvalue()
                if not blob:
                    return False
            except Exception:  # noqa: BLE001 — encoder hiccup → cache miss
                return False

            base = self._base(voice, book, ch)
            audio_path, index_path = base + _AUDIO_EXT, base + _INDEX_EXT
            parts_doc = [[int(s), int(e), int(np.asarray(x).size)]
                         for (_p, s, e), x in zip(pieces, samples)]
            try:
                existed_audio = os.path.isfile(audio_path)
                try:
                    index_before = os.path.getsize(index_path)
                except OSError:
                    index_before = 0
                os.makedirs(os.path.dirname(base), exist_ok=True)
                off = os.path.getsize(audio_path) if existed_audio else 0
                with open(audio_path, "ab") as fh:
                    fh.write(blob)
                entry = {
                    "off": off,
                    "len": len(blob),
                    # Written by the duplicate-guard path. The loader prefers a
                    # repaired copy over an older, unmarked entry for the same
                    # content in another chapter.
                    "ok": 1,
                    "parts": parts_doc,
                }
                doc = None
                try:
                    with open(index_path, encoding="utf-8") as fh:
                        doc = json.load(fh)
                    if not isinstance(doc, dict) or doc.get("v") != _CACHE_VER:
                        doc = None
                except (OSError, ValueError):
                    doc = None
                if doc is None:
                    doc = {"v": _CACHE_VER, "voice": voice, "book": book,
                           "ch": int(ch), "sr": int(sr), "items": {}}
                doc.setdefault("items", {})[h] = entry
                tmp = index_path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(doc, fh, separators=(",", ":"))
                os.replace(tmp, index_path)
                index_after = os.path.getsize(index_path)
            except (OSError, ValueError, TypeError):
                return False

            # Manifest: one transaction per paragraph.
            try:
                audio_rel = os.path.relpath(base, self.root)
                try:
                    audio_bytes = os.path.getsize(audio_path)
                except OSError:
                    audio_bytes = 0
                _upsert_chapter_locked(
                    self._db, book=book, voice=voice, ch=int(ch),
                    audio=audio_rel, audio_bytes=audio_bytes, pieces=None,
                    sr=sr,
                )
                chap = _chapter_id_locked(self._db, book, voice, int(ch))
                self._db.execute(
                    "INSERT OR REPLACE INTO para(voice, hash, chap, off, len,"
                    " parts, ok) VALUES(?, ?, ?, ?, ?, ?, 1)",
                    (voice, h, chap, off, len(blob),
                     _pack_parts(parts_doc)))
                self._db.execute(
                    "UPDATE total SET files = files + ?, bytes = bytes + ?"
                    " WHERE id = 1",
                    ((0 if existed_audio else 1) + (0 if index_before else 1),
                     len(blob) + index_after - index_before))
                self._db.commit()
            except sqlite3.Error:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                return False
            return True

    # -- inventory per book ------------------------------------------------
    def cached_chapters(self, book: str, voice: str) -> list[dict]:
        """List chapter bundles for one book and voice (index seek, no walk)."""
        with self._lock:
            return self._cached_chapters_locked(book, voice)

    def _cached_chapters_locked(self, book: str, voice: str) -> list[dict]:
        self._ensure_ready_locked()
        rows = self._db.execute(
            "SELECT ch, pieces, bytes FROM chapter"
            " WHERE book = ? AND voice = ? AND ver = ? ORDER BY ch",
            (book or "", voice or "", _CACHE_VER),
        ).fetchall()
        return [{"n": int(row[0]), "cached": int(row[1] or 0),
                 "bytes": int(row[2] or 0)} for row in rows]

    def delete_chapter(self, book: str, voice: str, ch) -> dict:
        """Drop one chapter bundle (audio + index) and its manifest rows.

        The panel offers this per chapter: a chapter rendered with a stale
        voice/setting or from a mistranslated text can be re-rendered without
        wiping the whole store. Bundles are self-contained (every paragraph
        has its own byte range in that chapter's audio), so removing both
        files leaves no orphaned pieces behind.

        Cost: one seek + one range delete on ``para(chap)``, never a scan —
        the panel felt a store-wide walk as "the delete button hangs".
        """
        book = book or ""
        voice = voice or ""
        with self._lock:
            self._ensure_ready_locked()
            row = self._db.execute(
                "SELECT id, audio FROM chapter"
                " WHERE book = ? AND voice = ? AND ch = ? AND ver = ?",
                (book, voice, int(ch), _CACHE_VER),
            ).fetchone()
            if row is not None:
                chap, audio_rel = row[0], row[1]
                base = os.path.join(self.root, audio_rel)
            else:
                chap, base = None, self._base(voice, book, ch)
            self._present.pop(os.path.relpath(base, self.root), None)
            freed = 0
            removed = False
            for path in (base + _AUDIO_EXT, base + _INDEX_EXT):
                try:
                    freed += os.path.getsize(path)
                except OSError:
                    pass
                try:
                    os.remove(path)
                    removed = True
                except OSError:
                    pass
            try:
                if chap is not None:
                    self._db.execute("DELETE FROM para WHERE chap = ?", (chap,))
                    self._db.execute("DELETE FROM chapter WHERE id = ?", (chap,))
                self._db.execute(
                    "UPDATE total SET files = max(0, files - ?),"
                    " bytes = max(0, bytes - ?) WHERE id = 1",
                    (2 if removed else 0, freed))
                self._db.commit()
            except sqlite3.Error:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
        return {"ch": int(ch), "deleted": removed, "bytes": freed}

    def clear(self) -> dict:
        """Delete every bundle (and stray file) and empty the manifest.

        rm -rf is not an option any more: a second process may hold the
        manifest open, and on Windows that makes the directory undeletable.
        The manifest file itself stays; only its rows and the bundle files go.
        """
        with self._lock:
            self._ensure_ready_locked()
            self._present.clear()
            try:
                for dirpath, _dirs, names in os.walk(self.root):
                    for name in names:
                        if name == _DB_NAME or name.endswith(("-wal", "-shm")):
                            continue
                        try:
                            os.remove(os.path.join(dirpath, name))
                        except OSError:
                            pass
                self._db.execute("DELETE FROM para")
                self._db.execute("DELETE FROM chapter")
                self._db.execute(
                    "UPDATE total SET files = 0, bytes = 0 WHERE id = 1")
                self._db.commit()
            except sqlite3.Error:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
        return self.stats()


def _pack_parts(parts) -> bytes:
    """Pack ``[[start, end, frames], …]`` as little-endian u32 triplets."""
    flat = []
    for item in parts or []:
        try:
            flat.extend((int(item[0]), int(item[1]), int(item[2])))
        except (TypeError, ValueError, IndexError):
            continue
    if not flat:
        return b""
    return struct.pack("<%dI" % len(flat), *flat)


def _unpack_parts(blob) -> list:
    """Inverse of ``_pack_parts`` (the manifest stores them packed)."""
    if not blob:
        return []
    count = len(blob) // 4
    if count % 3:
        count -= count % 3
    values = struct.unpack("<%dI" % count, blob[:count * 4])
    return [[values[i], values[i + 1], values[i + 2]]
            for i in range(0, count, 3)]


def _upsert_chapter_locked(db, book: str, voice: str, ch: int, audio: str,
                           audio_bytes: int, pieces, sr) -> None:
    """Insert/refresh the ``chapter`` row of one bundle."""
    db.execute(
        "INSERT INTO chapter(book, voice, ch, ver, audio, bytes, pieces, sr,"
        " mtime) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(book, voice, ch, ver) DO UPDATE SET"
        " audio = excluded.audio, bytes = excluded.bytes,"
        " sr = excluded.sr, mtime = excluded.mtime"
        + (", pieces = pieces + 1" if pieces is None else
           ", pieces = excluded.pieces"),
        (book, voice, int(ch), _CACHE_VER, audio, int(audio_bytes),
         1 if pieces is None else int(pieces), float(sr or _SAMPLE_RATE),
         time.time()),
    )


def _chapter_id_locked(db, book: str, voice: str, ch: int):
    row = db.execute(
        "SELECT id FROM chapter WHERE book = ? AND voice = ? AND ch = ?"
        " AND ver = ?", (book or "", voice or "", int(ch), _CACHE_VER),
    ).fetchone()
    return row[0] if row else None


class SynthSlot:
    """One engine instance plus the lock that serializes calls on it.

    ``TTSEngine`` owns one warm instance for playback; a pre-render job asks
    ``synth_slots()`` for several so it can render paragraphs concurrently.
    """

    __slots__ = ("tts", "sr", "lock")

    def __init__(self, tts, sr: float, lock=None):
        self.tts = tts
        self.sr = float(sr)
        self.lock = lock or threading.Lock()


class TTSEngine:
    """Lazy VieNeu-TTS wrapper: warm-up in a thread, serialized synthesis."""

    def __init__(self, cache_dir=None):
        self._lock = threading.Lock()      # one synthesis at a time
        self._state_lock = threading.Lock()
        self._cache = OrderedDict()             # (voice, text) → (wav, segs, bytes)
        self._cache_lock = threading.Lock()
        self._cache_bytes = 0
        self._thread = None
        self._tts = None
        self.state = "idle"                # idle | loading | ready | error
        self.error = None
        self.voices = []                   # [{"id", "label", "gender", "region"}]
        self.default_voice = None
        self.load_seconds = None
        # Disk chapter cache — off unless a root is given (webui passes one
        # at startup; tests build engines with a tmp dir or none at all).
        self.disk = TTSChapterCache(cache_dir) if cache_dir else None
        self._book_ctx = None              # (book basename, ch); see note_chapter
        self._job_lock = threading.RLock()  # guards _job + clear/start races
        self._job = None                   # TTSCacheJob, current or last
        # Extra engine instances used only by the pre-render job. A single
        # ONNX session tops out at ~39 chars/s on an i5-12400 whether it gets
        # 3, 6 or 12 intra-op threads (the decode loop is latency-bound), so
        # throughput comes from running several instances: 2 → ~57 chars/s,
        # 3 → ~63. They are built lazily and never touched by playback.
        try:
            self.prefetch_workers = max(
                1, int(os.environ.get("PYTB_TTS_WORKERS", "2") or 2))
        except ValueError:
            self.prefetch_workers = 2
        self._synth_factory = None          # set once the real engine loads
        self._slots = []                    # [SynthSlot | None], built on demand
        self._slot_lock = threading.Lock()

    def enable_disk(self, root: str):
        """Attach the chapter disk cache (webui startup)."""
        cache = TTSChapterCache(root)
        cache.warm_async()      # a first run migrates behind the engine load
        self.disk = cache

    # -- lifecycle ---------------------------------------------------------
    def ensure_warm(self):
        """Start the background load once (never blocks the request)."""
        with self._state_lock:
            if self.state in ("loading", "ready"):
                return
            self.state = "loading"
            self._thread = threading.Thread(
                target=self._load, name="tts-warmup", daemon=True
            )
            self._thread.start()

    @staticmethod
    def _build_tts():
        """One VieNeu instance (a pre-render worker gets its own)."""
        from vieneu import Vieneu

        return Vieneu()

    def _load(self):
        started = time.time()
        try:
            tts = self._build_tts()
            voices = []
            for desc, vid in tts.list_preset_voices():
                info = tts._preset_voices.get(vid) or {}
                voices.append(
                    {
                        "id": vid,
                        # preset key = short name ("Hải Đăng"); the first element
                        # is the marketing line ("⭐ Hải Đăng — Nam · Bắc · …")
                        "label": vid or desc,
                        "desc": desc,
                        "gender": info.get("gender"),
                        "region": info.get("region"),
                        "style": info.get("style"),
                    }
                )
            with self._state_lock:
                self._tts = tts
                self._synth_factory = self._build_tts
                self.voices = voices
                available_ids = {item["id"] for item in voices}
                self.default_voice = (
                    _PREFERRED_VOICE
                    if _PREFERRED_VOICE in available_ids
                    else tts._default_voice or (voices[0]["id"] if voices else None)
                )
                self.load_seconds = round(time.time() - started, 1)
                self.state = "ready"
                self.error = None
        except Exception as e:  # noqa: BLE001
            with self._state_lock:
                self.state = "error"
                self.error = f"{type(e).__name__}: {e}"

    def status(self) -> dict:
        with self._state_lock:
            return {
                "state": self.state,
                "error": self.error,
                "load_seconds": self.load_seconds,
                "voices": list(self.voices),
                "default": self.default_voice,
            }

    # -- synthesis ---------------------------------------------------------
    def _cache_get(self, key):
        with self._cache_lock:
            hit = self._cache.get(key)
            if hit is not None:
                self._cache.move_to_end(key)
                return hit[0], hit[1]
            return None

    def _cache_put(self, key, wav, segs, size=None):
        if size is None:
            size = len(wav)
        if size > _CACHE_MAX_BYTES // 4:   # one giant item must not evict all
            return
        with self._cache_lock:
            self._cache[key] = (wav, segs, size)
            self._cache.move_to_end(key)
            self._cache_bytes += size
            while self._cache and (
                len(self._cache) > _CACHE_MAX_ENTRIES
                or self._cache_bytes > _CACHE_MAX_BYTES
            ):
                _k, dropped = self._cache.popitem(last=False)
                self._cache_bytes -= dropped[2]

    def _session(self, voice):
        """Resolve ``(tts, sample_rate, voice)`` for a request; raises
        RuntimeError when the engine is not ready and falls back to the
        default voice for unknown presets."""
        with self._state_lock:
            tts = self._tts
            ready = self.state == "ready"
            default = self.default_voice
            known = {v["id"] for v in self.voices}
        if not ready or tts is None:
            raise RuntimeError(f"tts not ready (state={self.state})")

        if voice not in known:  # unknown/None preset → fall back to the default
            voice = default
        voice = voice or default
        sr = float(getattr(tts, "sample_rate", _SAMPLE_RATE))
        return tts, sr, voice

    def synth_slots(self, count: int, voice) -> list:
        """``count`` engines for a pre-render job (the warm one first).

        Extra instances are built on first use and kept; a failure to build one
        just yields fewer slots. Playback keeps using the warm instance alone.
        """
        with self._state_lock:
            tts = self._tts
            ready = self.state == "ready"
            factory = self._synth_factory
            default = self.default_voice
        if not ready or tts is None:
            raise RuntimeError(f"tts not ready (state={self.state})")
        voice = voice or default
        with self._state_lock:
            known = {v["id"] for v in self.voices}
        if voice not in known:
            voice = default
        slots = [SynthSlot(tts, getattr(tts, "sample_rate", _SAMPLE_RATE),
                           self._lock)]
        if factory is None:
            return slots
        for index in range(1, max(1, int(count))):
            slot = self._extra_slot(index, factory)
            if slot is not None:
                slots.append(slot)
        return slots

    def _extra_slot(self, index: int, factory):
        with self._slot_lock:
            while len(self._slots) < index:
                self._slots.append(None)
            slot = self._slots[index - 1]
            if slot is not None:
                return slot
            logging.info("TTS pre-render: loading engine #%d", index + 1)
            try:
                tts = factory()
            except Exception as e:  # noqa: BLE001 — fall back to fewer workers
                logging.warning("TTS pre-render: extra engine failed: %s", e)
                return None
            slot = SynthSlot(tts, getattr(tts, "sample_rate", _SAMPLE_RATE))
            self._slots[index - 1] = slot
            return slot

    def _render_piece(self, part: str, voice, tts, sr: float, lock=None):
        """Synthesize one split piece → audio samples (list/ndarray).

        Memoized in the piece LRU (so repeated playback re-uses renders);
        silence fallback for text the model cannot read (a 0-frame WAV would
        stop the browser session, a punctuation-only piece would turn into
        junk speech); one extra-copy retry.

        ``lock`` serializes calls on one engine instance: playback passes the
        shared ``self._lock``, a pre-render worker its own slot lock.
        """
        key = (voice, "p", part)
        hit = self._cache_get(key)
        if hit is not None:
            return hit[0]

        wav = None
        with (lock or self._lock):
            if any(c.isalnum() for c in part):
                wav = tts.infer(part, voice=voice)
                if float(len(wav)) / sr < _MIN_AUDIO_SEC:
                    # Unreadable text → no phonemes → a 0-frame WAV the
                    # browser cannot decode (it would stop the session).
                    wav = None
                elif _suspects_extra_copy(part, float(len(wav)) / sr):
                    # Model occasionally speaks a phrase one time more than
                    # the text (free-running copy). A fresh sample almost
                    # never repeats the mistake — take it when it's clean,
                    # else keep the shorter of the two. Very short clauses
                    # need a tight frame budget: the model will happily use
                    # a generous cap to speak the same words twice.
                    alt = _infer_with_cap(tts, part, voice,
                                          _retry_frame_cap(part))
                    alt_sec = float(len(alt)) / sr
                    if (alt_sec >= _MIN_AUDIO_SEC
                            and (not _suspects_extra_copy(part, alt_sec)
                                 or len(alt) < len(wav))):
                        wav = alt
        if wav is None:
            # Nothing to pronounce ("……", Chinese, lone "?") → a proportional
            # pause instead of letting the model invent speech. Never cached:
            # zeros rebuild in ~0 ms and an unreadable 6000-char span would
            # otherwise park a hundreds-of-MB silence file on disk.
            import numpy as np

            secs = max(len(part) * _SILENCE_SEC_PER_CHAR, _SILENCE_MIN)
            return np.zeros(int(secs * sr), dtype=np.float32)
        # Cache stores samples (not WAV bytes): size = bytes, ≈4B/sample.
        size = int(getattr(wav, "nbytes", None) or len(wav) * 4)
        self._cache_put(key, wav, None, size=size)
        return wav

    def note_chapter(self, path: str, ch) -> None:
        """Remember the chapter the reader just opened: paragraphs rendered
        while it is active are bundled into that chapter's cache files."""
        try:
            ch = int(ch)
        except (TypeError, ValueError):
            return
        book = os.path.basename(path or "")
        if book and ch > 0:
            self._book_ctx = (book, ch)

    def _save_item(self, voice, text: str, pieces, samples, sr: float,
                   book=None, ch=None) -> None:
        """Write-through one finished paragraph to the disk bundle.

        Uses the current chapter noted by the reader unless the caller
        (the batch job) names one. Silent-only items are skipped — their
        zeros rebuild in ~0 ms and an unreadable 6000-char span would
        otherwise park a silent MP3 on disk. Never raises."""
        import numpy as np

        d = self.disk
        if d is None or not any(np.asarray(x).any() for x in samples):
            return
        if not book or not ch:
            ctx = self._book_ctx
            if ctx is None:
                return                    # nothing open → nothing to file
            book, ch = ctx
        try:
            d.put_item(voice, book, ch, text, pieces, samples, sr)
        except Exception:  # noqa: BLE001 — the cache never breaks playback
            pass

    def synthesize(self, text: str, voice=None):
        """Return ``(wav_bytes, segs)`` — segs maps audio time onto the
        collapsed text as ``[[start_c, end_c, t_seconds], …]`` for
        sentence-level highlighting. Raises RuntimeError when not ready."""
        text = _collapse(text)[:MAX_TEXT]
        if not text:
            raise ValueError("empty text")

        tts, sr, voice = self._session(voice)

        hit = self._cache_get((voice, text))
        if hit is not None:
            return hit

        import numpy as np

        pieces = split_for_tts_seg(text)
        wavs = None
        if self.disk is not None:
            wavs = self.disk.get_item(voice, text, len(pieces))
        if wavs is None:
            wavs = [self._render_piece(part, voice, tts, sr)
                    for part, _s, _e in pieces]
            self._save_item(voice, text, pieces, wavs, sr)
        wav = _to_wav(wavs, int(sr))

        segs, t = [], 0.0
        for (_p, s, e), chunk in zip(pieces, wavs):
            segs.append([s, e, round(t, 3)])
            t += float(np.asarray(chunk).size) / sr + _GAP_SECS

        self._cache_put((voice, text), wav, segs)
        return wav, segs

    def synthesize_stream(self, text: str, voice=None):
        """Yield ``(header, wav_bytes)`` per split piece as soon as it is
        rendered — the streaming playback path.

        header = ``{i, s, e, d, sr, final}`` where ``s``/``e`` are char
        offsets in the collapsed text (for sentence highlighting) and
        ``final`` marks the last piece of the paragraph. Raises
        RuntimeError/ValueError before the first yield. A paragraph that is
        already in the disk bundle is served from it (no model call); a
        freshly rendered one is written through to the bundle once its last
        frame has been sent.
        """
        text = _collapse(text)[:MAX_TEXT]
        if not text:
            raise ValueError("empty text")

        tts, sr, voice = self._session(voice)
        pieces = split_for_tts_seg(text)
        n = len(pieces)

        cached = None
        if self.disk is not None:
            cached = self.disk.get_item(voice, text, n)
        if cached is not None:
            for idx, (_part, s, e) in enumerate(pieces):
                chunk = cached[idx]
                header = {
                    "i": idx, "s": s, "e": e,
                    "d": round(len(chunk) / sr, 3),
                    "sr": int(sr),
                    "final": idx == n - 1,
                }
                yield header, _to_wav([chunk], int(sr))
            return

        import numpy as np

        wavs = []
        for idx, (part, s, e) in enumerate(pieces):
            chunk = self._render_piece(part, voice, tts, sr)
            wavs.append(chunk)
            header = {
                "i": idx, "s": s, "e": e,
                "d": round(len(chunk) / sr, 3),
                "sr": int(sr),
                "final": idx == n - 1,
            }
            yield header, _to_wav([chunk], int(sr))

        # After the final frame the server resumes this generator to finish
        # the response — the moment to write the paragraph through to disk.
        # (A client that disconnects early raises GeneratorExit at a yield,
        # so half-heard paragraphs are never bundled.)
        self._save_item(voice, text, pieces, wavs, sr)

    # -- disk cache management (pre-render whole chapters) -----------------
    @staticmethod
    def piece_plan(text: str):
        """The pieces the streaming path will synthesize for one item text —
        exactly what playback asks for, so cache keys line up."""
        return split_for_tts_seg(_collapse(text)[:MAX_TEXT])

    def resolve_voice(self, voice):
        """``None``/unknown preset → default, mirroring ``_session``; usable
        while the model is still loading (cache keys are voice-bound)."""
        with self._state_lock:
            default = self.default_voice
            known = {v["id"] for v in self.voices}
        if not voice:
            return default
        if known and voice not in known:
            return default
        return voice

    def cache_status(self) -> dict:
        with self._job_lock:
            job = self._job
        return {
            "job": job.status() if job is not None else None,
            "disk": self.disk.stats() if self.disk is not None else None,
        }

    def start_cache(self, doc, voice, ch_from: int, chapters: int,
                    book: str = "", workers: int | None = None,
                    follow: bool = False, is_finished=None) -> dict:
        """Start the background pre-render job; returns its first status.

        The range is accepted as asked — nothing is validated up front. While
        the job runs it checks each chapter just before rendering it and, when
        that chapter has no translation yet, waits for the running translation
        job to reach it (see ``TTSCacheJob``).

        ``follow=True`` is the live pre-render started by a translation job:
        ``chapters=0`` means "to the end of the book", the engine count is
        fixed, and chapters are queued as the translator finishes them.

        Raises RuntimeError while the model is not ready, ValueError when the
        disk cache is disabled or another job is already running.
        """
        if self.disk is None:
            raise ValueError("disk cache disabled")
        with self._job_lock:
            job = self._job
            if job is not None and job.state == "running":
                raise ValueError("a cache job is already running")
            voice = self.resolve_voice(voice)
            self._session(voice)          # RuntimeError while not ready
            job = TTSCacheJob(self, doc, voice, ch_from, chapters,
                              book=book, workers=workers, follow=follow,
                              is_finished=is_finished)
            self._job = job
        threading.Thread(target=job.run, name="tts-cache", daemon=True).start()
        return job.status()

    def stop_cache(self) -> dict:
        with self._job_lock:
            job = self._job
        if job is not None and job.state == "running":
            job.stop()
        return self.cache_status()

    def inspect_cache(self, doc, ch: int, voice=None) -> dict:
        """Fill state of one chapter: planned pieces vs. bundled paragraphs."""
        voice = self.resolve_voice(voice)
        items = doc.chapter(ch)["items"]
        pieces = cached = chars = cached_chars = 0
        for it in items:
            if not isinstance(it, dict) or it.get("type") != "p":
                continue
            text = _collapse(it.get("text") or "")[:MAX_TEXT]
            plan = self.piece_plan(text)
            if not plan:
                continue
            size = sum(len(part) for part, _s, _e in plan)
            pieces += len(plan)
            chars += size
            if self.disk is not None and self.disk.has_item(
                    voice, text, len(plan)):
                cached += len(plan)
                cached_chars += size
        return {"ch": ch, "voice": voice, "pieces": pieces, "cached": cached,
                "chars": chars, "cached_chars": cached_chars}

    def delete_cached_chapter(self, doc, ch: int, voice=None) -> dict:
        """Remove one chapter from the disk cache (see
        ``TTSChapterCache.delete_chapter``)."""
        if self.disk is None:
            raise ValueError("disk cache disabled")
        voice = self.resolve_voice(voice)
        book = os.path.basename(getattr(doc, "path", "") or "")
        if not 1 <= int(ch) <= len(doc.chapters):
            raise ValueError(f"chapter {ch} out of range (1..{len(doc.chapters)})")
        result = self.disk.delete_chapter(book, voice, int(ch))
        result["voice"] = voice
        # Deliberately no `chapters` here: rebuilding that listing walks every
        # index file in the store (~4 s on a large cache). The panel drops the
        # row locally and refetches the list when it really needs it.
        return result

    def inspect_chapters(self, doc, voice=None) -> dict:
        """Return cache coverage for every chapter in a book."""
        voice = self.resolve_voice(voice)
        chapters = []
        for ch, meta in enumerate(doc.chapters, 1):
            data = self.inspect_cache(doc, ch, voice)
            chapters.append({
                "n": ch,
                "title": meta.get("title") or f"Chương {ch}",
                "pieces": data["pieces"],
                "cached": data["cached"],
                "chars": data["chars"],
                "cached_chars": data["cached_chars"],
            })
        return {"voice": voice, "chapters": chapters}

    def cached_chapters(self, doc, voice=None) -> dict:
        voice = self.resolve_voice(voice)
        book = os.path.basename(getattr(doc, "path", "") or "")
        chapters = self.disk.cached_chapters(book, voice) if self.disk else []
        return {"voice": voice, "chapters": chapters}

    def clear_cache(self) -> dict:
        if self.disk is None:
            raise ValueError("disk cache disabled")
        with self._job_lock:
            job = self._job
            if job is not None and job.state == "running":
                raise ValueError("a cache job is running")
            self.disk.clear()
            self._job = None
        return self.cache_status()


class TTSCacheJob:
    """Pre-render a chapter range into the disk cache (one MP3 + one index
    file per chapter).

    Runs on its own thread; the single instance lives on ``TTSEngine``
    (``start_cache``/``stop_cache``/``cache_status``). Synthesis goes through
    ``TTSEngine._render_piece`` — the same serialized lock as live playback —
    so a job and read-aloud coexist: playback waits at most one piece, and
    every finished paragraph lands in the bundle the moment it completes.
    Paragraphs already bundled are counted without rendering, so re-running
    a chapter is instant.
    """

    def __init__(self, engine, doc, voice, ch_from: int, chapters: int,
                 book: str = "", workers: int | None = None,
                 follow: bool = False, is_finished=None):
        """*workers*: ``None`` = the engine default, ``0`` = auto-scale,
        ``n`` = exactly ``n`` engine instances.

        *follow* turns the job into the live pre-render of a translation job
        (see ``_run_follow``): chapters enter the work queue as the translator
        finishes them, and every engine instance pulls from one shared queue, so
        a finished chapter is never left waiting behind another engine's
        chapter. ``chapters=0`` then means "to the end of the book" and
        *is_finished* is polled to know that no chapter can arrive any more."""
        self.engine = engine
        self.doc = doc
        self.voice = voice
        # basename, for bundle naming + the panel hint
        self.book = book or os.path.basename(getattr(doc, "path", "") or "")
        self.follow = bool(follow)
        self.is_finished = is_finished
        self.ch_from = ch_from
        if self.follow and not chapters:
            chapters = max(1, len(getattr(doc, "chapters", []) or []) - ch_from + 1)
        self.chapters = chapters
        self.state = "running"            # running | done | stopped | error
        self.error = None
        self.started = time.time()
        self.finished = None
        self._plock = threading.Lock()    # progress fields, read by requests
        self.ch_now = ch_from             # chapter being rendered now
        self._active = {}                 # slot number -> what it renders now
        self.ch_done = 0
        self.pieces_done = 0              # pieces completed in ch_now
        self.pieces_total = 0             # pieces of ch_now (exact once built)
        self.chars_done = 0
        self.chars_total = self._estimate(ch_from, ch_from + chapters)
        self.rate = 0.0                   # chars/second of real synthesis
        self._synth_t = 0.0
        self._synth_c = 0
        self._synth_wall0 = None          # first synthesis start (rate base)
        self.auto = workers == 0          # scale with the size of each chapter
        default_workers = max(1, int(getattr(engine, "prefetch_workers", 1) or 1))
        # A follow job keeps a *fixed* number of engines: it is fed chapters as
        # they are translated, so scaling per chapter would load and unload
        # instances all the time. Unset means the engine default (3 with the
        # translation job, which asks for it explicitly).
        if self.follow and not workers:
            workers = max(1, int(default_workers))
        self.max_workers = default_workers if not workers else int(workers)
        # Engine instances used in parallel. A fixed count is known up front;
        # auto starts at one and grows per chapter (see _target_workers).
        self.workers = 1 if self.auto else self.max_workers
        self._stop = threading.Event()
        # A chapter with no translation yet is waited for, not refused: the
        # translation job writes its output chapter by chapter, so it usually
        # catches up long before the pre-render arrives. Everything below is
        # tuned by tests (poll_interval) and by PYTB_TTS_WAIT otherwise.
        try:
            self.wait_timeout = max(
                30.0, float(os.environ.get("PYTB_TTS_WAIT", "900") or 900))
        except ValueError:
            self.wait_timeout = 900.0
        self.poll_interval = 5.0          # seconds between "translated yet?"
        self.waiting_chapter = None       # chapter the job is waiting on
        self.skipped_chapters = []        # untranslated chapters given up on
        self._next_ch = ch_from           # follow mode: first chapter not yet taken
        self._batch_chs = []              # follow mode: chapters in the batch
        self._frontier_hint = None        # follow mode: last seen checkpoint hint
        self._frontier_moved = time.time()

    def _estimate(self, n_from: int, n_to: int) -> int:
        """Spine char counts for ``[n_from, n_to)`` — refined with exact
        per-chapter totals as the job builds them."""
        total = 0
        for n in range(n_from, n_to):
            try:
                total += int(self.doc.chapters[n - 1].get("chars") or 0)
            except (IndexError, AttributeError, TypeError, ValueError):
                pass
        return total

    def stop(self):
        self._stop.set()

    def run(self):
        eng = self.engine
        try:
            self._prebuild_workers(eng)
            if self.follow:
                self._run_follow(eng)
                return
            for i in range(self.chapters):
                if self._stop.is_set():
                    self.state = "stopped"
                    return
                ch = self.ch_from + i
                if not self._chapter_is_ready(ch):
                    with self._plock:
                        self.waiting_chapter = ch
                    ready = self._wait_for_translation(ch)
                    with self._plock:
                        self.waiting_chapter = None
                    if not ready:
                        with self._plock:
                            self.skipped_chapters.append(ch)
                            self.ch_done += 1
                            # the bar must still reach 100% without this chapter
                            self.chars_total = max(
                                self.chars_done,
                                self.chars_total - int(
                                    self.doc.chapters[ch - 1].get("chars") or 0))
                        logging.info(
                            "TTS pre-render: chapter %d has no translation yet "
                            "— skipped", ch)
                        continue
                items = self._chapter_items(eng, ch)
                exact = sum(len(part) for _text, plan in items
                            for part, _s, _e in plan)
                rest = self._estimate(ch + 1, self.ch_from + self.chapters)
                with self._plock:
                    self.ch_now = ch
                    self.pieces_total = sum(len(plan) for _t, plan in items)
                    self.pieces_done = 0
                    self.chars_total = self.chars_done + exact + rest
                    # Auto-scaling is decided per chapter, from the work that
                    # chapter actually has left.
                    self.workers = self._target_workers(exact)
                if items and not self._render_chapter(eng, ch, items):
                    self.state = "stopped"
                    return
                with self._plock:
                    self.ch_done += 1
            self.state = "done"
        except Exception as e:  # noqa: BLE001 — the outcome must reach the UI
            self.state = "error"
            self.error = f"{type(e).__name__}: {e}"
        finally:
            self.finished = time.time()

    # -- follow mode: pre-render alongside a running translation job --------
    def _run_follow(self, eng) -> None:
        """Render every chapter the translator has finished, as it finishes.

        One shared list of paragraph tasks serves all engine instances, so no
        engine waits for "its" chapter while another finished chapter is
        already available. Chapters are taken strictly in order and the scan
        stops at the first untranslated one, which is what keeps the
        pre-render behind the translation.
        """
        while not self._stop.is_set():
            tasks = self._next_batch(eng)
            batch = list(self._batch_chs)
            if batch:
                self._next_ch = batch[-1] + 1
                with self._plock:
                    self.waiting_chapter = None
            if tasks:
                if not self._render_tasks(eng, tasks):
                    self.state = "stopped"
                    return
                with self._plock:
                    self.ch_done += len(batch)
                    self.ch_now = batch[-1]
                    self.pieces_done = self.pieces_total
                continue
            if self._next_ch > self.ch_from + self.chapters - 1:
                self.state = "done"
                return
            with self._plock:
                self.waiting_chapter = self._next_ch
            if self._frontier_gave_up(self._next_ch):
                self._skip_chapter(self._next_ch)
                self._next_ch += 1
                continue
            self._stop.wait(self.poll_interval)
        self.state = "stopped"

    def _next_batch(self, eng) -> list:
        """Paragraph tasks of the next already-translated chapters.

        Whole chapters are taken in order; an empty result means the next
        chapter is not translated yet (or the range is exhausted). Chapters
        whose paragraphs are all bundled cost nothing and are reported in
        ``_batch_chs`` so the caller can count them as done.
        """
        voice = self.voice
        ch_to = self.ch_from + self.chapters - 1
        tasks, cover, chars = [], [], 0
        ch = self._next_ch
        while ch <= ch_to and chars < _AUTO_CHARS_FOR_THREE:
            if not self._chapter_known(ch):
                break
            if not self._chapter_is_ready(ch):
                break
            pending = []
            for text, plan in self._chapter_items(eng, ch):
                size = sum(len(part) for part, _s, _e in plan)
                # refresh=False: as in the range job, a pre-render misses on
                # every new paragraph and a full index walk per paragraph
                # would dominate its runtime.
                if (eng.disk is not None
                        and eng.disk.has_item(voice, text, len(plan),
                                              refresh=False)):
                    with self._plock:
                        self.chars_done += size
                    continue
                pending.append((text, plan))
                chars += size
            cover.append(ch)
            tasks.extend((ch, text, plan) for text, plan in pending)
            ch += 1
        self._batch_chs = cover
        if tasks:
            with self._plock:
                self.pieces_total = sum(len(plan) for _c, _t, plan in tasks)
                self.pieces_done = 0
                self.ch_now = cover[0]
                self.chars_total = max(self.chars_total,
                                       self.chars_done + chars)
        return tasks

    def _chapter_known(self, ch) -> bool:
        """True when the spine has chapter ``ch`` (re-reads a regrown book)."""
        try:
            if ch <= len(self.doc.chapters):
                return True
        except (AttributeError, TypeError):
            return False
        self._reload_doc()
        try:
            return ch <= len(self.doc.chapters)
        except (AttributeError, TypeError):
            return False

    def _chapter_items(self, eng, ch) -> list:
        """``(text, piece plan)`` of every renderable paragraph of a chapter."""
        items = []
        try:
            raw = self.doc.chapter(ch)["items"]
        except (KeyError, IndexError, TypeError, ValueError):
            return items
        for it in raw:
            if not isinstance(it, dict) or it.get("type") != "p":
                continue
            text = _collapse(it.get("text") or "")[:MAX_TEXT]
            plan = eng.piece_plan(text)
            if plan:
                items.append((text, plan))
        return items

    def _frontier_gave_up(self, ch) -> bool:
        """True when chapter ``ch`` can never be translated any more.

        In follow mode the translation job is this process's own run, so its
        "finished" flag is authoritative; otherwise the checkpoint decides (no
        job ever wrote the book, or the finished job stopped before this
        chapter). A chapter that stays untranslated while nothing moves for
        ``wait_timeout`` seconds is given up on as well.
        """
        self._reload_doc()
        if self._chapter_is_ready(ch):
            return False
        if self.is_finished is not None:
            try:
                if self.is_finished():
                    return True
            except Exception:  # noqa: BLE001 — a broken callback must not stall
                pass
        info = checkpoint_info(getattr(self.doc, "path", ""))
        now = time.time()
        hint = None if info is None else info["last_completed"]
        if hint != self._frontier_hint:
            self._frontier_hint, self._frontier_moved = hint, now
        if info is None:
            return True
        if info["completed"] and hint < ch:
            return True
        return now - self._frontier_moved > self.wait_timeout

    def _skip_chapter(self, ch) -> None:
        """Count an unreachable chapter as done and shrink the estimate."""
        size = 0
        try:
            size = int(self.doc.chapters[ch - 1].get("chars") or 0)
        except (IndexError, AttributeError, TypeError, ValueError):
            pass
        with self._plock:
            self.skipped_chapters.append(ch)
            self.ch_done += 1
            self.chars_total = max(self.chars_done, self.chars_total - size)
        logging.info("TTS pre-render: chapter %d has no translation yet "
                     "— skipped", ch)

    def _chapter_is_ready(self, ch) -> bool:
        """True when chapter ``ch`` can be rendered from a translation."""
        ready = getattr(self.doc, "chapter_ready", None)
        if ready is None:                     # test doubles without the check
            return True
        try:
            return bool(ready(ch))
        except Exception:  # noqa: BLE001 — an unreadable chapter is not ready
            return False

    def _reload_doc(self) -> None:
        """Re-open the book so a chapter written since the last check counts.

        ``load_book`` caches by path+mtime, so this is a re-parse only when the
        translation job rewrote the file.
        """
        loader = globals().get("load_book")
        path = getattr(self.doc, "path", "")
        if loader is None or not path:
            return
        try:
            doc = loader(path)
        except Exception:  # noqa: BLE001 — keep the current parse on a bad file
            return
        if doc is not None:
            self.doc = doc

    def _wait_for_translation(self, ch) -> bool:
        """Poll until chapter ``ch`` has a translation; False when it won't.

        Watches the checkpoint rather than a wall-clock deadline: as long as
        the chapter count keeps moving the job keeps waiting (a translation of
        a big chapter takes minutes). It gives up when the chapter cannot
        arrive any more — no checkpoint at all, the finished job never covered
        this chapter, or nothing has changed for ``wait_timeout`` seconds.
        """
        started = time.time()
        last_hint, last_change = None, started
        while not self._stop.is_set():
            self._reload_doc()
            if self._chapter_is_ready(ch):
                return True
            info = checkpoint_info(getattr(self.doc, "path", ""))
            now = time.time()
            if info is None:
                return False                  # no job ever wrote this book
            hint = info["last_completed"]
            if hint != last_hint:
                last_hint, last_change = hint, now
            elif now - last_change > self.wait_timeout:
                logging.info(
                    "TTS pre-render: chapter %d still untranslated after %d s "
                    "without progress — skipped", ch, int(self.wait_timeout))
                return False
            if info["completed"] and hint < ch:
                return False                  # the job ended and never got here
            time.sleep(self.poll_interval)
        return False

    def _prebuild_workers(self, eng) -> None:
        """Load the extra engine instances while chapter 1 renders.

        Otherwise the first chapter that qualifies would stall for the ~9 s
        load with nothing running.
        """
        if self.max_workers <= 1:
            return
        span = self._estimate(self.ch_from, self.ch_from + self.chapters)
        if span < _PARALLEL_MIN_CHARS:
            return

        def build():
            try:
                eng.synth_slots(self.max_workers, self.voice)
            except Exception:  # noqa: BLE001 — the job falls back to one engine
                pass

        threading.Thread(target=build, name="tts-preload", daemon=True).start()

    def _target_workers(self, chapter_chars: int) -> int:
        """How many engines this chapter is worth.

        A fixed ``workers`` value is honoured as asked. Auto picks from the
        measured curve (i5-12400: 1 engine 39 chars/s, 2 → 57, 3 → 63):
        a short chapter stays on one engine rather than pay the ~9 s load, a
        medium one uses two, and only a long chapter gets the third.
        """
        if self.max_workers <= 1:
            return 1
        if not self.auto:
            return self.max_workers
        if chapter_chars < _PARALLEL_MIN_CHARS:
            return 1
        by_cpu = max(1, (os.cpu_count() or 4) // 4 + 1)
        target = 2
        if chapter_chars >= _AUTO_CHARS_FOR_THREE:
            target = 3
        return max(1, min(self.max_workers, _AUTO_WORKERS_CAP, by_cpu, target))

    def _render_chapter(self, eng, ch, items) -> bool:
        """Render one chapter's paragraphs; False when a stop was requested.

        Everything already bundled is counted and skipped. When the chapter has
        enough pending work, paragraphs are spread over several engine
        instances (see ``TTSEngine.synth_slots``) — a single ONNX session leaves
        half the cores idle no matter how many threads it gets.
        """
        voice = self.voice
        todo = []
        for text, plan in items:
            # refresh=False: a pre-render misses on every new paragraph, and
            # re-scanning the whole 18 GB index for each one stalled the job
            # for seconds per paragraph (the panel waited on the same lock).
            if (eng.disk is not None
                    and eng.disk.has_item(voice, text, len(plan), refresh=False)):
                with self._plock:
                    self.pieces_done += len(plan)
                    self.chars_done += sum(len(part)
                                           for part, _s, _e in plan)
                continue
            todo.append((text, plan))
        if not todo:
            return True
        return self._render_tasks(eng, [(ch, text, plan) for text, plan in todo])

    def _render_tasks(self, eng, tasks) -> bool:
        """Render ``(chapter, text, plan)`` tasks over the engine instances.

        The tasks come from one chapter in the range job and from several in
        follow mode; either way a fixed pool of slots pulls from one queue, so
        a slow paragraph never leaves another engine idle.
        """
        voice = self.voice
        if not tasks:
            return True
        pending_chars = sum(len(part) for _ch, _text, plan in tasks
                            for part, _s, _e in plan)
        slots = None
        if pending_chars >= _PARALLEL_MIN_CHARS:
            try:
                slots = eng.synth_slots(self.workers, voice)
            except RuntimeError:
                slots = None
            if slots is not None and len(slots) < 2:
                slots = None
        if slots is None:
            slot = eng.synth_slots(1, voice)[0]
            for piece_no, (ch, text, plan) in enumerate(tasks, 1):
                if not self._render_paragraph(eng, slot, voice, text, plan, ch,
                                              slot_no=1, piece=piece_no,
                                              pieces=len(tasks)):
                    return False
            return True

        slot_no = {id(slot): index + 1 for index, slot in enumerate(slots)}
        free = queue.Queue()
        for slot in slots:
            free.put(slot)

        def render(piece_no, ch, text, plan):
            slot = free.get()
            try:
                return self._render_paragraph(
                    eng, slot, voice, text, plan, ch,
                    slot_no=slot_no[id(slot)], piece=piece_no,
                    pieces=len(tasks),
                )
            finally:
                free.put(slot)

        with concurrent.futures.ThreadPoolExecutor(
                max_workers=len(slots), thread_name_prefix="tts-render") as pool:
            futures = [pool.submit(render, piece_no, ch, text, plan)
                       for piece_no, (ch, text, plan) in enumerate(tasks, 1)]
            for future in futures:
                if not future.result():
                    return False
        return True

    def _set_active(self, slot_no: int, ch, piece=None, pieces=None,
                    chars: int = 0) -> None:
        """Publish what one engine instance is rendering right now.

        The panel names the chapter *and* the paragraph per engine, so two
        engines rendering the same chapter are distinguishable.
        """
        with self._plock:
            if piece is None:
                self._active.pop(slot_no, None)
                return
            self._active[slot_no] = {
                "slot": slot_no,
                "ch": ch,
                "piece": piece,
                "pieces": pieces or 0,
                "chars": chars,
            }

    def _render_paragraph(self, eng, slot, voice, text, plan, ch,
                          slot_no: int = 1, piece: int = 0,
                          pieces: int = 0) -> bool:
        """Synthesize + bundle one paragraph; False when a stop was requested."""
        if self._stop.is_set():
            return False
        chars = sum(len(part) for part, _s, _e in plan)
        self._set_active(slot_no, ch, piece, pieces, chars)
        try:
            return self._render_paragraph_body(eng, slot, voice, text, plan, ch)
        finally:
            self._set_active(slot_no, ch)

    def _render_paragraph_body(self, eng, slot, voice, text, plan, ch) -> bool:
        """Synthesize, bundle and account for one paragraph."""
        started = time.time()
        wavs = []
        for part, _s, _e in plan:
            if self._stop.is_set():
                return False
            wavs.append(eng._render_piece(part, voice, slot.tts, slot.sr,
                                          lock=slot.lock))
            with self._plock:
                self.pieces_done += 1
                self.chars_done += len(part)
        eng._save_item(voice, text, plan, wavs, slot.sr,
                       book=self.book, ch=ch)
        self._note_synth(sum(len(part) for part, _s, _e in plan),
                         time.time() - started)
        return True

    def _note_synth(self, chars: int, seconds: float) -> None:
        """Track throughput in chars per wall-clock second.

        With several engines the sum of per-piece timings would double-count
        overlapping work, so the rate is measured against the wall clock since
        the first synthesis started.
        """
        with self._plock:
            now = time.time()
            if self._synth_wall0 is None:
                self._synth_wall0 = now - max(seconds, 0.0)
            self._synth_c += chars
            self._synth_t = max(now - self._synth_wall0, 1e-6)
            self.rate = self._synth_c / self._synth_t

    def status(self) -> dict:
        with self._plock:
            eta = None
            if self.state == "running" and self.rate > 0:
                eta = int(max(0, self.chars_total - self.chars_done) / self.rate)
            return {
                "state": self.state,
                "error": self.error,
                "book": self.book,
                "ch_from": self.ch_from,
                "chapters": self.chapters,
                "ch_now": self.ch_now,
                "ch_done": self.ch_done,
                "pieces_done": self.pieces_done,
                "pieces_total": self.pieces_total,
                "chars_done": self.chars_done,
                "chars_total": self.chars_total,
                "workers": self.workers,
                "auto_workers": self.auto,
                "max_workers": self.max_workers,
                "active": [self._active[key] for key in sorted(self._active)],
                "waiting_chapter": self.waiting_chapter,
                "skipped_chapters": list(self.skipped_chapters),
                "eta": eta,
                "elapsed": int((self.finished or time.time()) - self.started),
            }


ENGINE = TTSEngine()
