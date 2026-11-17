# -*- coding: utf-8 -*-
"""Search all screens of chapter 1 for the watermark."""
import re

import requests

H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
base = "https://xszj.org/b/336003/c/1772342"
for page in (1, 2, 3):
    u = base if page == 1 else f"{base}?page={page}"
    r = requests.get(u, headers=H, timeout=30)
    r.encoding = "utf-8"
    # find watermark chars
    for m in re.finditer(r"Ｍ|M\.Ι|Ι|Ｅ|\.Ｉ|。M", r.text):
        s = max(0, m.start() - 80)
        print(f"[page {page}]", repr(r.text[s : m.end() + 60]))
        print("---")
    print(f"page {page}: has 新生代表? {'新生代表' in r.text}")
