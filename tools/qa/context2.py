# -*- coding: utf-8 -*-
"""Show contexts for several names to identify the cast."""
import re

text = open(
    r"C:\Users\phong\AppData\Local\Temp\opencode\yt_transcript_vi.txt",
    encoding="utf-8",
).read()
flat = " ".join(text.split())

for name in ["Tạ Kiệt", "Tinh Dao", "Tinh Hỏa", "Mục Ca", "Tạ Tư Nhiên", "Mục Ngọc Dịch", "Tinh Tỷ"]:
    print(f"===== {name} =====")
    hits = list(re.finditer(re.escape(name), flat))
    print("count:", len(hits))
    for m in hits[:2]:
        s = max(0, m.start() - 200)
        print(flat[s : m.end() + 200])
        print("---")
    print()
