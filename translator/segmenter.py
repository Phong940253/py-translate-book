"""Translate text, not HTML: numbered text-node segments.

The original pipeline cut a chapter on ``<br>``/``</p>``, sent the raw HTML
fragment to the model and compared tag sequences afterwards to detect
corruption.  Every bad result then had to be inspected by hand as HTML.

This module inverts that: the chapter is cut into *text runs* (everything
outside ``<`` ... ``>``), numbered in reading order, and the markup is kept
aside as an ordered list of pieces.  The model sees only JSON::

    {"segments": [{"id": 1, "text": "..."}, {"id": 2, "text": "..."}]}

and returns the same shape.  Reassembly is a pure substitution of returned
text back into the stored markup, so the HTML cannot be corrupted by the
model — no tag is ever sent to it, and an id that is missing from the answer
is detected before anything is written (see ``parse_segment_output``).

Public API::

    from translator.segmenter import segment_html, build_requests

    doc = segment_html(chapter_html)
    for group in build_requests(doc.translatable):
        payload = build_payload(group)          # JSON string for the model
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

# Request caps. 2000 source characters is ~40 short text segments: a size the
# model can answer with valid JSON reliably (a bigger batch makes it drop,
# merge or renumber ids). Overridable per job / in config.yaml.
DEFAULT_SEGMENT_MAX_CHARS = 2000
DEFAULT_SEGMENT_MAX_SEGMENTS = 80
MAX_REQUEST_CHARS = DEFAULT_SEGMENT_MAX_CHARS
MAX_SEGMENTS_PER_REQUEST = DEFAULT_SEGMENT_MAX_SEGMENTS
SEGMENT_JSON_OVERHEAD = 16

_LETTER_RE = re.compile(r"[^\W\d_]", re.UNICODE)
_TAG_NAME_RE = re.compile(r"<\s*(/?)\s*([A-Za-z][A-Za-z0-9:._-]*)")
_ENTITY_RE = re.compile(
    r"&(?:[A-Za-z][A-Za-z0-9]{1,31}|#\d{1,7}|#[xX][0-9A-Fa-f]{1,6});"
)
_LINE_ID_RE = re.compile(r'^\s*"?(\d{1,7})"?\s*(?:[:=|\t]|->|\))\s*(.*?)\s*,?\s*$')
_FENCE_RE = re.compile(r"^```[a-zA-Z0-9_-]*\s*|\s*```$")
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
    """Index just past the ``>`` that closes the tag at *start* (quote-aware)."""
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
        hard_cut = 0
        for offset, segment in enumerate(pending):
            cost = len(segment.core) + SEGMENT_JSON_OVERHEAD
            if current and (size + cost > max_chars or len(current) >= max_segments):
                break
            current.append(segment)
            size += cost
            hard_cut = offset + 1
            if segment.starts_block and offset > 0:
                block_cut = offset + 1

        if not current:                          # one segment larger than the cap
            current = [pending[0]]
            hard_cut = 1

        take = block_cut or hard_cut or 1
        groups.append(current[:take])
        pending = pending[take:]

    return groups


def build_payload(segments: Iterable[Segment]) -> str:
    """JSON string sent to the model for one request."""
    payload = {
        "segments": [
            {"id": segment.id, "text": segment.core}
            for segment in segments
        ]
    }
    return json.dumps(payload, ensure_ascii=False)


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


def _parse_lines(text: str) -> dict[int, str]:  # noqa: D401 - see callers
    """Last-resort parse of ``12: câu dịch`` style answers (no JSON at all)."""
    mapping: dict[int, str] = {}
    for line in text.splitlines():
        line = line.strip().strip(",")
        if not line:
            continue
        match = _LINE_ID_RE.match(line)
        if not match:
            continue
        seg_id = int(match.group(1))
        value = match.group(2).strip()
        if value.startswith("{") or value.startswith("["):
            continue
        if seg_id in mapping:
            continue
        mapping[seg_id] = value
    return mapping


def _load_payload(output: str) -> tuple[dict[int, str], set[int]]:
    text = (output or "").strip()
    if not text:
        raise SegmentMapError("model returned an empty answer")

    candidates = [text]
    stripped = _FENCE_RE.sub("", text).strip()
    if stripped and stripped != text:
        candidates.insert(0, stripped)

    for candidate in candidates:
        for chunk in _json_candidates(candidate):
            try:
                data = json.loads(chunk)
            except (ValueError, TypeError):
                continue
            mapping, duplicates = _normalize_payload(data)
            if mapping:
                return mapping, duplicates

    mapping = _parse_lines(stripped or text)
    if mapping:
        return mapping, set()
    raise SegmentMapError("model answer is not segment JSON")


def parse_segment_output(
    output: str,
    expected_ids: Iterable[int],
) -> dict[int, str]:
    """Parse *output* and validate it maps exactly onto *expected_ids*.

    Duplicate and extra ids are reported through the exception object but are
    not fatal on their own (the caller only needs the expected ids); missing,
    empty or structurally broken entries are fatal for those ids so they can
    be retried.
    """
    expected = list(expected_ids)
    mapping, duplicates = _load_payload(output)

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
        values[seg_id] = value

    extra = sorted(set(mapping) - set(expected))
    if missing or empty or invalid:
        parts = []
        if missing:
            parts.append(f"missing ids: {_preview(missing)}")
        if empty:
            parts.append(f"empty ids: {_preview(empty)}")
        if invalid:
            parts.append(f"ids with HTML tags: {_preview(invalid)}")
        if extra:
            parts.append(f"unexpected ids: {_preview(extra)}")
        if duplicates:
            parts.append(f"duplicate ids: {_preview(sorted(duplicates))}")
        raise SegmentMapError(
            "model answer does not cover the requested segments ("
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
