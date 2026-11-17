# -*- coding: utf-8 -*-
"""Collect every distinct watermark suffix from raw files."""
import glob
import io
import re
from collections import Counter

# a trailing run of Latin/Greek/fullwidth letters + periods, after Chinese text
SUSPECT_RX = re.compile(r"([A-Za-zＭ-ＺＡ-Ｉ\.ΙＥ]+)\s*$")
suffixes = Counter()
examples = {}
for p in sorted(glob.glob(r"F:\learning\py-translate-book\data\336003\raw\*.txt")):
    with io.open(p, encoding="utf-8") as f:
        lines = [l.strip() for l in f.read().splitlines() if l.strip()]
    for l in lines[1:]:
        m = SUSPECT_RX.search(l)
        if m:
            suf = m.group(1)
            # keep only if the char before is Chinese punctuation/text (not a
            # legit word) — i.e. the suffix sits right after 。” or a CJK char
            suffixes[suf] += 1
            examples.setdefault(suf, l)

print("distinct trailing tokens:", len(suffixes))
for suf, cnt in suffixes.most_common(40):
    print("%5d  %r" % (cnt, suf))
    print("        e.g. ...%s" % examples[suf][-60:])
