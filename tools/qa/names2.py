# -*- coding: utf-8 -*-
"""Find two-token personal names in the transcript."""
import collections
import re

text = open(
    r"C:\Users\phong\AppData\Local\Temp\opencode\yt_transcript_vi.txt",
    encoding="utf-8",
).read()
# join wrapped lines first
flat = " ".join(text.split())

surname = ["Mục", "Tạ", "Kiều", "Giang", "Cảnh", "Tống", "Sầm", "Diệp", "Lục", "Trương", "Tinh"]
given = [
    "Nam", "Ca", "Kim", "Hằng", "Dao", "Hỏa", "Vũ", "Miên", "Mộc", "Dịch", "Mộng",
    "Thu", "Kỳ", "Văn", "Vọng", "Giao", "Hân", "Yên", "Nhược", "Băng", "Nhiên",
    "Châu", "Lam", "Hà", "Thanh", "Uyển", "Vy", "An", "Đình", "Phàm", "Triết",
    "Ngôn", "Cung", "Tiêu", "Lăng", "Du", "Hàn", "Viêm", "Nguyệt", "Tuyết", "Linh",
]

cnt = collections.Counter()
for s in surname:
    for g in given:
        for pat in [rf"\b{s} {g}\b", rf"\b{s} {g} [A-Z][a-zà-ỵ]+\b"]:
            for m in re.finditer(pat, flat):
                cnt[m.group(0)] += 1

for name, c in cnt.most_common(60):
    if c >= 5:
        print(c, name)
