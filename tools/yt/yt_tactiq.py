# -*- coding: utf-8 -*-
"""Try the Tactiq YouTube transcript API for the video."""
import json

import requests

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0 Safari/537.36"
)
url = "https://tactiq-apps-prod.tactiq.io/transcript"
payload = {
    "videoUrl": "https://www.youtube.com/watch?v=FgekYLXB1fg",
    "langCode": "vi",
}
r = requests.post(url, json=payload, headers={"User-Agent": UA}, timeout=60)
print("status:", r.status_code, "len:", len(r.text))
try:
    data = r.json()
except Exception:
    print(r.text[:500])
    raise SystemExit

print("keys:", list(data.keys()))
captions = data.get("captions", [])
print("captions:", len(captions))
out = []
for c in captions:
    out.append(c.get("text", ""))

full = "\n".join(out)
with open(r"C:\Users\phong\AppData\Local\Temp\opencode\yt_transcript_vi.txt", "w", encoding="utf-8") as f:
    f.write(full)
print("=== FIRST 30 LINES ===")
for line in out[:30]:
    print(line)
