"""Chapter markup: sanitized XHTML, URL rewriting, the CSP and
the style sheet the reader iframe gets."""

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


# Font faces for the chapter document. @font-face does not cross documents, so
# the iframe needs its own copy of the two faces the app ships (the parent has
# them in frontend/src/fonts.css); the browser still downloads each file once.
_LATIN_RANGE = (
    "U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, U+0304, "
    "U+0308, U+0329, U+2000-206F, U+20AC, U+2122, U+2191, U+2193, U+2212, U+2215, "
    "U+FEFF, U+FFFD"
)
_VIET_RANGE = (
    "U+0102-0103, U+0110-0111, U+0128-0129, U+0168-0169, U+01A0-01A1, U+01AF-01B0, "
    "U+0300-0301, U+0303-0304, U+0308-0309, U+0323, U+0329, U+1EA0-1EF9, U+20AB"
)
_FONT_FACES = "".join(
    '@font-face{font-family:"%s";font-style:%s;font-weight:%s;font-display:swap;'
    'src:url(/fonts/%s.woff2) format("woff2");unicode-range:%s}'
    % (family, style, weight, name, subset)
    for family, style, weight, name, subset in (
        ("Literata", "normal", 400, "literata-latin-400", _LATIN_RANGE),
        ("Literata", "normal", 400, "literata-vietnamese-400", _VIET_RANGE),
        ("Literata", "italic", 400, "literata-latin-400i", _LATIN_RANGE),
        ("Literata", "italic", 400, "literata-vietnamese-400i", _VIET_RANGE),
        ("Literata", "normal", 700, "literata-latin-700", _LATIN_RANGE),
        ("Literata", "normal", 700, "literata-vietnamese-700", _VIET_RANGE),
        ("Be Vietnam Pro", "normal", 400, "be-vietnam-pro-latin-400", _LATIN_RANGE),
        ("Be Vietnam Pro", "normal", 400, "be-vietnam-pro-vietnamese-400", _VIET_RANGE),
        ("Be Vietnam Pro", "normal", 600, "be-vietnam-pro-latin-600", _LATIN_RANGE),
        ("Be Vietnam Pro", "normal", 600, "be-vietnam-pro-vietnamese-600", _VIET_RANGE),
    )
)

# In-page stylesheet: themes/appearance are driven by CSS variables the parent
# sets on <html> of the iframe document; pagination toggles html.pg.
_INJECT_CSS = _FONT_FACES + """
:root{--rd-fg:#1b1e22;--rd-bg:#fff;--rd-size:18px;--rd-lh:1.75;
--rd-fam:"Literata","Cambria","Palatino Linotype","Noto Serif",Georgia,serif;--rd-w:760px;--rd-ls:0px;
--rd-padx:16px;--rd-pad-y:24px;--rd-align:left;--rd-ow:normal;
--rd-gap:0.75;--rd-indent:0px;
--rd-pgw:640px;--rd-pggap:32px}
*{box-sizing:border-box}
html,body{margin:0;padding:0;background:var(--rd-bg);color:var(--rd-fg)}
body{font-family:var(--rd-fam);font-size:var(--rd-size);line-height:var(--rd-lh);
letter-spacing:var(--rd-ls);text-align:var(--rd-align);overflow-wrap:var(--rd-ow);
-webkit-text-size-adjust:100%}
.rd-content{max-width:var(--rd-w);margin:0 auto;padding:20px var(--rd-padx) 72px}
.rd-content>:first-child{margin-top:0}
h1,h2,h3,h4,h5,h6{line-height:1.3;margin:1.1em 0 .6em}
/* Paragraph rhythm is a reading setting, expressed in line-heights: the old gap
   was a fixed 0.8em = 0.45× the line height (15 px against 34 px), which made
   paragraph breaks disappear on a long page. Indentation is opt-in, because
   translated web novels do not use it. */
p{margin:0 0 calc(var(--rd-gap) * var(--rd-lh) * 1em);text-indent:var(--rd-indent)}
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


