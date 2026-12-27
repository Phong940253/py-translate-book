# -*- coding: utf-8 -*-
"""Split over-long ``<p>`` blocks that pack several paragraphs with ``<br/>``.

The translation model occasionally emits a whole scene as ONE ``<p>`` and
separates the real paragraphs with ``<br/>``. The reader treats that block as a
single item, and ``/api/tts`` rejects any item longer than ``MAX_TEXT`` (6000
chars) with HTTP 400 — the read-aloud then silently skips the entire scene
(seen on ``chap_0389``: one 8.5k-char ``<p>`` was never read).

This pass splits only blocks whose flattened text exceeds ``--min-chars``
(default 6000, matching ``webui.reader.MAX_TEXT``) at every ``<br/>``, turning
each real paragraph back into its own ``<p>``. Shorter blocks keep their line
breaks untouched, and every archive entry that is not a content document is
copied byte-for-byte (no ebooklib round-trip).

Usage
-----
    python tools/epub/split_br_paragraphs.py --epub PATH            # dry run
    python tools/epub/split_br_paragraphs.py --epub PATH --apply    # backup + rewrite

    # only some chapters, or a custom cap
    python tools/epub/split_br_paragraphs.py --epub PATH --chapters 389
    python tools/epub/split_br_paragraphs.py --epub PATH --min-chars 5000

``--chapters`` accepts comma separated numbers (``389`` / ``343,389,421``).
"""
import argparse
import html as html_lib
import os
import re
import shutil
import sys
import time
import zipfile

sys.stdout.reconfigure(encoding="utf-8")

TEXT_SUFFIXES = (".xhtml", ".html", ".htm")
DEFAULT_MIN_CHARS = 6000

_P_RE = re.compile(r"<p\b([^>]*)>(.*?)</p>", re.S | re.I)
_BR_RE = re.compile(r"<br\s*/?>", re.I)
_TAG_RE = re.compile(r"<[^>]+>")
_CHAP_RE = re.compile(r"chap_(\d+)", re.I)


def plain_text(fragment: str) -> str:
    """Approximate the reader's item text: ``<br>`` → space, tags stripped."""
    text = _BR_RE.sub(" ", fragment)
    text = _TAG_RE.sub("", text)
    text = html_lib.unescape(text).replace("\xa0", " ")
    return " ".join(text.split())


def _has_content(fragment: str) -> bool:
    if re.search(r"<img\b", fragment, re.I):
        return True
    return bool(plain_text(fragment))


def _split_at_breaks(inner: str) -> list[str]:
    """``inner`` cut at every ``<br>``, inline tags closed and reopened there.

    ``<em>a<br/>b</em>`` must become ``<em>a</em>`` and ``<em>b</em>``: cutting
    the string alone leaves tags crossing the paragraph border, which strict
    EPUB readers refuse to render.
    """
    parts, current, open_tags, pos = [], "", [], 0
    for match in _TAG_RE.finditer(inner):
        current += inner[pos:match.start()]
        pos = match.end()
        tag = match.group(0)
        if _BR_RE.fullmatch(tag):
            parts.append(current + "".join(f"</{name}>" for name, _ in reversed(open_tags)))
            current = "".join(opening for _, opening in open_tags)
            continue
        current += tag
        name = re.match(r"</?\s*([\w:-]+)", tag)
        if not name or tag.endswith("/>") or name.group(1).lower() in ("img", "hr", "wbr"):
            continue
        if not tag.startswith("</"):
            open_tags.append((name.group(1), tag))
        elif open_tags and open_tags[-1][0] == name.group(1):
            open_tags.pop()
    parts.append(current + inner[pos:])
    return parts


def split_paragraphs(raw: str, min_chars: int = DEFAULT_MIN_CHARS):
    """Rewrite over-long ``<p>`` blocks in *raw*.

    Returns ``(new_raw, blocks, paragraphs, details)`` where ``details`` is a
    list of ``(old_chars, new_paragraph_count)`` per rewritten block.
    """
    blocks = 0
    paragraphs = 0
    details = []

    def repl(match):
        nonlocal blocks, paragraphs
        attrs, inner = match.group(1), match.group(2)
        if not _BR_RE.search(inner):
            return match.group(0)
        old_len = len(plain_text(inner))
        if old_len <= min_chars:
            return match.group(0)
        parts = [part.strip() for part in _split_at_breaks(inner)]
        parts = [part for part in parts if _has_content(part)]
        if len(parts) < 2:
            return match.group(0)
        blocks += 1
        paragraphs += len(parts)
        details.append((old_len, len(parts)))
        return "".join(f"<p{attrs}>{part}</p>" for part in parts)

    new_raw = _P_RE.sub(repl, raw)
    return new_raw, blocks, paragraphs, details


def _chapter_no(name: str):
    m = _CHAP_RE.search(name)
    return int(m.group(1)) if m else None


def _selected(name: str, chapters) -> bool:
    if not chapters:
        return True
    n = _chapter_no(name)
    return n in chapters


def plan(epub_path: str, min_chars: int = DEFAULT_MIN_CHARS, chapters=None):
    """Return ``[(doc, [(old_chars, new_paragraphs), ...]), ...]`` for a dry run."""
    rows = []
    with zipfile.ZipFile(epub_path, "r") as zf:
        for info in zf.infolist():
            if not info.filename.lower().endswith(TEXT_SUFFIXES):
                continue
            if not _selected(info.filename, chapters):
                continue
            try:
                raw = zf.read(info.filename).decode("utf-8")
            except UnicodeDecodeError:
                continue
            if "<br" not in raw.lower():
                continue
            _, blocks, _, details = split_paragraphs(raw, min_chars)
            if blocks:
                rows.append((info.filename, details))
    return rows


def apply_to_zip(epub_path: str, min_chars: int = DEFAULT_MIN_CHARS,
                 chapters=None, tag: str = "splitbr"):
    """Rewrite *epub_path* atomically; return ``(blocks, paragraphs, backup)``."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = f"{epub_path}.bak-{tag}-{stamp}"
    shutil.copy2(epub_path, backup)

    part = epub_path + ".part"
    total_blocks = 0
    total_paragraphs = 0
    try:
        with zipfile.ZipFile(epub_path, "r") as src:
            with zipfile.ZipFile(part, "w") as dst:
                for info in src.infolist():
                    data = src.read(info.filename)
                    if (info.filename.lower().endswith(TEXT_SUFFIXES)
                            and _selected(info.filename, chapters)):
                        try:
                            raw = data.decode("utf-8")
                        except UnicodeDecodeError:
                            raw = None
                        if raw is not None and "<br" in raw.lower():
                            new_raw, blocks, paragraphs, _ = split_paragraphs(
                                raw, min_chars)
                            if blocks:
                                data = new_raw.encode("utf-8")
                                total_blocks += blocks
                                total_paragraphs += paragraphs
                    dst.writestr(info, data)
        os.replace(part, epub_path)
    finally:
        if os.path.exists(part):
            try:
                os.remove(part)
            except OSError:
                pass
    return total_blocks, total_paragraphs, backup


def _parse_chapters(value: str):
    if not value:
        return None
    out = set()
    for chunk in value.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if not chunk.isdigit():
            raise ValueError(f"bad chapter number: {chunk!r}")
        out.add(int(chunk))
    return out or None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="Split over-long <p> blocks at <br/> for readable TTS")
    ap.add_argument("--epub", required=True, help="translated .epub to rewrite")
    ap.add_argument("--min-chars", type=int, default=DEFAULT_MIN_CHARS,
                    help=f"split only blocks longer than this (default {DEFAULT_MIN_CHARS})")
    ap.add_argument("--chapters", default="",
                    help="comma separated chapter numbers (default: all)")
    ap.add_argument("--apply", action="store_true", help="write (default: dry run)")
    ap.add_argument("--tag", default="splitbr", help="backup tag (default: splitbr)")
    args = ap.parse_args(argv)

    epub = os.path.abspath(args.epub)
    if not os.path.isfile(epub):
        print(f"no such EPUB: {epub}")
        return 1
    try:
        chapters = _parse_chapters(args.chapters)
    except ValueError as exc:
        print(exc)
        return 1

    rows = plan(epub, args.min_chars, chapters)
    total_blocks = sum(len(details) for _, details in rows)
    total_paras = sum(count for _, details in rows for _, count in details)
    print(f"EPUB   : {epub}")
    print(f"rule   : split <p> blocks longer than {args.min_chars} chars at <br/>")
    for name, details in rows:
        old_max = max(old for old, _ in details)
        print(f"  {name}: {len(details)} block(s), max {old_max} chars "
              f"-> {sum(count for _, count in details)} paragraphs")
    print(f"total  : {total_blocks} block(s) -> {total_paras} paragraphs")
    if not total_blocks:
        print("nothing to do")
        return 0
    if not args.apply:
        print("dry run — pass --apply to rewrite (a .bak-splitbr backup is made)")
        return 0

    blocks, paragraphs, backup = apply_to_zip(
        epub, args.min_chars, chapters, tag=args.tag)
    print(f"backup : {backup}")
    print(f"written: {blocks} block(s) -> {paragraphs} paragraphs")
    left = plan(epub, args.min_chars, chapters)
    print(f"verify : {sum(len(details) for _, details in left)} block(s) left")
    with zipfile.ZipFile(epub) as zf:
        if zf.testzip() is not None:
            print("warning: zip integrity check failed")
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
