# -*- coding: utf-8 -*-
"""Try youtubetotranscript.com for the transcript."""
import re

import requests

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0 Safari/537.36"
)
s = requests.Session()
s.headers.update({"User-Agent": UA})

url = "https://youtubetotranscript.com/transcript?v=FgekYLXB1fg&current_language_code=vi"
r = s.get(url, timeout=60)
print("status:", r.status_code, "len:", len(r.text))

# transcript segments live in <p class="transcript-segment">...</p>
segs = re.findall(r'<p[^>]*class="[^"]*transcript-segment[^"]*"[^>]*>(.*?)</p>', r.text, re.S)
print("segments:", len(segs))
if segs:
    import html as h
    texts = [h.unescape(re.sub(r"<[^>]+>", "", x)).strip() for x in segs]
    out = "\n".join(texts)
    with open(r"C:\Users\phong\AppData\Local\Temp\opencode\yt_transcript_vi.txt", "w", encoding="utf-8") as f:
        f.write(out)
    print("=== FIRST 30 ===")
    for t in texts[:30]:
        print(t)
else:
    m = re.search(r"transcript", r.text)
    print("contains 'transcript':", bool(m))
    print(r.text[:800])
