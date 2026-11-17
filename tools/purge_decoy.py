# -*- coding: utf-8 -*-
"""Delete decoy-corrupted raw files and drop their progress keys.

Decoy set = {25, 33, 44} ∪ {54..231} (Qidian anti-piracy placeholder
"I am a loser..." served instead of real text for xszj batch1 cids).
"""
import io
import json
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

WORKDIR = "data/383110"
DECOY = {25, 33, 44} | set(range(54, 232))

rawdir = os.path.join(WORKDIR, "raw")
removed = 0
for n in sorted(DECOY):
    path = os.path.join(rawdir, f"{n:04d}.txt")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            head = f.read(300)
        if "我是一个失败者" in head:
            os.remove(path)
            removed += 1
        else:
            print(f"KEEP {n:04d} (not decoy!)")
print(f"removed {removed} corrupt files")

ppath = os.path.join(WORKDIR, "progress.json")
with open(ppath, encoding="utf-8") as f:
    done = json.load(f)
before = len(done)
done = [k for k in done if int(k) not in DECOY]
with open(ppath, "w", encoding="utf-8") as f:
    json.dump(sorted(done, key=int), f)
print(f"progress: {before} -> {len(done)}")

files = [fn for fn in os.listdir(rawdir) if fn.endswith(".txt")]
print(f"raw now: {len(files)} files")
