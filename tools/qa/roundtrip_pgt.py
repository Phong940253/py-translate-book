"""Round-trip every source chapter through bs4 to see whether the SOURCE
introduces bare ``p>`` (i.e. a malformed ``</p>`` that bs4 turns into text)."""

import re
import sys
import zipfile

from bs4 import BeautifulSoup

# bs4 escapes the stray text as ``p&gt;``; real tags (``<sup>`` ends in ``p>``
# too) are removed before looking.
TAG = re.compile(r"</?[A-Za-z][^<>]*>")
BARE = re.compile(r"(?<!&lt;)(?<!&lt;/)p(?:>|&gt;)")


def main(path: str) -> None:
    bad = 0
    with zipfile.ZipFile(path) as z:
        for name in sorted(z.namelist()):
            if not name.endswith((".xhtml", ".html")):
                continue
            raw = z.read(name).decode("utf-8", "replace")
            # same entry point the translator uses
            soup = BeautifulSoup(raw, "html.parser")
            container = soup.find("body") or soup.find("div")
            if container is None:
                continue
            content = "".join(str(x).strip() for x in container.contents)
            content = re.sub(r"\n+", "", content)
            content = content.replace("<br />", "<br>").replace("<br/>", "<br>")
            content = TAG.sub("", content)
            hits = BARE.findall(content)
            if hits:
                bad += 1
                print(f"{name}: {len(hits)} bare p> after bs4 round-trip")
                m = BARE.search(content)
                print("   ..." + content[max(0, m.start() - 90):m.end() + 40])
    print(f"files with bare p> after round-trip: {bad}")


if __name__ == "__main__":
    main(sys.argv[1])
