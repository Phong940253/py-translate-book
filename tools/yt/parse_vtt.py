# -*- coding: utf-8 -*-
"""Parse the downloaded VTT captions into plain text and show the head."""
import re

path = r"C:\Users\phong\AppData\Local\Temp\opencode\yt_FgekYLXB1fg.vi.vtt"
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
    line = re.sub(r"<[^>]+>", "", line)  # strip timing tags
    if line and line not in seen:
        seen.add(line)
        lines.append(line)

out = "\n".join(lines)
with open(
    r"C:\Users\phong\AppData\Local\Temp\opencode\yt_transcript_vi.txt",
    "w",
    encoding="utf-8",
) as f:
    f.write(out)

print("total unique lines:", len(lines))
print("=== FIRST 50 LINES ===")
for l in lines[:50]:
    print(l)
