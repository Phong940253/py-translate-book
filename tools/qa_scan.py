# -*- coding: utf-8 -*-
"""QA scan for a crawled workdir: junk / watermark / short / duplicate bodies.

Usage: python tools/qa_scan.py data/383110
Exit code 1 when any hard problem (missing title, watermark, junk, too short).
Duplicate bodies are reported only (mirrors sometimes re-upload chapters).
"""
import io
import json
import os
import re
import sys
from collections import defaultdict

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

# crawler.xszj anti-copy watermark + site furniture.
# 2+ for ./Ｅ: a lone trailing "." is an author typo, not a watermark.
WATERMARK_RE = re.compile(r"(?:M\.Ι\.|[.Ｅ]{2,})+\s*$")
JUNK = ("本站所有小说均搜集于互联网免费分享",)
MIN_BODY = 30  # chars; below this a chapter is almost certainly broken


def norm_body(text):
    """Quote/whitespace-insensitive body fingerprint for duplicate detection."""
    t = re.sub(r"\s+", "", text)
    return t.translate(str.maketrans("“”‘’", "「」『』"))


def main(workdir):
    rawdir = os.path.join(workdir, "raw")
    with open(os.path.join(workdir, "chapters.json"), encoding="utf-8") as f:
        meta = json.load(f)
    toc = meta["chapters"]
    files = sorted(fn for fn in os.listdir(rawdir) if fn.endswith(".txt"))

    print(f"book      : {meta.get('title')} | author={meta.get('author')!r}")
    print(f"chapters  : toc={len(toc)} files={len(files)}")

    problems = []
    known = {f"{int(c['ordernum']):04d}.txt" for c in toc}
    missing = sorted(known - set(files))
    if missing:
        problems.append(f"{len(missing)} toc chapters not crawled yet: "
                        f"{', '.join(missing[:5])}{' ...' if len(missing) > 5 else ''}")
    extra = sorted(set(files) - known)
    if extra:
        print(f"note      : {len(extra)} raw file(s) not in toc: {', '.join(extra[:5])}")

    bodies = defaultdict(list)
    total_chars = 0
    for i, fn in enumerate(files, 1):
        path = os.path.join(rawdir, fn)
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
        title = lines[0].strip() if lines else ""
        body = [ln for ln in lines[1:] if ln.strip()]
        text = "".join(body)
        total_chars += len(text)
        if not title:
            problems.append(f"{fn}: empty title line")
        if len(text) < MIN_BODY:
            problems.append(f"{fn}: body too short ({len(text)} chars) | {title[:40]}")
        if any(j in text for j in JUNK):
            problems.append(f"{fn}: site junk paragraph | {title[:40]}")
        for ln in body:
            if WATERMARK_RE.search(ln.strip()):
                problems.append(f"{fn}: watermark tail | {ln.strip()[-30:]}")
                break
        bodies[norm_body(text)].append((fn, title))

    dups = {k: v for k, v in bodies.items() if len(v) > 1}
    print(f"chars     : {total_chars:,} total, {total_chars // max(1, len(files)):,} avg/chapter")
    print(f"duplicate bodies: {len(dups)} group(s)")
    for v in dups.values():
        print("   ", " == ".join(f"{fn}({t[:24]})" for fn, t in v))

    print(f"problems  : {len(problems)}")
    for p in problems[:40]:
        print("   ", p)
    if len(problems) > 40:
        print(f"    ... {len(problems) - 40} more")

    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "data/383110"))
