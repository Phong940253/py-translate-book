# -*- coding: utf-8 -*-
"""Probe xszj.org: full TOC + one chapter page structure."""
import re
import sys

import requests

H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}


def get(url):
    r = requests.get(url, headers=H, timeout=30)
    r.encoding = "utf-8"
    return r


r = get("https://xszj.org/b/336003/cs/1")
print("TOC page:", r.status_code, len(r.text))
chaps = re.findall(
    r'<a href="(/b/336003/c/\d+)" title="([^"]+)" rel="chapter">', r.text
)
print("chapters found:", len(chaps))
for c in chaps[:3]:
    print(" ", c)
print("  ...")
for c in chaps[-3:]:
    print(" ", c)

# pagination?
pages = re.findall(r'/b/336003/cs/(\d+)', r.text)
print("cs pages seen:", sorted(set(pages)))

r2 = get("https://xszj.org/b/336003/c/1772342")
print()
print("chapter page:", r2.status_code, len(r2.text))
m = re.search(r"<h1>(.*?)</h1>", r2.text, re.S)
print("h1:", m.group(1).strip() if m else None)
for pat in ['id="content"', 'id="chaptercontent"', 'class="content"', 'id="txt"']:
    print(pat, "->", pat in r2.text)
# dump the area around the content marker
i = r2.text.find("校花当众送奶茶")
print("--- context around first text occurrence ---")
print(r2.text[max(0, i - 300) : i + 600])
