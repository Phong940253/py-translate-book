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


def _tokens(text: str) -> str:
    """Comparison form: no whitespace, no wrappers, no separators.

    NFKC folds full-width punctuation onto ASCII first, so "第1章 钱呢?"
    and "第1章 钱呢？" compare equal — a mirror may write either.
    """
    folded = unicodedata.normalize("NFKC", text or "")
    return re.sub(r"[\s" + re.escape(_WRAPPERS + _SEPARATORS) + r"]+", "", folded)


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
    heading = (heading or "").strip()
    toc_title = (toc_title or "").strip()
    if not heading:
        return toc_title
    stripped = strip_book_prefix(heading, book)
    if toc_title and _tokens(stripped) == _tokens(toc_title):
        return toc_title
    return stripped
