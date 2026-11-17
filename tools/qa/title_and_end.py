# -*- coding: utf-8 -*-
"""Look for the story title mention and the ending; also her key demands."""
import re

text = open(
    r"C:\Users\phong\AppData\Local\Temp\opencode\yt_transcript_vi.txt",
    encoding="utf-8",
).read()
flat = " ".join(text.split())

for kw in ["tên truyện", "truyện này", "tiểu thuyết", "tác giả", "ngôn tình", "truyện tên"]:
    for m in re.finditer(re.escape(kw), flat):
        s = max(0, m.start() - 150)
        print(f"[{kw}]", flat[s : m.end() + 150])
        print("---")

print()
print("===== LAST 25 LINES =====")
lines = [l for l in text.splitlines() if l.strip()]
for l in lines[-25:]:
    print(l)
