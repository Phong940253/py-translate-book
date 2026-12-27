# -*- coding: utf-8 -*-
"""Delete decoy-corrupted raw files and drop their progress keys.

Decoy set = {25, 33, 44} ∪ {54..231} (Qidian anti-piracy placeholder
"I am a loser..." served instead of real text for xszj batch1 cids).

Only files that really hold the placeholder are touched, and only those lose
their progress key: the rest of the set may have been filled by hand already.

    python tools/purge_decoy.py                          # dry-run
    python tools/purge_decoy.py --apply
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from crawler.rawfile import write_json  # noqa: E402

DECOY = {25, 33, 44} | set(range(54, 232))
MARKER = "我是一个失败者"


def find_decoys(rawdir: str, candidates=frozenset(DECOY)) -> list[int]:
    """Chapter numbers among ``candidates`` whose file is the placeholder."""
    found = []
    for n in sorted(candidates):
        path = os.path.join(rawdir, f"{n:04d}.txt")
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as f:
            if MARKER in f.read(300):
                found.append(n)
            else:
                print(f"KEEP {n:04d} (not decoy!)")
    return found


def purge(workdir: str, numbers: list[int]) -> None:
    """Remove the raw files of ``numbers`` and forget their progress."""
    # Progress first: a key without its file is crawled again anyway, so an
    # interruption between the two steps loses nothing.
    progress = os.path.join(workdir, "progress.json")
    if os.path.exists(progress):
        with open(progress, encoding="utf-8") as f:
            done = json.load(f)
        left = sorted((k for k in done if int(k) not in set(numbers)), key=int)
        write_json(progress, left)
        print(f"progress: {len(done)} -> {len(left)}")
    for n in numbers:
        os.remove(os.path.join(workdir, "raw", f"{n:04d}.txt"))


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--workdir", default="data/383110")
    ap.add_argument("--apply", action="store_true", help="delete (default: dry-run)")
    args = ap.parse_args()

    numbers = find_decoys(os.path.join(args.workdir, "raw"))
    if args.apply:
        purge(args.workdir, numbers)
        print(f"removed {len(numbers)} corrupt files")
    else:
        print(f"would remove {len(numbers)} corrupt files; re-run with --apply")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
