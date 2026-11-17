# -*- coding: utf-8 -*-
"""QA scan for the fanqie crawl: PUA leftovers, watermarks, length outliers.

Usage: python qa_fanqie.py [bid]     (default: 7478055015341378585)
"""
import glob
import io
import os
import re
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

BID = sys.argv[1] if len(sys.argv) > 1 else "7478055015341378585"
files = sorted(glob.glob(os.path.join("data", BID, "raw", "*.txt")))
problems = []
lens = []
for f in files:
    t = open(f, encoding="utf-8").read()
    name = os.path.basename(f)
    pua = [c for c in t if "\ue000" <= c <= "\uf8ff"]
    lines = [l for l in t.splitlines() if l.strip()]
    body = lines[1:] if lines else []
    chars = sum(len(l.strip()) for l in body)
    lens.append((name, chars))
    if pua:
        problems.append(f"{name}: {len(pua)} PUA left {sorted({hex(ord(c)) for c in pua})[:8]}")
    if len(body) < 5:
        problems.append(f"{name}: only {len(body)} paragraphs")
    if "[?" in t:
        problems.append(f"{name}: unknown-marker [? present")
    title_bad = not lines
    if lines:
        # 1) 章 glued to text  2) digits glued (title without 章)  3) stray space before 章
        title_bad = bool(
            re.match(r"^第\d+章\S", lines[0])
            or re.match(r"^第\d+[^\s章\d]", lines[0])
            or re.match(r"^第\d+\s+章", lines[0])
        )
    if title_bad:
        problems.append(f"{name}: title line odd: {lines[0][:30] if lines else '(empty)'}")
    # site watermark / preview-lock markers
    for bad in ("番茄小说", "本章内容未完", "点击下一", "邀请码", "APP"):
        if bad in t:
            problems.append(f"{name}: marker {bad!r}")

print("files:", len(files))
lens.sort(key=lambda x: x[1])
print("shortest:", lens[:5])
print("longest:", lens[-5:])
avg = sum(c for _, c in lens) / max(1, len(lens))
print("avg chars/chapter: %.0f" % avg)
outliers = [x for x in lens if x[1] < avg * 0.45]
print("outliers (<45% avg):", outliers)
print("PROBLEMS:", len(problems))
for p in problems[:30]:
    print("  ", p)
