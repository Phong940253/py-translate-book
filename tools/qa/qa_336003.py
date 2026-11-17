# -*- coding: utf-8 -*-
"""QA scan of data/336003/raw: lengths, junk, suspicious endings."""
import glob
import io
import os
import re

raws = sorted(glob.glob(r"F:\learning\py-translate-book\data\336003\raw\*.txt"))
print("files:", len(raws))

lengths = []
issues = []
for path in raws:
    with io.open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    title = lines[0]
    body = [ln.strip() for ln in lines[1:] if ln.strip()]
    n_chars = sum(len(p) for p in body)
    lengths.append((os.path.basename(path), n_chars, len(body), title))

    # issue checks
    if n_chars < 500:
        issues.append(f"SHORT {os.path.basename(path)} {n_chars}c: {title}")
    if not body:
        issues.append(f"EMPTY {os.path.basename(path)}")
        continue
    last = body[-1]
    if last not in ("……", "。。。") and not re.search(r"[。！？…”]$", last):
        issues.append(
            f"BADEND {os.path.basename(path)}: ...{last[-30:]}"
        )
    # junk leftovers
    for p in body:
        if p in ("：", ":") or "本站所有" in p or "小说之家" in p:
            issues.append(f"JUNK {os.path.basename(path)}: {p[:40]}")
            break
    # cut marker leakage mid-body (should have been stitched)
    for i, p in enumerate(body[:-1]):
        if not re.search(r"[。！？…”〕]$", p) and len(p) > 10:
            # a paragraph not ending a sentence is fine mid-chapter ONLY if it
            # is not immediately followed by another clause-start; we only
            # flag the known-bad pattern: line ends without punctuation AND
            # next line starts lowercase continuation is impossible to detect
            # in Chinese -> report for eyeball check
            pass

lengths.sort(key=lambda x: x[1])
print("\n-- shortest 5:")
for row in lengths[:5]:
    print("  %s %6dc %3dp %s" % row)
print("-- longest 3:")
for row in lengths[-3:]:
    print("  %s %6dc %3dp %s" % row)
avg = sum(x[1] for x in lengths) / len(lengths)
print("avg chars/chapter: %.0f" % avg)

print("\n-- issues (%d):" % len(issues))
for i in issues:
    print("  ", i)
