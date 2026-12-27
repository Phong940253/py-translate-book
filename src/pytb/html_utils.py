import re
from bs4 import BeautifulSoup
from typing import Literal

SplitTag = Literal["<br>", "</p>"]

DEFAULT_SPLIT_TAG: SplitTag = "<br>"
MAX_CHUNK_SIZE = 4000


# Tags around which a line break is only source formatting, not a space.
_BLOCK_TAGS = frozenset(
    "address article aside blockquote body br caption dd div dl dt figcaption "
    "figure footer h1 h2 h3 h4 h5 h6 header hr li main nav ol p pre section "
    "table tbody td tfoot th thead tr ul".split()
)
_LINE_BREAK_RE = re.compile(r"[ \t\r]*\n[ \t\r\n]*")
_TAG_BEFORE_RE = re.compile(r"</?([A-Za-z][A-Za-z0-9]*)[^<>]*>$")
_TAG_AFTER_RE = re.compile(r"</?([A-Za-z][A-Za-z0-9]*)")
# Han, kana, CJK and full-width punctuation: these scripts put no space there.
_CJK_CHAR_RE = re.compile(r"[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef]")


def _join_lines(match: re.Match) -> str:
    """What a line break in the markup stands for: a space, or nothing."""
    text, start, end = match.string, match.start(), match.end()
    if start == 0 or end == len(text):
        return ""
    opened = text.rfind("<", 0, start) if text[start - 1] == ">" else -1
    before = _TAG_BEFORE_RE.match(text[opened:start]) if opened != -1 else None
    after = _TAG_AFTER_RE.match(text, end)
    for tag in (before, after):
        if tag and tag.group(1).lower() in _BLOCK_TAGS:
            return ""
    if _CJK_CHAR_RE.match(text[start - 1]) or _CJK_CHAR_RE.match(text[end]):
        return ""
    return " "


def extract_html_content(soup: BeautifulSoup, split_tag: SplitTag) -> str:
    container = soup.find("body") or soup.find("div")
    if not container:
        return ""

    # Not ``str(child)``: for a text node that drops the escaping (``&lt;b&gt;``
    # became a real tag) and for a comment it drops the ``<!-- -->``.
    content = _LINE_BREAK_RE.sub(_join_lines, container.decode_contents()).strip()

    # Always normalize <br> variants to a single form so re-evaluated split tags
    # (e.g. when a chapter switches from </p> to <br>) still match correctly.
    content = content.replace("<br />", "<br>")
    content = content.replace("<br/>", "<br>")

    return content


def detect_split_tag(soup: BeautifulSoup) -> SplitTag:
    container = soup.find("body") or soup.find("div")
    if not container:
        return DEFAULT_SPLIT_TAG

    content = "".join(str(x) for x in container.contents)
    content_lower = content.lower()

    p_close_count = content_lower.count("</p>")
    br_count = (
        content_lower.count("<br>")
        + content_lower.count("<br/>")
        + content_lower.count("<br />")
    )

    if p_close_count == 0 and br_count == 0:
        return DEFAULT_SPLIT_TAG

    return "</p>" if p_close_count >= br_count else "<br>"


def split_html(
    content: str,
    split_tag: SplitTag = DEFAULT_SPLIT_TAG,
    max_size: int = MAX_CHUNK_SIZE,
) -> list[str]:
    parts = content.split(split_tag)
    chunks: list[str] = []
    buf = ""

    for part in parts:
        candidate = buf + split_tag + part if buf else part
        if len(candidate) > max_size:
            if buf:
                chunks.append(buf + split_tag)
            buf = part
        else:
            buf = candidate

    if buf:
        chunks.append(buf)

    if split_tag == "</p>":
        # Only re-append a closing </p> when the original content actually
        # ended with one. Otherwise the trailing fragment is intentional closing
        # structure (e.g. </section></div>) and appending </p> would corrupt it
        # into malformed markup like </section></div></p>.
        if content.endswith("</p>"):
            chunks = [
                c if c.endswith("</p>") else c + "</p>"
                for c in chunks
            ]
    else:
        if chunks:
            chunks = [
                c if c.endswith("<br>") else c + "<br>"
                for c in chunks[:-1]
            ] + [chunks[-1]]

    return chunks


def split_html_with_metadata(
    content: str,
    split_tag: SplitTag = DEFAULT_SPLIT_TAG,
    max_size: int = MAX_CHUNK_SIZE,
) -> list[dict[str, int | str]]:
    chunks = split_html(content, split_tag=split_tag, max_size=max_size)
    total = len(chunks)

    return [
        {
            "index": index,
            "total": total,
            "text": chunk,
        }
        for index, chunk in enumerate(chunks)
    ]


def assemble_html(chunks: list[str], split_tag: SplitTag) -> str:
    wrapper = "div" if split_tag == "<br>" else "body"

    return f"""<?xml version="1.0" encoding="utf-8"?>
<html>
<{wrapper}>
{''.join(chunks)}
</{wrapper}>
</html>"""
