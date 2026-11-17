# -*- coding: utf-8 -*-
"""Parse the second video's VTT and look for title mentions / story identity."""
import re

path = r"C:\Users\phong\AppData\Local\Temp\opencode\yt_d3gY.vi.vtt"
with open(path, encoding="utf-8") as f:
    raw = f.read()

lines = []
seen = set()
for line in raw.splitlines():
    line = line.strip()
    if not line or line == "WEBVTT" or "-->" in line or line.isdigit():
        continue
    if line.startswith(("Kind:", "Language:")):
        continue
    line = re.sub(r"<[^>]+>", "", line)
    if line and line not in seen:
        seen.add(line)
        lines.append(line)

out = "\n".join(lines)
with open(
    r"C:\Users\phong\AppData\Local\Temp\opencode\yt_transcript_vi2.txt",
    "w",
    encoding="utf-8",
) as f:
    f.write(out)

print("unique lines:", len(lines))
print("=== FIRST 12 ===")
for l in lines[:12]:
    print(l)
print("=== LAST 25 ===")
for l in lines[-25:]:
    print(l)

flat = " ".join(lines)
print()
for kw in ["tên truyện", "truyện tên", "tiểu thuyết", "tác giả", "Trung Quốc", "nguồn"]:
    for m in re.finditer(re.escape(kw), flat):
        s = max(0, m.start() - 120)
        print(f"[{kw}]", flat[s : m.end() + 160])
        print("---")
