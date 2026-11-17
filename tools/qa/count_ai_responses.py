"""Inventory AI_RESPONSE records across logs: which books, any bare p>?"""

import re
from pathlib import Path

BARE = re.compile(r"(?<![</])p>")


def main(root: str = ".") -> None:
    total_ai = 0
    with_bare = 0
    files_with_ai = {}
    for path in Path(root).rglob("*.log"):
        s = str(path)
        if "v2_qa" in s or ".playwright" in s or "node_modules" in s:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        n = 0
        for line in text.splitlines():
            if "AI_RESPONSE" not in line:
                continue
            n += 1
            total_ai += 1
            if BARE.search(line):
                with_bare += 1
                if with_bare <= 5:
                    m = BARE.search(line)
                    print(f"BARE {path}: ...{line[max(0,m.start()-80):m.end()+50]}...")
        if n:
            files_with_ai[str(path)] = n
    print(f"AI_RESPONSE lines: {total_ai} across {len(files_with_ai)} files; "
          f"with bare p>: {with_bare}")
    for k, v in sorted(files_with_ai.items(), key=lambda kv: -kv[1])[:15]:
        print(f"   {v:6d}  {k}")


if __name__ == "__main__":
    main()
