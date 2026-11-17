"""Show chunk boundaries produced by split_html for a source chapter."""

import re
import sys
import zipfile

from bs4 import BeautifulSoup

sys.path.insert(0, ".")
from translator.html_utils import extract_html_content, split_html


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
