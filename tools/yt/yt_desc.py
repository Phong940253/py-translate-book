# -*- coding: utf-8 -*-
"""Fetch the YouTube watch page and extract the video description."""
import json
import re

import requests

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0 Safari/537.36"
)
r = requests.get(
    "https://www.youtube.com/watch?v=FgekYLXB1fg",
    headers={"User-Agent": UA, "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.8"},
    timeout=30,
)
print("status:", r.status_code, "len:", len(r.text))

m = re.search(r'"shortDescription":"(.*?)"\s*,\s*"(?:isCrawlable|isLivePlayback)', r.text)
if m:
    desc = json.loads('"' + m.group(1) + '"')
    print("=== DESCRIPTION ===")
    print(desc)
else:
    # fallback: try ytInitialData
    m2 = re.search(r'"description":\{"simpleText":"(.*?)"\}', r.text)
    if m2:
        print("=== simpleText ===")
        print(json.loads('"' + m2.group(1) + '"'))
    else:
        # dump any visible description-ish snippets
        for kw in ["truyện", "Truyện", "tiểu thuyết", "tiểu thư"]:
            for mm in re.finditer(re.escape(kw), r.text):
                s = max(0, mm.start() - 200)
                print(repr(r.text[s:mm.end() + 200]))
                print("---")
                break
