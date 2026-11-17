# -*- coding: utf-8 -*-
"""Extract YouTube caption tracks for the video and fetch the transcript head."""
import json
import re
import sys

import requests

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0 Safari/537.36"
)
s = requests.Session()
s.headers.update({"User-Agent": UA, "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.8"})

r = s.get("https://www.youtube.com/watch?v=FgekYLXB1fg", timeout=30)
m = re.search(r'"captionTracks":(\[.*?\])', r.text)
if not m:
    print("no captionTracks found")
    sys.exit(0)

tracks = json.loads(m.group(1))
print("tracks:", len(tracks))
for t in tracks:
    print(" -", t.get("languageCode"), t.get("kind", ""), t.get("name", {}).get("simpleText", ""))

# prefer vi auto captions, then any
pick = None
for t in tracks:
    if t.get("languageCode", "").startswith("vi"):
        pick = t
        break
if pick is None:
    pick = tracks[0]

url = pick.get("baseUrl")
print("fetching:", pick.get("languageCode"), pick.get("kind", "manual"))
rr = s.get(url + "&fmt=json3", timeout=30)
print("status:", rr.status_code, "len:", len(rr.text))

data = rr.json()
lines = []
for ev in data.get("events", []):
    segs = ev.get("segs")
    if segs:
        txt = "".join(seg.get("utf8", "") for seg in segs).replace("\n", " ").strip()
        if txt and txt != "\n":
            lines.append(txt)

print("total caption lines:", len(lines))
print("=== FIRST 40 LINES ===")
for l in lines[:40]:
    print(l)
