"""Search every job/translation log for bare ``p>`` inside AI_RESPONSE lines."""

import re
import sys
from pathlib import Path

# a literal "p>" that is not part of <p> or </p>
BARE = re.compile(r"(?<![</])p>")


def scan(root: Path) -> None:
    hits = 0
    for path in root.rglob("*.log"):
        if "v2_qa" in str(path) or ".playwright" in str(path):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for i, line in enumerate(text.splitlines(), 1):
            if "AI_RESPONSE" not in line and "INPUT_CHUNK" not in line:
                continue
            for m in BARE.finditer(line):
                hits += 1
                if hits <= 8:
                    print(f"{path}:{i}: ...{line[max(0, m.start()-70):m.end()+40]}...")
                break
    print(f"total matching log lines: {hits}")


if __name__ == "__main__":
    scan(Path(sys.argv[1] if len(sys.argv) > 1 else "."))
