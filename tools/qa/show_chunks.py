"""Show chunk boundaries produced by split_html for a source chapter."""

import re
import sys
import zipfile

from bs4 import BeautifulSoup

sys.path.insert(0, ".")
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

from pytb.html_utils import extract_html_content, split_html


def main(epub: str, member: str, max_size: int) -> None:
    with zipfile.ZipFile(epub) as z:
        raw = z.read(member).decode("utf-8", "replace")
    soup = BeautifulSoup(raw, "html.parser")
    content = extract_html_content(soup, "</p>")
    chunks = split_html(content, "</p>", max_size=max_size)
    print(f"{member}: content={len(content)} chars, chunks={len(chunks)}")
    for i, c in enumerate(chunks):
        print(f"--- chunk {i} len={len(c)}")
        print(f"    head: {c[:90]!r}")
        print(f"    tail: {c[-90:]!r}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 4000)
