# -*- coding: utf-8 -*-
"""Show context around key names to understand relationships."""
import re

text = open(
    r"C:\Users\phong\AppData\Local\Temp\opencode\yt_transcript_vi.txt",
    encoding="utf-8",
).read()
flat = " ".join(text.split())

for name in ["Tạ Nam Kiều", "Tinh Giao", "Mục Kim Hà", "Tống Vũ Miên"]:
    print(f"===== {name} (first 3 contexts) =====")
    for i, m in enumerate(re.finditer(re.escape(name), flat)):
        if i >= 3:
            break
        s = max(0, m.start() - 220)
        print(flat[s : m.end() + 220])
        print("---")

# look for courtship/marriage keywords
print("===== keyword hits =====")
for kw in ["cưới", "hôn", "yêu", "nuôi", "bao nuôi", "bạn gái", "bạn trai", "vợ", "chồng", " confess", "thích"]:
    hits = [m.start() for m in re.finditer(re.escape(kw), flat)]
    print(kw, len(hits))
