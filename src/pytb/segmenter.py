"""Translate text, not HTML: numbered text-node segments.

The original pipeline cut a chapter on ``<br>``/``</p>``, sent the raw HTML
fragment to the model and compared tag sequences afterwards to detect
corruption.  Every bad result then had to be inspected by hand as HTML.

This module inverts that: the chapter is cut into *text runs* (everything
outside ``<`` ... ``>``), numbered in reading order, and the markup is kept
aside as an ordered list of pieces.  The model sees only numbered text::

    **1** first piece
    **2** second piece

and must return the same numbered list (JSON is still accepted as a fallback
because some models insist on it).  A numbered list is cheaper than JSON, the
line count is visually obvious, and it is what models reproduce most reliably.

Reassembly is a pure substitution of returned text back into the stored markup,
so the HTML cannot be corrupted by the model — no tag is ever sent to it, and a
number that is missing, repeated or extra is detected before anything is
written (see ``parse_segment_output``).

Public API::

    from segmenter import segment_html, build_requests

    doc = segment_html(chapter_html)
    for group in build_requests(doc.translatable):
        payload = build_payload(group)          # "**1** …" lines for the model
        answer = parse_segment_output(out, [s.id for s in group])
    final_html = doc.assemble({1: "Xin chào", 2: "Thế giới"})
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Iterable, Mapping, Sequence

# Tags whose boundaries start a new block of prose.  A request is only ever
# cut at one of these, so inline-tag fragment groups (`<p>he said <em>x</em>
# to me</p>`) always travel in the same request and keep their context.
BLOCK_TAGS = frozenset(
    {
        "address", "article", "aside", "blockquote", "body", "br", "caption",
        "dd", "div", "dl", "dt", "figcaption", "figure", "footer", "h1", "h2",
        "h3", "h4", "h5", "h6", "header", "hr", "html", "li", "main", "nav",
        "ol", "p", "pre", "section", "table", "tbody", "td", "tfoot", "th",
        "thead", "title", "tr", "ul",
    }
)

# Their content is code/CSS, never prose: copied through untouched.
RAW_TEXT_TAGS = frozenset({"script", "style"})

# Request caps. 2000 source characters is ~40 short text segments: the size a
# model still answers with one numbered line per segment (a bigger batch makes
# it drop, merge or renumber lines). Overridable per job / in config.yaml.
DEFAULT_SEGMENT_MAX_CHARS = 2000
DEFAULT_SEGMENT_MAX_SEGMENTS = 80
MAX_REQUEST_CHARS = DEFAULT_SEGMENT_MAX_CHARS
MAX_SEGMENTS_PER_REQUEST = DEFAULT_SEGMENT_MAX_SEGMENTS
# Per-segment cost of the wire format ("**12** " + a newline).
SEGMENT_LINE_OVERHEAD = 16
SEGMENT_JSON_OVERHEAD = SEGMENT_LINE_OVERHEAD   # kept for older callers

# Wire format: one marker line per segment, e.g. ``**1** Translation here``.
SEGMENT_MARKER_OPEN = "**"
SEGMENT_MARKER_CLOSE = "**"

_LETTER_RE = re.compile(r"[^\W\d_]", re.UNICODE)
_TAG_NAME_RE = re.compile(r"<\s*(/?)\s*([A-Za-z][A-Za-z0-9:._-]*)")
_ENTITY_RE = re.compile(
    r"&(?:[A-Za-z][A-Za-z0-9]{1,31}|#\d{1,7}|#[xX][0-9A-Fa-f]{1,6});"
)
_LINE_ID_RE = re.compile(r'^\s*"?(\d{1,7})"?\s*(?:[:=|\t]|->|\))\s*(.*?)\s*,?\s*$')
_FENCE_RE = re.compile(r"^```[a-zA-Z0-9_-]*\s*|\s*```$")
# Marker shapes accepted at the start of a line; group 1 is the id, 2 the text.
_MARKER_PATTERNS = (
    re.compile(r"^\*\*\s*(\d{1,7})\s*[:.\-–]?\s*\*\*\s*(.*)$"),
    re.compile(r"^\[\s*(\d{1,7})\s*\]\s*[:.\-–]?\s*(.*)$"),
    re.compile(r"^#\s*(\d{1,7})\b\s*[:.\-–]?\s*(.*)$"),
    re.compile(r"^(\d{1,7})\s*[.):\-–]\s+(.*)$"),
    re.compile(r"^(\d{1,7})\s*[:=|\t]\s*(.*)$"),
)
_ID_KEYS = ("id", "i", "n", "index", "so", "stt")
_TEXT_KEYS = ("text", "translation", "translated", "vi", "target", "output", "value")


class SegmentMapError(ValueError):
    """The model answer did not map 1:1 onto the requested ids.

    ``missing``/``empty``/``extra``/``duplicates``/``invalid`` carry the
    offending ids so the caller can retry exactly those segments instead of
    the whole request.
    """

    def __init__(
        self,
        message: str,
        missing: list[int] | None = None,
        extra: list[int] | None = None,
        duplicates: list[int] | None = None,
        empty: list[int] | None = None,
        invalid: list[int] | None = None,
        partial: dict[int, str] | None = None,
    ):
        super().__init__(message)
        self.missing = list(missing or [])
        self.extra = list(extra or [])
        self.duplicates = list(duplicates or [])
        self.empty = list(empty or [])
        self.invalid = list(invalid or [])
        # Entries that DID parse cleanly: the caller keeps them and only asks
        # again for the broken ids.
        self.partial = dict(partial or {})

    def retry_ids(self) -> list[int]:
        """Ids that must be requested again (order preserved, no repeats)."""
        seen: set[int] = set()
        ordered: list[int] = []
        for group in (self.missing, self.empty, self.invalid):
            for seg_id in group:
                if seg_id not in seen:
                    seen.add(seg_id)
                    ordered.append(seg_id)
        return ordered


@dataclass
class Segment:
    """One text run of a chapter, in reading order."""

    id: int
    text: str
    translatable: bool = True
    starts_block: bool = False

    @property
    def core(self) -> str:
        """Text without the surrounding indentation/newlines (payload text)."""
        return self.text.strip()

    @property
    def lead(self) -> str:
        stripped = self.text.lstrip()
        return self.text[: len(self.text) - len(stripped)]

    @property
    def trail(self) -> str:
        stripped = self.text.rstrip()
        return self.text[len(stripped):]


@dataclass
class SegmentedHtml:
    """A chapter split into markup pieces and numbered text segments."""

    content: str
    pieces: list[tuple[str, str]] = field(default_factory=list)
    segments: list[Segment] = field(default_factory=list)

    @property
    def translatable(self) -> list[Segment]:
        return [seg for seg in self.segments if seg.translatable]

    def segment(self, seg_id: int) -> Segment | None:
        for seg in self.segments:
            if seg.id == seg_id:
                return seg
        return None

    def assemble(self, translated: Mapping[int, str]) -> str:
        """Rebuild the chapter, substituting *translated* text by id."""
        by_id = {seg.id: seg for seg in self.segments}
        out: list[str] = []
        for kind, value in self.pieces:
            if kind != "seg":
                out.append(value)
                continue
            seg = by_id.get(int(value))
            if seg is None:                      # cannot happen; keep markup safe
                out.append(value)
                continue
            new_text = translated.get(seg.id)
            if new_text is None:
                out.append(seg.text)
            else:
                out.append(f"{seg.lead}{new_text.strip()}{seg.trail}")
        return "".join(out)

    def region_between(
        self, seg_ids: Sequence[int], translated: Mapping[int, str] | None = None
    ) -> tuple[str, str]:
        """Markup region covering *seg_ids*, before and after substitution.

        The live monitor shows this instead of the JSON payload: the real
        ``<span>``/``<p>`` markup a request touched, so a dropped tag is visible
        as a structural diff rather than inferred from the segment text.
        """
        wanted = set(seg_ids)
        by_id = {seg.id: seg for seg in self.segments}
        values = translated or {}
        before: list[str] = []
        after: list[str] = []
        capturing = False
        markup_run: list[str] = []
        for kind, value in self.pieces:
            if kind != "seg":
                if capturing:
                    before.append(value)
                    after.append(value)
                else:
                    markup_run.append(value)
                continue
            seg = by_id.get(int(value))
            if seg is None:
                continue
            if seg.id in wanted:
                if not capturing:
                    prefix = "".join(markup_run)
                    before.append(prefix)
                    after.append(prefix)
                    capturing = True
                before.append(seg.text)
                new_text = values.get(seg.id)
                after.append(
                    seg.text
                    if new_text is None
                    else f"{seg.lead}{new_text.strip()}{seg.trail}"
                )
            elif capturing:
                break                            # first segment outside the group
            markup_run = []
        return "".join(before), "".join(after)


def _tag_end(content: str, start: int) -> int:
    """Index just past the ``>`` that closes the tag at *start* (quote-aware).

    Quotes only mean something inside a real tag: an apostrophe in a comment
    (``<!-- don't -->``) used to swallow the rest of the chapter as markup.
    """
    if content.startswith("<!--", start):
        end = content.find("-->", start + 4)
        return end + 3 if end != -1 else -1
    if content.startswith("<?", start):
        return content.find(">", start) + 1 or -1
    quote = ""
    index = start + 1
    length = len(content)
    while index < length:
        char = content[index]
        if quote:
            if char == quote:
                quote = ""
        elif char in "\"'":
            quote = char
        elif char == ">":
            return index + 1
        index += 1
    return -1


def _tag_info(tag: str) -> tuple[str, bool, bool]:
    match = _TAG_NAME_RE.match(tag)
    if not match:
        return "", False, False
    name = match.group(2).lower()
    closing = bool(match.group(1))
    body = tag.rstrip()
    self_closing = body.endswith("/>")
    return name, closing, self_closing


def _raw_close(content: str, start: int, name: str) -> int:
    match = re.compile(r"</\s*%s\s*>" % re.escape(name), re.IGNORECASE).search(
        content, start
    )
    return match.start() if match else len(content)


def is_translatable(text: str) -> bool:
    """True when *text* carries prose (not only spaces, digits or entities)."""
    if not text:
        return False
    stripped = _ENTITY_RE.sub("", text).strip()
    if not stripped:
        return False
    return bool(_LETTER_RE.search(stripped))


def segment_html(content: str) -> SegmentedHtml:
    """Split *content* into markup pieces plus numbered text segments."""
    pieces: list[tuple[str, str]] = []
    segments: list[Segment] = []
    markup: list[str] = []
    next_id = 1
    starts_block = True
    index = 0
    length = len(content)

    def flush_markup() -> None:
        if markup:
            pieces.append(("markup", "".join(markup)))
            markup.clear()

    while index < length:
        if content[index] == "<":
            end = _tag_end(content, index)
            if end == -1:                       # truncated tag: keep as markup
                markup.append(content[index:])
                break
            tag = content[index:end]
            name, closing, self_closing = _tag_info(tag)
            markup.append(tag)
            index = end
            if name in RAW_TEXT_TAGS and not closing and not self_closing:
                close = _raw_close(content, index, name)
                markup.append(content[index:close])
                index = close
                starts_block = True
                continue
            if name in BLOCK_TAGS:
                starts_block = True
            continue

        next_tag = content.find("<", index)
        if next_tag == -1:
            next_tag = length
        text = content[index:next_tag]
        index = next_tag
        if not is_translatable(text):
            markup.append(text)
            continue

        segment = Segment(
            id=next_id,
            text=text,
            translatable=True,
            starts_block=starts_block,
        )
        next_id += 1
        segments.append(segment)
        flush_markup()
        pieces.append(("seg", str(segment.id)))
        starts_block = False

    flush_markup()
    return SegmentedHtml(content=content, pieces=pieces, segments=segments)


def build_requests(
    segments: Iterable[Segment],
    max_chars: int = MAX_REQUEST_CHARS,
    max_segments: int = MAX_SEGMENTS_PER_REQUEST,
) -> list[list[Segment]]:
    """Group *segments* into requests that respect both caps.

    A request is cut at a block boundary when one fits, so the fragment group
    of one paragraph is never split across two calls.
    """
    pending = [seg for seg in segments if seg.translatable]
    groups: list[list[Segment]] = []
    max_chars = max(500, int(max_chars))
    max_segments = max(1, int(max_segments))

    while pending:
        current: list[Segment] = []
        size = 0
        block_cut = 0
        full = False
        for offset, segment in enumerate(pending):
            cost = len(segment.core) + SEGMENT_LINE_OVERHEAD
            if current and (size + cost > max_chars or len(current) >= max_segments):
                full = True
                # The next paragraph starts here: everything taken so far fits.
                block_cut = offset if segment.starts_block else block_cut
                break
            current.append(segment)
            size += cost
            if segment.starts_block:
                block_cut = offset               # cut *before* this paragraph

        # A paragraph longer than the cap has no boundary to cut at.
        take = (block_cut if full else 0) or len(current)
        groups.append(current[:take])
        pending = pending[take:]

    return groups


def build_payload(segments: Iterable[Segment], *, as_json: bool = False) -> str:
    """One request body: numbered text lines (default) or JSON.

    Numbered lines are the default because they are what models reproduce most
    reliably: one short marker per segment, no braces or quoting to get wrong,
    and the count is visible at a glance (``**1** … `` to ``**N** …``).
    """
    items = list(segments)
    if as_json:
        payload = {
            "segments": [
                {"id": segment.id, "text": segment.core}
                for segment in items
            ]
        }
        return json.dumps(payload, ensure_ascii=False)
    return "\n".join(
        f"{SEGMENT_MARKER_OPEN}{segment.id}{SEGMENT_MARKER_CLOSE} {segment.core}"
        for segment in items
    )


def _json_candidates(text: str) -> Iterable[str]:
    """Substrings of *text* that may be the JSON payload, most likely first."""
    stripped = text.strip()
    if stripped:
        yield stripped

    length = len(text)
    for start, char in enumerate(text):
        if char not in "{[":
            continue
        opening = char
        closing = "}" if char == "{" else "]"
        depth = 0
        quote = ""
        escape = False
        for index in range(start, length):
            current = text[index]
            if escape:
                escape = False
                continue
            if quote:
                if current == "\\":
                    escape = True
                elif current == quote:
                    quote = ""
                continue
            if current in "\"'":
                quote = current
            elif current == opening:
                depth += 1
            elif current == closing:
                depth -= 1
                if depth == 0:
                    yield text[start:index + 1]
                    break


def _value_text(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, dict):
        for key in _TEXT_KEYS:
            if key in value:
                return _value_text(value[key])
        for inner in value.values():
            if isinstance(inner, (str, int, float)):
                return _value_text(inner)
    if isinstance(value, list) and value:
        return _value_text(value[0])
    return ""


def _as_id(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        match = re.search(r"-?\d+", value)
        if match:
            return int(match.group(0))
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _normalize_payload(data) -> tuple[dict[int, str], set[int]]:
    """Accept the shapes a model may plausibly return for a segment request."""
    mapping: dict[int, str] = {}
    duplicates: set[int] = set()

    def add(raw_id, raw_text) -> None:
        seg_id = _as_id(raw_id)
        if seg_id is None:
            return
        if seg_id in mapping and _value_text(raw_text).strip():
            duplicates.add(seg_id)
            return
        mapping[seg_id] = _value_text(raw_text)

    def walk(node) -> None:
        if isinstance(node, dict):
            for key in ("segments", "translations", "items", "data", "result", "results"):
                inner = node.get(key)
                if isinstance(inner, (list, dict)):
                    walk(inner)
                    return
            id_like = [key for key in node if _as_id(key) is not None]
            if id_like and len(id_like) == len(node):
                for key, value in node.items():
                    add(key, value)
                return
            if any(key in node for key in _ID_KEYS):
                seg_id = next(
                    (node[key] for key in _ID_KEYS if key in node), None
                )
                seg_text = next(
                    (node[key] for key in _TEXT_KEYS if key in node), None
                )
                if seg_text is not None:
                    add(seg_id, seg_text)
            return
        if isinstance(node, list):
            for item in node:
                if isinstance(item, dict):
                    walk(item)
                elif isinstance(item, (list, tuple)) and len(item) == 2:
                    add(item[0], item[1])

    walk(data)
    return mapping, duplicates


# The marker we ask for, and the only one honoured in the middle of a line: a
# translation never produces it by accident. ``[12]`` and ``#12`` do occur in
# prose (footnotes, room numbers, years) and only count at the start of a line.
_INLINE_MARKER_RE = re.compile(r"\*\*\s*(\d{1,7})\s*[:.\-–]?\s*\*\*")
_LOOSE_MARKER_RE = re.compile(r"\[\s*(\d{1,7})\s*\]|(?<![\w*])#\s*(\d{1,7})(?![\w])")


def _split_inline(line: str, limit: int) -> list[tuple[int | None, str]] | None:
    """Split a line at strong markers, wherever they are.

    Models join blocks more often than they should: ``…đã chứ**110** Trịnh Hạo
    …`` puts the next marker in the middle of the previous value instead of on
    its own line.  Reading that line as one value duplicates a segment's text
    at the wrong place and leaks ``**110**`` into the finished book, so the
    markers are split out here.  A marker whose id is outside ``1..limit``
    (a chapter number, a year) is dropped instead of being kept as text, which
    is the other way the ``**N**`` prefix used to end up in a chapter.

    Returns ``[(id|None, text)]`` — ``None`` marks text that continues the
    current segment — or ``None`` when the line holds no strong marker.
    """
    marks = list(_INLINE_MARKER_RE.finditer(line))
    if not marks:
        return None
    chunks: list[tuple[int | None, str]] = []
    pos = 0
    current: int | None = None
    for match in marks:
        chunks.append((current, line[pos:match.start()]))
        seg_id = int(match.group(1))
        current = seg_id if 1 <= seg_id <= limit else None
        pos = match.end()
    chunks.append((current, line[pos:]))
    return chunks


def _marker_id(line: str, max_id: int) -> tuple[int, str] | None:
    """``(id, text)`` when *line* starts with a segment marker, else None.

    Accepts the formats models actually produce: ``**3** text``, ``**3:** text``,
    ``[3] text``, ``#3 text``, ``3. text``, ``3) text``, ``3: text``, ``3 - text``.
    A number is only a marker when it is a plausible segment id (``1..max_id``),
    so a translation that happens to start with a year (``1990. Năm đó …``) stays
    text instead of being read as a renumbering.
    """
    stripped = line.strip()
    if not stripped:
        return None
    for pattern in _MARKER_PATTERNS:
        match = pattern.match(stripped)
        if not match:
            continue
        seg_id = int(match.group(1))
        if seg_id < 1 or seg_id > max_id:
            return None
        return seg_id, match.group(2).strip().rstrip("*").strip()
    return None


def _parse_numbered(
    text: str, max_id: int, slack: int = 0
) -> tuple[dict[int, str], set[int], int]:
    """Parse ``**N** text`` answers -> (mapping, duplicates, block count).

    Only ids inside ``1..max_id + slack`` count as markers (a little slack above
    the highest expected id lets a renumbered/duplicated answer be reported as
    an extra instead of being glued into the previous segment as text).  Wrapped
    lines continue the current segment; the first value for an id wins and a
    repeated id is reported as a duplicate.  Prose before the first marker is
    ignored.

    Markers are also recognised in the middle of a line (see ``_split_inline``):
    a model that joins two blocks is then reported as a duplicate instead of
    silently merging two segments into one value.
    """
    mapping: dict[int, str] = {}
    duplicates: set[int] = set()
    blocks = 0
    current: int | None = None
    parts: list[str] = []

    def flush() -> None:
        nonlocal blocks
        if current is None:
            return
        value = " ".join(part for part in parts if part).strip().rstrip("*").strip()
        if not value:
            return
        if current in mapping:
            duplicates.add(current)
            return
        mapping[current] = value
        blocks += 1

    limit = max_id + slack
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("```"):
            continue
        chunks = _split_inline(line, limit)
        if chunks is None:
            # No strong marker: a weak ``3. text`` at the start of a line is
            # still a marker, anything else continues the current segment.
            marker = _marker_id(line, limit)
            if marker is None:
                if current is not None:
                    parts.append(line)
                continue
            flush()
            current, first = marker
            parts = [first]
            continue
        for seg_id, chunk in chunks:
            chunk = chunk.strip()
            if seg_id is None:
                if chunk and current is not None:
                    parts.append(chunk)
                continue
            flush()
            current = seg_id
            parts = [chunk]
    flush()
    return mapping, duplicates, blocks


def _load_payload(
    output: str, expected_ids: Iterable[int] | None = None
) -> tuple[dict[int, str], set[int], int]:
    """Read a model answer -> (mapping, duplicates, block count).

    Numbered lines are parsed first (the format we ask for), JSON is accepted
    as a fallback.  Nothing is raised here: a non-empty answer without numbers
    simply yields an empty mapping, so the caller can report every expected id
    as missing (and retry them) instead of failing without details.
    """
    text = (output or "").strip()
    ids = list(expected_ids or [])
    max_id = max(ids) if ids else 10_000
    slack = len(ids) if ids else 10

    candidates = [text]
    stripped = _FENCE_RE.sub("", text).strip()
    if stripped and stripped != text:
        candidates.insert(0, stripped)

    for candidate in candidates:
        mapping, duplicates, blocks = _parse_numbered(candidate, max_id, slack)
        if mapping:
            return mapping, duplicates, blocks

    for candidate in candidates:
        for chunk in _json_candidates(candidate):
            try:
                data = json.loads(chunk)
            except (ValueError, TypeError):
                continue
            mapping, duplicates = _normalize_payload(data)
            if mapping:
                return mapping, duplicates, len(mapping) + len(duplicates)

    return {}, set(), 0


def _leaks_marker(value: str, loose_ids: set[int]) -> bool:
    """Does a parsed value still hold a segment marker?"""
    return bool(_INLINE_MARKER_RE.search(value)) or any(
        int(match.group(1) or match.group(2)) in loose_ids
        for match in _LOOSE_MARKER_RE.finditer(value)
    )


def parse_segment_output(
    output: str,
    expected_ids: Iterable[int],
) -> dict[int, str]:
    """Parse *output* and validate it maps exactly onto *expected_ids*.

    The contract is checked on three levels, because a model that loses the
    numbers is the failure mode that silently corrupts a book:

    1. every expected id must be present with non-empty, markup-free text;
    2. the answer must contain exactly ``len(expected)`` numbered blocks —
       dropping or repeating a block is a count mismatch even when the ids that
       do appear are valid;
    3. ids outside the request are reported as extras.

    Missing/empty/HTML ids are fatal for those ids (``retry_ids()``), and the
    ids that did parse are kept in ``partial`` so only the broken ones are asked
    for again.  Duplicated or out-of-range ids are never kept: they are exactly
    what a model produces when it restarts its numbering mid-answer, and the
    value it left behind is usually a truncated sentence.  Nothing here loops:
    the caller bounds the retries.
    """
    expected = list(expected_ids)
    mapping, duplicates, blocks = _load_payload(output, expected)

    # An answer written with ``[N]``/``#N`` markers may still join two lines;
    # one that uses ``**N**`` has no reason to, so there they are plain text.
    loose_ids = set() if _INLINE_MARKER_RE.search(output or "") else set(expected)
    values: dict[int, str] = {}
    missing: list[int] = []
    empty: list[int] = []
    invalid: list[int] = []
    for seg_id in expected:
        if seg_id not in mapping:
            missing.append(seg_id)
            continue
        value = mapping[seg_id]
        if not value or not value.strip():
            empty.append(seg_id)
            continue
        if re.search(r"</?[A-Za-z][^>]*>", value):
            invalid.append(seg_id)
            continue
        if _leaks_marker(value, loose_ids):
            # A marker that survived parsing would be printed in the book.
            invalid.append(seg_id)
            continue
        if seg_id in duplicates:
            continue
        values[seg_id] = value

    extra = sorted(set(mapping) - set(expected))
    # Count verification: one numbered block per requested id, no repeats.
    count_mismatch = bool(expected) and (blocks != len(expected) or bool(duplicates))
    if missing or empty or invalid or count_mismatch:
        parts = []
        if count_mismatch:
            parts.append(
                f"expected {len(expected)} numbered blocks, got {blocks}"
            )
        if missing:
            parts.append(f"missing ids: {_preview(missing)}")
        if empty:
            parts.append(f"empty ids: {_preview(empty)}")
        if invalid:
            parts.append(f"ids with markup leftovers: {_preview(invalid)}")
        if extra:
            parts.append(f"unexpected ids: {_preview(extra)}")
        if duplicates:
            parts.append(f"duplicate ids: {_preview(sorted(duplicates))}")
        raise SegmentMapError(
            "model answer does not match the requested segments ("
            + "; ".join(parts)
            + ")",
            missing=missing,
            extra=extra,
            duplicates=sorted(duplicates),
            empty=empty,
            invalid=invalid,
            partial=values,
        )

    return values


def _preview(ids: list[int], limit: int = 12) -> str:
    shown = ", ".join(str(value) for value in ids[:limit])
    if len(ids) > limit:
        shown += f", … (+{len(ids) - limit})"
    return shown
