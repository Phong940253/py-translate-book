# -*- coding: utf-8 -*-
"""Extract VTT captions near a timestamp and find family names."""
import re

path = r"C:\Users\phong\AppData\Local\Temp\opencode\yt_FgekYLXB1fg.vi.vtt"
with open(path, encoding="utf-8") as f:
    raw = f.read()

# VTT blocks: timing line like "00:01:23.456 --> 00:01:25.789"
blocks = re.split(r"\n\s*\n", raw)
target = 8427  # seconds

def ts_to_sec(t):
    h, m, s = t.split(":")
    s = s.replace(",", ".")
    return int(h) * 3600 + int(m) * 60 + float(s)

near = []
for b in blocks:
    lines = b.strip().splitlines()
    if not lines or "-->" not in lines[0]:
        continue
    m = re.match(r"(\d\d:\d\d:\d\d\.\d+)\s+-->\s+(\d\d:\d\d:\d\d\.\d+)", lines[0])
    if not m:
        continue
    start = ts_to_sec(m.group(1))
    if abs(start - target) < 60:
        text = " ".join(
            re.sub(r"<[^>]+>", "", l).strip() for l in lines[1:] if l.strip() and "-->" not in l
        )
        near.append((start, text))

print(f"=== around {target}s: {len(near)} blocks ===")
for start, text in near:
    print(f"[{int(start//3600):02d}:{int(start%3600//60):02d}:{int(start%60):02d}] {text}")

# family mentions across the whole transcript
flat = " ".join(" ".join(b.split()) for b in blocks)
print()
print("=== nhà họ X ===")
cnt = {}
for m in re.finditer(r"nhà họ ([A-Z][a-z]+)", flat):
    cnt[m.group(1)] = cnt.get(m.group(1), 0) + 1
for k, v in sorted(cnt.items(), key=lambda x: -x[1]):
    print(v, k)
