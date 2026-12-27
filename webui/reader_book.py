"""Book parsing: OPF and navigation, the lazy chapter loader, search,
and the zip resources (CSS, images, fonts)."""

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

from pytb.checkpoint import chapter_done, checkpoint_info
from webui.books import is_translation_output

# The NCX/XHTML navigation files are XML; html.parser handles them fine (we only
# read structure) but warns loudly. lxml itself is available for the OPF.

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


def _own_label(li):
    """The entry's own ``<a>`` (or ``<span>``), never one of a nested list."""
    for name in ("a", "span"):
        for tag in li.find_all(name):
            if tag.find_parent("li") is li:
                return tag
    return None


def _walk_ol(ol, map_href, want_type=False):
    """Nested TOC entries from an EPUB3 nav ``<ol>``."""
    nodes = []
    for li in ol.find_all("li", recursive=False):
        # ``<li><span>Part One</span><ol>…``: a heading without a link. Looking
        # for any <a> below would borrow the first child's title and target.
        label = _own_label(li)
        a = label if label is not None and label.name == "a" else None
        title = _collapse(label.get_text(" ", strip=True)) if label is not None else ""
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


def _entries_per_chapter(nodes, counts=None) -> dict:
    """How many entries of a navigation tree point into each chapter."""
    counts = {} if counts is None else counts
    for nd in nodes:
        if nd.get("n"):
            counts[nd["n"]] = counts.get(nd["n"], 0) + 1
        _entries_per_chapter(nd.get("children") or [], counts)
    return counts


def _retitle(nodes, chapters, counts=None):
    """Prefer the document's own (migrated) title over the nav label.

    Not when the document has no title of its own ("Chương 7" is our
    placeholder), and not for one of several sections inside a chapter: they
    would all end up with the chapter's title.
    """
    counts = _entries_per_chapter(nodes) if counts is None else counts
    for nd in nodes:
        if nd.get("n"):
            chapter = chapters[nd["n"] - 1]
            section = nd.get("frag") and counts.get(nd["n"], 0) > 1
            if not nd["title"] or (chapter["titled"] and not section):
                nd["title"] = chapter["title"]
        if nd.get("children"):
            _retitle(nd["children"], chapters, counts)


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
        if chapter_done(checkpoint_info(getattr(self, "path", "")), n):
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
                "titled": bool(title),
                "zip": entry["zip"],
                "chars": chars,
            })

        if not nav_ref:  # the spine may leave the nav out; the manifest may not
            nav_ref = next(
                (e["zip"] for e in manifest.values() if "nav" in e["props"]), None)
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


from webui.reader_page import (  # noqa: F401
    _CACHE,
    _CACHE_LOCK,
    _CACHE_MAX,
    _CH_CACHE_MAX,
    _CSS_IMPORT_RX,
    _CSS_URL_RX,
    _IMG_EXTS,
    _MIME,
    _PLAIN_MAX,
    _RES_URL,
    _SCHEME_RX,
    _build_page,
    _collapse,
    _content_lang,
    _decode,
    _extract_items,
    _normalize_ref,
    _plain_of,
    _quick_scan,
    _sanitize,
    looks_untranslated,
)

# --------------------------------------------------------------------------
# Full-book search (plain-text scan over the spine)
# --------------------------------------------------------------------------


def search_book(doc: BookDoc, query: str, *, max_hits: int = 0,
                per_chapter: int = 8) -> dict:
    """Scan every chapter for ``query`` (case-insensitive).

    Returns ``{query, total, truncated, chapters: [{n, title, count, hits:
    [{off, snip}]}]}`` — snippets carry ~40/60 chars of context with ellipses.
    The client re-finds the match in the rendered chapter itself, so ``off`` is
    only used for ordering.

    There is no total cap: a reader searching a name wants every chapter that
    mentions it, and the old 200-hit limit stopped the scan early, so later
    chapters looked empty ("đã giới hạn"). What is still bounded is how many
    *snippets* are sent per chapter — 8 is enough to recognise the context, and
    every hit is one click away in the chapter itself. `per_chapter=0` sends
    every snippet (measured: 11 261 hits = 2 MB of JSON for "Trần Trứ" in a
    911-chapter book, which is not something to render).
    """
    query = _collapse(query)
    if not query:
        raise ValueError("q is required")
    if len(query) > 200:
        raise ValueError("q too long (max 200)")
    needle = query.casefold()
    max_hits = max(0, int(max_hits))
    per_chapter = max(0, int(per_chapter))
    limit_total = max_hits > 0
    limit_chapter = per_chapter > 0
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
            if not limit_chapter or len(hits) < per_chapter:
                a = max(0, i - 40)
                b = min(len(text), i + len(query) + 60)
                snip = (("…" if a > 0 else "") + text[a:b]
                        + ("…" if b < len(text) else ""))
                hits.append({"off": i, "snip": snip})
            start = i + max(1, len(needle))
            if limit_total and total >= max_hits:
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


def _rewrite_css_urls(css: str, css_dir: str, book_path: str) -> str:
    """Point ``url(...)`` / ``@import`` inside a stylesheet at the resource endpoint.

    The endpoint needs to know the book, and the browser requests exactly what is
    written here, so every URL carries ``path``. Always quoted: a bare value may
    hold spaces, and ``@import`` accepts no bare one at all.
    """

    def repl(m):
        return 'url("' + _css_value(m.group(2).strip(), css_dir, book_path) + '")'

    def imp(m):
        return "@import " + repl(m)

    out = _CSS_URL_RX.sub(repl, css)
    return _CSS_IMPORT_RX.sub(imp, out)


def _css_value(value: str, css_dir: str, book_path: str) -> str:
    if not value or value.startswith("#") or _SCHEME_RX.match(value):
        return value  # fragments and external/data URLs stay as they are
    ref, _ = _normalize_ref(css_dir, value)
    if not ref:
        return value
    return (_RES_URL + "?ref=" + urllib.parse.quote(ref, safe="/")
            + "&path=" + urllib.parse.quote(book_path, safe=""))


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
        data = _rewrite_css_urls(_decode(data), css_dir, path).encode("utf-8")
    return data, mime


