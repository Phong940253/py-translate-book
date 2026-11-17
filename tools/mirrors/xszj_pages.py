# -*- coding: utf-8 -*-
"""Inspect chapter 1 screens: separators / cut sentences at page joins."""
import sys

import requests

sys.path.insert(0, r"F:\learning\py-translate-book")

H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

url = "https://xszj.org/b/336003/c/1772342"
for page in (1, 2, 3):
    u = url if page == 1 else f"{url}?page={page}"
    r = requests.get(u, headers=H, timeout=30)
    r.encoding = "utf-8"
    import re

    m = re.search(r'<div id="booktxt"[^>]*>(.*?)</div>\s*(?:<div id="content_2"|<div class="chapter-share)', r.text, re.S)
    body = m.group(1) if m else ""
    ps = re.findall(r"<p>(.*?)</p>", body, re.S)
    ps = [p.strip() for p in ps if p.strip()]
    print(f"--- page {page}: {len(ps)} paras")
    print("  first:", ps[0][:40] if ps else None)
    print("  last3:")
    for p in ps[-3:]:
        print("   |", p[:60])
