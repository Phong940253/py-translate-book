# -*- coding: utf-8 -*-
"""Fetch YouTube transcript via innertube get_transcript endpoint."""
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
    "Content-Type": "application/json",
})

r = s.get("https://www.youtube.com/watch?v=FgekYLXB1fg", timeout=30)

# extract getTranscriptEndpoint params
m = re.search(r'"getTranscriptEndpoint":\{"params":"([^"]+)"', r.text)
print("params found:", bool(m))
if not m:
    raise SystemExit(0)

params = m.group(1)
# find innertube API key
mk = re.search(r'"INNERTUBE_API_KEY":"([^"]+)"', r.text)
key = mk.group(1) if mk else ""
print("key:", key[:8], "...")

payload = {"context": {"client": {"clientName": "WEB", "clientVersion": "2.20240401.00.00"}}, "params": params}
url = f"https://www.youtube.com/youtubei/v1/get_transcript?key={key}"
rr = s.post(url, json=payload, timeout=30)
print("status:", rr.status_code, "len:", len(rr.text))

if rr.text:
    data = rr.json()
    # walk to find text segments
    def walk(o, out):
        if isinstance(o, dict):
            if "transcriptSegmentRenderer" in o:
                seg = o["transcriptSegmentRenderer"]
                t = seg.get("snippet", {}).get("runs", [])
                txt = "".join(x.get("text", "") for x in t).strip()
                if txt:
                    out.append(txt)
            for v in o.values():
                walk(v, out)
        elif isinstance(o, list):
            for v in o:
                walk(v, out)

    lines = []
    walk(data, lines)
    print("lines:", len(lines))
    print("=== FIRST 40 ===")
    for l in lines[:40]:
        print(l)
