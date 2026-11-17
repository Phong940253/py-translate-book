# -*- coding: utf-8 -*-
"""Extract name candidates + Chinese-style honorifics from transcript 2."""
import collections
import re

text = open(
    r"C:\Users\phong\AppData\Local\Temp\opencode\yt_transcript_vi2.txt",
    encoding="utf-8",
).read()
flat = " ".join(text.split())

# honorific patterns: <Name> thiếu gia / tiểu thư / tiên sinh / phu nhân / tiểu thư
print("=== honorifics ===")
for suf in ["thiếu gia", "tiểu thư", "tiên sinh", "phu nhân", "thiếu gia", "tiểu công tử", "lão gia"]:
    for m in re.finditer(rf"\b([A-Z][a-zà-ỵ]+(?: [A-Z][a-zà-ỵ]+)?) {suf}\b", flat):
        print(f"  {m.group(0)}")

# name bigrams among known surname tokens
sur = ["Mục", "Tạ", "Kiều", "Giang", "Cảnh", "Tống", "Sầm", "Diệp", "Lục", "Trương", "Tinh", "Vọng", "Hàn", "Lâm", "Hạ", "Tô", "Dương", "Phương", "Ôn", "Kỳ"]
given = ["Nam", "Ca", "Kim", "Hằng", "Dao", "Hỏa", "Vũ", "Miên", "Mộc", "Dịch", "Mộng", "Thu", "Kỳ", "Văn", "Vọng", "Giao", "Hân", "Nhược", "Băng", "Nhiên", "Châu", "Lam", "Thanh", "Uyển", "Vy", "An", "Đình", "Phàm", "Triết", "Ngôn", "Tiêu", "Lăng", "Du", "Hàn", "Viêm", "Nguyệt", "Tuyết", "Linh", "Kiệt", "Tỷ", "Huynh", "Muội", "Nhi", "Dật", "Sâm"]
cnt = collections.Counter()
for s in sur:
    for g in given:
        for m in re.finditer(rf"\b{s} {g}\b", flat):
            cnt[m.group(0)] += 1

print()
print("=== name bigrams (>=8) ===")
for n, c in cnt.most_common(60):
    if c >= 8:
        print(c, n)

# three-token names
print()
print("=== possible full names ===")
trio = collections.Counter()
for m in re.finditer(r"\b([A-Z][a-zà-ỵ]+) ([A-Z][a-zà-ỵ]+) ([A-Z][a-zà-ỵ]+)\b", flat):
    trio[m.group(0)] += 1
for n, c in trio.most_common(40):
    if c >= 6:
        print(c, n)

# Chinese-retained terms
print()
print("=== sino terms ===")
for kw in ["Tiểu Thiên Kim", "bái kiến", "trưởng bối", "Hậu Thiên", "tiểu ca", "lão Trạch", "Vọng Kinh", "thiếu gia", "bảo bối", "A Muội", "A Ca", "tiểu bảo"]:
    c = flat.count(kw)
    if c:
        print(c, kw)
