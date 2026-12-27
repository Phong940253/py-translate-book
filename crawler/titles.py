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
#
# 回 and 节 are ordinary words too ("第二节课", "第一回合的较量"), so they only
# count as numbering when something separates them from the title.
_NUMBERING = (
    r"第\s*([0-9０-９零〇一二三四五六七八九十百千两]+)\s*"
    r"(?:章(?!节)|[回节](?=[\s:：、.．]|$))"
)
NUMBER_ONLY_RE = re.compile(r"^\s*" + _NUMBERING)
_OUTER_NUMBER_RE = re.compile(r"^第\s*([0-9０-９]+)\s*[章回节]\s+")
_TOC_NUMBER_RE = re.compile(r"^\s*" + _NUMBERING + r"\s*")
_CN_DIGITS = {c: i for i, c in enumerate("零一二三四五六七八九")} | {"〇": 0, "两": 2}
_CN_UNITS = {"十": 10, "百": 100, "千": 1000}


def _tokens(text: str) -> str:
    """Comparison form: no whitespace, no wrappers, no separators.

    NFKC folds full-width punctuation onto ASCII first, so "第1章 钱呢?"
    and "第1章 钱呢？" compare equal — a mirror may write either.
    """
    folded = unicodedata.normalize("NFKC", text or "")
    return re.sub(r"[\s" + re.escape(_WRAPPERS + _SEPARATORS) + r"]+", "", folded)


def _to_int(number: str) -> int:
    """``"12"``, ``"１２"`` or ``"十二"`` as an integer."""
    folded = unicodedata.normalize("NFKC", number)
    if folded.isdigit():
        return int(folded)
    if not any(ch in _CN_UNITS for ch in number):  # "一二三" read digit by digit
        return int("".join(str(_CN_DIGITS.get(ch, ch)) for ch in number))
    total = digit = 0
    for ch in number:
        if ch in _CN_UNITS:
            total += (digit or 1) * _CN_UNITS[ch]
            digit = 0
        else:
            digit = _CN_DIGITS.get(ch, 0)
    return total + digit


def chapter_number(title: str) -> int | None:
    """N of a leading "第N章", or ``None`` for an unnumbered title."""
    m = NUMBER_ONLY_RE.match(title or "")
    return _to_int(m.group(1)) if m else None


def same_chapter(a: str, b: str) -> bool:
    """Whether two catalogue titles can name the same chapter.

    Mirrors truncate, re-punctuate and renumber titles, so an equal number or
    an equal text is enough; a different number *and* a different text is not.
    """
    a, b = drop_duplicate_numbering(a or ""), drop_duplicate_numbering(b or "")
    na, nb = chapter_number(a), chapter_number(b)
    if na is not None and na == nb:
        return True
    ta = "" if na is not None and not _TOC_NUMBER_RE.sub("", a) else _tokens(without_numbering(a))
    tb = "" if nb is not None and not _TOC_NUMBER_RE.sub("", b) else _tokens(without_numbering(b))
    if not ta or not tb:
        return False
    if ta == tb:
        return True
    short, long = sorted((ta, tb), key=len)
    return (na is None or nb is None) and len(short) >= 4 and long.startswith(short)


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
        rest = title[m.end() :] if m else ""
        inner = NUMBER_ONLY_RE.match(rest)
        # Without a title behind it the inner form *is* the title ("第3章 第二节").
        if not inner or not rest[inner.end() :].strip():
            return title
        # "第3章 第一章的结局" talks about chapter one, it is not numbered so.
        if (_to_int(inner.group(1)) != _to_int(m.group(1))
                and not rest[inner.end()].isspace()):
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
    # The name must be set off by something, or be followed by the numbering:
    # the chapter "重生归来" of a book called "重生" is not a prefixed heading.
    pattern = re.compile(
        r"^[" + re.escape(_WRAPPERS) + r"]*\s*" + re.escape(book)
        + r"(?:[\s" + re.escape(_WRAPPERS) + r":：·|—\-－_、,，]+|(?=第\s*[0-9０-９零〇一二三四五六七八九十百千两]+\s*[章回节]))",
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
    if toc_title and _tokens(heading) in (
        _tokens(toc_title),
        _tokens(_TOC_NUMBER_RE.sub("", toc_title)),
        _tokens(book or "") + _tokens(toc_title),
    ):
        return toc_title
    stripped = strip_book_prefix(heading, book)
    if toc_title and _tokens(stripped) == _tokens(toc_title):
        return toc_title
    if toc_title and stripped and _tokens(stripped) == _tokens(_TOC_NUMBER_RE.sub("", toc_title)):
        # The page only dropped the numbering; the TOC still has it, and a
        # reader that shows "杭州" above "杭州" twice is worse than the prefix.
        return toc_title
    if (toc_title and chapter_number(stripped) is not None
            and _tokens(toc_title).startswith(_tokens(stripped))):
        # A numbered heading cut short ("第5章 A" of "第5章 A-B计划").
        return toc_title
    return stripped
