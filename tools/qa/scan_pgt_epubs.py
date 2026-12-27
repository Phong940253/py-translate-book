"""Scan source + translated EPUBs for bare ``p>`` / ``p&gt;`` corruption."""

import re
import sys
import zipfile

# Real tags go first: ``<sup>`` and ``</sup>`` end in ``p>`` too. An escaped
# ``&lt;p&gt;`` is text the author wrote, not the corruption.
TAG = re.compile(r"</?[A-Za-z][^<>]*>")
BARE = re.compile(r"(?<!&lt;)(?<!&lt;/)p(?:>|&gt;)")


def scan(path: str) -> None:
    total = 0
    rows = []
    with zipfile.ZipFile(path) as z:
        for name in z.namelist():
            if not name.endswith((".xhtml", ".html", ".htm", ".xml", ".opf", ".ncx")):
                continue
            text = z.read(name).decode("utf-8", "replace")
            count = len(BARE.findall(TAG.sub("", text)))
            if count:
                rows.append((name, count))
                total += count
    print(f"{path}: total={total} files={len(rows)}")
    for name, count in rows:
        print(f"   {name}: {count}")


if __name__ == "__main__":
    for arg in sys.argv[1:]:
        scan(arg)
