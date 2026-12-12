# -*- coding: utf-8 -*-
"""Chapter headings as the source *table of contents* writes them.

Some mirrors put the book name in the chapter page's own heading:

    h1 = "都重生了谁谈恋爱啊 第1章 钱呢？我的钱呢？"

That heading is what lands on line 1 of ``raw/NNNN.txt``, so it becomes the
chapter title in the EPUB — the reader then shows the book name above all 756
chapters, and every translation job pays for those characters again.

The table of contents in ``chapters.json`` always carries the clean numbering
("第1章 钱呢？我的钱呢？"), so the heading only has to be reduced to it: drop a
leading book name (with or without 《》 or a separator), and prefer the TOC
title whenever the remainder says the same thing.
"""

from __future__ import annotations

import re
import unicodedata

_WRAPPERS = "《》〈〉【】[]()（）"
_SEPARATORS = " \t:：·|—-－_、,，.。"

# The table of contents writes the source's own numbering in front of the
# title ("第12章 杭州"). Some mirrors drop exactly that on the chapter page, so
# a heading equal to the TOC title minus this prefix is the same chapter — and
# the numbered form is the one worth keeping.
_NUMBER_RE = re.compile(r"^第\s*[0-9０-９零一二三四五六七八九十百千两]+\s*[章回节]")
_OUTER_NUMBER_RE = re.compile(r"^第\s*[0-9０-９]+\s*[章回节]\s+")
_TOC_NUMBER_RE = re.compile(
    r"^\s*第\s*[0-9０-９零一二三四五六七八九十百千两]+\s*[章回节]\s*"
)


def _tokens(text: str) -> str:
    """Comparison form: no whitespace, no wrappers, no separators.

    NFKC folds full-width punctuation onto ASCII first, so "第1章 钱呢?"
    and "第1章 钱呢？" compare equal — a mirror may write either.
    """
    folded = unicodedata.normalize("NFKC", text or "")
    return re.sub(r"[\s" + re.escape(_WRAPPERS + _SEPARATORS) + r"]+", "", folded)


def without_numbering(title: str) -> str:
    """``title`` without its leading "第N章 " (unchanged when it has none).

    Used to recognise a heading the mirror repeated into the chapter body
    without the catalogue's numbering: body "六一书单推荐" under the title
    "第419章 六一书单推荐".
    """
    stripped = _TOC_NUMBER_RE.sub("", title or "").strip()
    return stripped or (title or "")


def drop_duplicate_numbering(title: str) -> str:
    """``title`` without a numbering prefix that sits in front of another one.

    xszj (book 37677) numbers its catalogue itself while the author also
    numbered part of the book in Chinese numerals, so the same entry reads
    "第11章 第十一章 磨了一中午的剑身". The author's own form is the one the
    page heading carries, so the outer numbering is the one to drop.
    """
    while True:
        m = _OUTER_NUMBER_RE.match(title or "")
        if not m or not _NUMBER_RE.match(title[m.end() :]):
            return title
        title = title[m.end() :]


def strip_book_prefix(heading: str, book: str) -> str:
    """``heading`` without a leading copy of ``book``.

    Returned unchanged when the heading does not start with the book name, and
    when removing it would leave nothing behind — a heading that *is* the book
    name has no chapter title to keep, and an empty title loses information.
    """
    heading = (heading or "").strip()
    book = (book or "").strip()
    if not heading or not book:
        return heading
    pattern = re.compile(
        r"^[" + re.escape(_WRAPPERS) + r"]*\s*" + re.escape(book) + r"\s*["
        + re.escape(_WRAPPERS) + r"]*[\s:：·|—\-－_、,，]*",
    )
    rest = pattern.sub("", heading, count=1).strip()
    return rest or heading


def clean_chapter_title(heading: str, book: str, toc_title: str = "") -> str:
    """The title to store for one chapter.

    ``heading`` is what the chapter page says, ``toc_title`` what the table of
    contents says. The TOC form wins when both describe the same chapter: its
    numbering is the source's own and it never carries the book name. A heading
    that says something else (a renamed chapter, an author's note) is still kept,
    minus the book-name prefix.
    """
    heading = drop_duplicate_numbering((heading or "").strip())
    toc_title = drop_duplicate_numbering((toc_title or "").strip())
    if not heading:
        return toc_title
    stripped = strip_book_prefix(heading, book)
    if toc_title and _tokens(stripped) == _tokens(toc_title):
        return toc_title
    if toc_title and stripped and _tokens(stripped) == _tokens(_TOC_NUMBER_RE.sub("", toc_title)):
        # The page only dropped the numbering; the TOC still has it, and a
        # reader that shows "杭州" above "杭州" twice is worse than the prefix.
        return toc_title
    return stripped
