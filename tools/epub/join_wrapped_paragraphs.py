"""Join paragraphs that a mirror hard-wrapped in the middle of a sentence.

Chinese mirrors hand out text with a line break every screen line, so a single
spoken sentence arrives as two "paragraphs": the raw line ends with a comma (or
with an unclosed 「) and the next line finishes it. `crawler/to_epub.py` writes
one `<p>` per raw line, so every one of those wraps becomes a paragraph gap in
the reader — and the translation inherits it, because the segmenter sends each
paragraph as its own segment.

Joining is therefore a *source* repair, applied to the source EPUB and to the
translated one by paragraph index (they are 1:1 by construction; the tool refuses
to touch a pair whose paragraph counts differ).

Rewriting is done on the zip, not through ebooklib: entries are copied as-is and
only the chapter documents' `<p>…</p>` runs are touched, so the spine, the nav
and the metadata stay byte-identical.

    python tools/epub/join_wrapped_paragraphs.py var/books/X.epub --report 5
    python tools/epub/join_wrapped_paragraphs.py var/books/X.epub \
        --translated var/books/X.translated.epub --apply

Dry run unless `--apply`. Audio note: a joined paragraph has different text, so
its cached audio (keyed by paragraph hash) is gone and the reader re-renders that
paragraph the next time it plays — expect a one-off pause there.
"""

from __future__ import annotations

import argparse
import io
import os
import re
import shutil
import sys
import time
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src"))

from pytb.epub_utils import replace_with_retry  # noqa: E402

# A paragraph ending with one of these did not finish the sentence.
CONTINUATION = "，、：；,;"
PARA = re.compile(r"<p>(.*?)</p>", re.S)
DOC_SUFFIX = (".xhtml", ".html", ".htm")


def _open_quote(text: str) -> bool:
    return text.count("「") > text.count("」") or text.count("『") > text.count("』")


def join_text(head: str, tail: str) -> str:
    """`head` + `tail`, keeping the space a Latin comma needs.

    Chinese needs no space after `，`; a translated paragraph that ends with an
    ASCII comma does, and gluing it produced "ở bên tôi,không thì".
    """
    tail = tail.lstrip()
    if head and tail and head[-1] in CONTINUATION and not head[-1] in "，、：；":
        return f"{head} {tail}"
    return head + tail


def joins(previous: str) -> bool:
    stripped = previous.strip()
    if not stripped:
        return False
    return stripped[-1] in CONTINUATION or _open_quote(stripped)


def join_paragraphs(paragraphs: list[str]) -> tuple[list[str], int]:
    out: list[str] = []
    joined = 0
    for text in paragraphs:
        if out and joins(out[-1]):
            out[-1] = join_text(out[-1], text)
            joined += 1
        else:
            out.append(text)
    return out, joined


def join_pairs(texts: list[str]) -> set[int]:
    """Indices ``i`` where paragraph ``i`` runs on into ``i + 1``."""
    return {i for i in range(len(texts) - 1) if joins(texts[i])}


def apply_pairs(texts: list[str], pairs: set[int]) -> list[str]:
    out: list[str] = []
    for i, text in enumerate(texts):
        if i in pairs and out:
            out[-1] = join_text(out[-1], text)
        else:
            out.append(text)
    return out


def split_by_markup(html: str) -> set[int]:
    """Indices ``i`` with an image, a heading… between paragraph ``i`` and the next.

    Joining across it would drop that markup from the book.
    """
    matches = list(PARA.finditer(html))
    return {
        i for i, (a, b) in enumerate(zip(matches, matches[1:]))
        if html[a.end():b.start()].strip()
    }


def rewrite_html(html: str, pairs: set[int] | None = None) -> tuple[str, int, list[str]]:
    """Join the paragraphs at ``pairs``; ``None`` means "decide from the text"."""
    matches = list(PARA.finditer(html))
    if not matches:
        return html, 0, []
    texts = [m.group(1) for m in matches]
    chosen = join_pairs(texts) if pairs is None else {i for i in pairs if i < len(texts) - 1}
    chosen = chosen - split_by_markup(html)
    if not chosen:
        return html, 0, []
    groups: list[tuple[int, int, str]] = []
    index = 0
    while index < len(texts):
        first = index
        merged = texts[index]
        while index in chosen:
            index += 1
            merged = join_text(merged, texts[index])
        groups.append((first, index, merged))
        index += 1
    out: list[str] = []
    cursor = 0
    for first, last, merged in groups:
        out.append(html[cursor:matches[first].start(1)])
        out.append(merged)
        cursor = matches[last].end(1)
    out.append(html[cursor:])
    return "".join(out), len(chosen), [g[2] for g in groups]


def texts_of(path: str, extract=lambda html: [m.group(1) for m in PARA.finditer(html)]
             ) -> list:
    """All chapter documents' paragraph texts (or ``extract(html)``), in spine order."""
    chapters: list = []
    with zipfile.ZipFile(path) as zf:
        for name in zf.namelist():
            if name.lower().endswith(DOC_SUFFIX):
                html = zf.read(name).decode("utf-8", "replace")
                chapters.append(extract(html))
    return chapters


def process(path: str, apply: bool, pairs_by_doc: dict[int, set[int]] | None = None
            ) -> tuple[int, int, list[tuple[str, int]]]:
    """Returns (chapters touched, paragraphs joined, per-chapter counts)."""
    chapters = 0
    total = 0
    details: list[tuple[str, int]] = []
    doc_index = -1
    tmp = path + ".join.tmp"
    with zipfile.ZipFile(path) as src, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename.lower().endswith(DOC_SUFFIX):
                doc_index += 1
            if item.filename.lower().endswith(DOC_SUFFIX):
                html = data.decode("utf-8", "replace")
                pairs = None if pairs_by_doc is None else pairs_by_doc.get(doc_index, set())
                new_html, joined, _ = rewrite_html(html, pairs)
                if joined:
                    chapters += 1
                    total += joined
                    details.append((os.path.basename(item.filename), joined))
                    data = new_html.encode("utf-8")
            info = zipfile.ZipInfo(item.filename, date_time=item.date_time)
            info.compress_type = item.compress_type
            info.external_attr = item.external_attr
            dst.writestr(info, data)
    if apply and total:
        backup = path + ".bak"
        if os.path.exists(backup):  # the first backup is the untouched book
            backup = f"{path}.bak-{time.strftime('%Y%m%d-%H%M%S')}"
        shutil.copy2(path, backup)
        replace_with_retry(tmp, path)
    else:
        os.remove(tmp)
    return chapters, total, details


def paragraph_counts(path: str) -> list[int]:
    counts = []
    with zipfile.ZipFile(path) as zf:
        for name in zf.namelist():
            if name.lower().endswith(DOC_SUFFIX):
                counts.append(len(PARA.findall(zf.read(name).decode("utf-8", "replace"))))
    return counts


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("source")
    ap.add_argument("--translated", default=None)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--report", type=int, default=0)
    args = ap.parse_args(argv)

    pairs_by_doc: dict[int, set[int]] | None = None
    if args.translated:
        src_texts = texts_of(args.source)
        dst_texts = texts_of(args.translated)
        if len(src_texts) != len(dst_texts):
            print(f"refusing: {len(src_texts)} chapters vs {len(dst_texts)}")
            return 2
        # Both files have to merge the *same* paragraph pairs, or their indices
        # stop lining up (the reader and the re-translation both map by index).
        blocked = [a | b for a, b in zip(texts_of(args.source, split_by_markup),
                                         texts_of(args.translated, split_by_markup))]
        pairs_by_doc = {}
        for index, (a, b) in enumerate(zip(src_texts, dst_texts)):
            if len(a) != len(b):
                print(f"skipping chapter #{index}: {len(a)} paragraphs vs {len(b)} translated")
                continue
            # The translated file decides: it is what the reader shows, and
            # merging the same indices in the source keeps the two aligned.
            pairs = join_pairs(b) - blocked[index]
            if pairs:
                pairs_by_doc[index] = pairs

    for path in filter(None, (args.source, args.translated)):
        chapters, total, details = process(path, args.apply, pairs_by_doc)
        verb = "joined" if args.apply else "would join"
        print(f"{os.path.basename(path)}: {verb} {total} paragraphs in {chapters} chapters")
        for name, n in details[: args.report]:
            print(f"  {name}: {n}")
    if not args.apply:
        print("dry run — pass --apply to rewrite (a .bak is kept)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
