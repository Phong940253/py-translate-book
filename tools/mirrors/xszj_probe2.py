# -*- coding: utf-8 -*-
"""Probe xszj.org deeper: TOC page /cs/1 structure + chapter pagination."""
import re

import requests

H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}


def get(url):
    r = requests.get(url, headers=H, timeout=30)
    r.encoding = "utf-8"
    return r


# --- 1. TOC page /cs/1: dump all links to /c/
r = get("https://xszj.org/b/336003/cs/1")
links = re.findall(r'<a[^>]*href="([^"]*/c/\d+)"[^>]*>', r.text)
print("cs/1: total /c/ links:", len(links))
for l in links[:5]:
    print(" ", l)
# raw dump of the main list area
i = r.text.find('id="list"')
if i < 0:
    i = r.text.find("章节目录")
print("--- cs/1 raw around list ---")
print(r.text[max(0, i - 200) : i + 2500])

# --- 2. chapter page: content div + pager
r2 = get("https://xszj.org/b/336003/c/1772342")
print()
print("=== chapter 1 page ===")
m = re.search(r'<div id="content"[^>]*>(.*?)</div>', r2.text, re.S)
if m:
    body = m.group(1)
    print("content len:", len(body))
    print(body[:500])
    print("...")
    print(body[-300:])
else:
    print("no content div matched")
# pager links (1/3 hints)
for pat in [r'下一页', r'下页', r'page', r'_\d+\.html', r'/c/\d+_\d+', r'\?page=']:
    hits = re.findall(pat + r'[^<"]{0,40}', r2.text)
    print(pat, "->", hits[:5])
