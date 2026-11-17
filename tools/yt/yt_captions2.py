# -*- coding: utf-8 -*-
"""Retry caption fetch with different formats/headers."""
import json
import re

import requests

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0 Safari/537.36"
)
s = requests.Session()
s.headers.update({
    "User-Agent": UA,
    "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.8",
    "Referer": "https://www.youtube.com/watch?v=FgekYLXB1fg",
})

r = s.get("https://www.youtube.com/watch?v=FgekYLXB1fg", timeout=30)
m = re.search(r'"captionTracks":(\[.*?\])', r.text)
tracks = json.loads(m.group(1))
t = tracks[0]
base = t["baseUrl"]
print("baseUrl head:", base[:120])

for fmt in ["srv3", "json3", "vtt"]:
    url = base + "&fmt=" + fmt
    rr = s.get(url, timeout=30)
    print(fmt, "->", rr.status_code, len(rr.text))
    if rr.text:
        print(rr.text[:600])
        print("...")
        break
