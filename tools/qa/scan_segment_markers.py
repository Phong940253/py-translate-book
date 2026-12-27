# -*- coding: utf-8 -*-
"""Scan a translated EPUB for the corruption job c803063f produced.

Two symptoms, both from an answer where the model joined two numbered blocks:

* a leaked segment marker printed in the text — ``**110**``, ``[110]``;
* a paragraph cut mid-sentence with the next block's text appended to it,
  which is what ``_looks_truncated`` detects when the source is available.

Usage:
    python tools/qa/scan_segment_markers.py out.epub [src.epub]

The source is optional: without it only the marker leak is hunted (the cut
paragraph then shows up as text that simply stops).
"""
from __future__ import annotations

import io
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from webui import reader                                    # noqa: E402
# The domain package now lives in src/ — make it importable when this script is
# run directly (`python tools/qa/x.py`), matching docs/refactor-plan.md.
import os as _os
import sys as _sys

_root = _os.path.dirname(_os.path.abspath(__file__))
while not _os.path.isfile(_os.path.join(_root, "pyproject.toml")):
    _parent = _os.path.dirname(_root)
    if _parent == _root:
        break
    _root = _parent
for _path in (_root, _os.path.join(_root, "src")):
    if _path not in _sys.path:
        _sys.path.insert(0, _path)

from pytb.translator import _looks_truncated          # noqa: E402

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

MARKER_RE = re.compile(r"\*\*\s*\d{1,7}\s*[:.\-–]?\s*\*\*|\[\s*\d{1,7}\s*\]")


def paragraphs(doc, n):
    return [
        it["text"].strip()
        for it in doc.chapter(n)["items"]
        if it.get("type") == "p" and (it.get("text") or "").strip()
    ]


def scan(out_path, src_path=None):
    out = reader.load_book(out_path)
    src = reader.load_book(src_path) if src_path else None
    if src is not None and len(src.chapters) != len(out.chapters):
        print(f"warning: {len(src.chapters)} source chapters vs "
              f"{len(out.chapters)} translated — comparing by position")
    leaked, cut = [], []
    for n in range(1, len(out.chapters) + 1):
        paras = paragraphs(out, n)
        for index, text in enumerate(paras):
            match = MARKER_RE.search(text)
            if match:
                leaked.append((n, index, match.group(0), text[:160]))
        if src is None or n > len(src.chapters):
            continue
        source = paragraphs(src, n)
        if len(source) != len(paras):
            continue
        for index, (src_text, out_text) in enumerate(zip(source, paras)):
            if _looks_truncated(src_text, out_text):
                cut.append((n, index, src_text[-60:], out_text[-80:]))

    print(f"\n=== {out_path}")
    print(f"chapters={len(out.chapters)} marker leaks={len(leaked)} "
          f"cut paragraphs={len(cut)}"
          + ("" if src is not None else " (no source: cut check skipped)"))
    if leaked:
        print("\n-- leaked markers")
        for n, index, marker, text in leaked:
            print(f"  ch{n:>4} p{index:<4} {marker:<8} {text}")
    if cut:
        print("\n-- cut / glued paragraphs")
        for n, index, src_tail, out_tail in cut:
            print(f"  ch{n:>4} p{index:<4} src…{src_tail}")
            print(f"  {'':>15} out…{out_tail}")
    return len(leaked) + len(cut)


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 2
    out_path = argv[0]
    src_path = argv[1] if len(argv) > 1 else None
    return 1 if scan(out_path, src_path) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
