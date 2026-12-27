"""Build a Chinese raw EPUB from crawled chapters (one file per chapter)."""

import html
import os
import re
import sys
import zipfile

from ebooklib import epub

_SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from pytb.epub_utils import replace_with_retry  # noqa: E402  (path inserted above)

# Characters XML 1.0 cannot hold; one of them in a title aborts the writer.
_XML_BAD_RE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _clean(text):
    return _XML_BAD_RE.sub("", text or "")


def _chapter_html(title, paragraphs):
    body = [f"<h2>{html.escape(title)}</h2>"]
    for p in paragraphs:
        body.append(f"<p>{html.escape(p)}</p>")
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<!DOCTYPE html>\n"
        '<html xmlns="http://www.w3.org/1999/xhtml" lang="zh-CN">\n'
        "<head><title>" + html.escape(title) + "</title></head>\n"
        "<body>" + "".join(body) + "</body>\n</html>"
    )


def build_epub(book_title, author, chapters, output_path):
    """chapters: list of {title, paragraphs}. Writes output_path (.epub)."""
    book_title, author = _clean(book_title), _clean(author)
    chapters = [
        {"title": _clean(ch["title"]), "paragraphs": [_clean(p) for p in ch["paragraphs"]]}
        for ch in chapters
    ]
    book = epub.EpubBook()
    book.set_identifier(f"ixdzs-{book_title}")
    book.set_title(book_title)
    book.set_language("zh")
    if author:
        book.add_author(author)

    items = []
    for i, ch in enumerate(chapters, 1):
        title = ch["title"] or f"第{i}章"
        item = epub.EpubHtml(
            title=title,
            file_name=f"chap_{i:04d}.xhtml",
            lang="zh",
        )
        item.content = _chapter_html(title, ch["paragraphs"]).encode("utf-8")
        book.add_item(item)
        items.append(item)

    book.toc = items
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav"] + items

    tmp = output_path + ".part"
    # ebooklib hides write errors unless asked not to (and older versions always
    # hide them), so the file is checked before it may replace a good EPUB.
    epub.write_epub(tmp, book, {"raise_exceptions": True})
    with zipfile.ZipFile(tmp) as written:
        names = set(written.namelist())
    lost = [item.file_name for item in items if f"EPUB/{item.file_name}" not in names]
    if lost or "EPUB/nav.xhtml" not in names:
        raise RuntimeError(f"incomplete EPUB, {output_path} left unchanged: {tmp}")
    replace_with_retry(tmp, output_path)
    return output_path
