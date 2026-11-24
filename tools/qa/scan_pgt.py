# -*- coding: utf-8 -*-
"""Scan translation.log AI_RESPONSE blocks for the bare `p>` corruption."""
import os
import re
import sys

sys.stdout.reconfigure(encoding="utf-8")

# The CLI appends to ``translation.log`` in the current directory; old runs were
# archived under var/logs so the checkout stays readable. Override with PGT_LOG.
LOG = os.environ.get("PGT_LOG", os.path.join("var", "logs", "translation-2026-04-27.log"))

data = open(LOG, encoding="utf-8", errors="replace").read()

# Split the log into records by timestamp prefix.
parts = re.split(r"(?m)(?=^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3} \| )", data)

BARE = re.compile(r"(?<![/<])p>")

ai_hits = 0
other_hits = 0
samples = []
for rec in parts:
    if not rec.strip():
        continue
    if "AI_RESPONSE" not in rec and "INPUT_CHUNK" not in rec:
        continue
    label = "AI_RESPONSE" if "AI_RESPONSE" in rec else "INPUT_CHUNK"
    for m in BARE.finditer(rec):
        # ignore the truncation marker tail ("...[TRUNCATED MIDDLE]... p>")
        ctx = rec[max(0, m.start() - 60):m.start() + 40]
        if "TRUNCATED" in rec[:m.start()][-60:]:
            continue
        if label == "AI_RESPONSE":
            ai_hits += 1
            if len(samples) < 8:
                samples.append(ctx)
        else:
            other_hits += 1

print("AI_RESPONSE bare p>:", ai_hits)
print("INPUT_CHUNK bare p>:", other_hits)
for s in samples:
    print("----")
    print(repr(s))
