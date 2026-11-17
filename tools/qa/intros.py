# -*- coding: utf-8 -*-
"""Find name-introduction moments and how the narrator is addressed."""
import re

text = open(
    r"C:\Users\phong\AppData\Local\Temp\opencode\yt_transcript_vi.txt",
    encoding="utf-8",
).read()
flat = " ".join(text.split())

for kw in ["tên tôi", "gọi tôi", "gọi anh", "tên cậu", "tên là", "Mục Ca là", "là Mục", "Mục Ca,", "ông Tinh", "Tinh tiên sinh", "Tinh tiên"]:
    hits = list(re.finditer(re.escape(kw), flat))
    if not hits:
        continue
    print(f"===== {kw} ({len(hits)}) =====")
    for m in hits[:3]:
        s = max(0, m.start() - 200)
        print(flat[s : m.end() + 200])
        print("---")
    print()
