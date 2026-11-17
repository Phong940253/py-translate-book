"""Detailed structure analysis of one corrupted chapter XHTML."""

import re
import sys
import zipfile

BARE = re.compile(r"(?<![/<])p&gt;")


def analyse(path: str, member: str) -> None:
    with zipfile.ZipFile(path) as z:
        text = z.read(member).decode("utf-8", "replace")

    opens = [m.start() for m in re.finditer(r"<p[\s>]", text)]
    closes = [m.start() for m in re.finditer(r"</p\s*>", text)]
    bare = [m.start() for m in BARE.finditer(text)]
    tail = re.search(r"(?:</p>\s*)+</body>", text)
    tail_n = tail.group(0).count("</p>") if tail else 0
    tail_start = tail.start() if tail else None

    print(f"{member}: len={len(text)} <p>={len(opens)} </p>={len(closes)} "
          f"bare_pgt={len(bare)} tail_run={tail_n}")

    # how many bare p&gt; are immediately followed by an opening <p>?
    followed_by_open = sum(1 for i in bare if text[i + 6:].lstrip().startswith("<p"))
    print(f"bare followed by <p>: {followed_by_open}/{len(bare)}")

    # closing tags inside the tail run vs before it
    closes_before_tail = sum(1 for c in closes if tail_start is None or c < tail_start)
    print(f"</p> before tail run: {closes_before_tail}; opens: {len(opens)}; "
          f"opens - closes_before_tail = {len(opens) - closes_before_tail}")

    # any nested <p> directly after p&gt; (i.e. <p>...</p> text p&gt;<p>..)
    nested = len(re.findall(r"p&gt;<p>", text))
    print(f"'p&gt;<p>' occurrences: {nested}")

    # sample around the tail run start
    if tail:
        print("tail context:", repr(text[max(0, tail.start() - 220):tail.start() + 60]))


if __name__ == "__main__":
    analyse(sys.argv[1], sys.argv[2])
