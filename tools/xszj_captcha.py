# -*- coding: utf-8 -*-
"""Fetch an xszj search captcha image to temp so it can be read visually.

Usage: python tools/xszj_captcha.py            -> saves image, prints id
       python tools/xszj_captcha.py ID CODE    -> performs the search
"""
import base64
import io
import json
import os
import re
import sys
import urllib.parse

import requests

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

OUT_DIR = os.path.join(os.environ.get("TEMP", "."), "opencode")
os.makedirs(OUT_DIR, exist_ok=True)
IMG = os.path.join(OUT_DIR, "xszj_captcha.png")
IDFILE = os.path.join(OUT_DIR, "xszj_captcha_id.txt")

UA = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Referer": "https://xszj.org/",
}

Q = "重生高考前99天"

if len(sys.argv) >= 3:
    cid, code = sys.argv[1], sys.argv[2]
    url = (
        "https://xszj.org/s?keyword="
        + urllib.parse.quote(Q)
        + "&id="
        + urllib.parse.quote(cid)
        + "&code="
        + urllib.parse.quote(code)
    )
    r = requests.get(url, headers=UA, timeout=20)
    r.encoding = "utf-8"
    print("status", r.status_code, len(r.text), r.url)
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(r.text, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    text = re.sub(r"\n{3,}", "\n\n", soup.get_text("\n", strip=True))
    print(text[:3000])
    print("--- book links ---")
    for a in soup.find_all("a", href=True):
        h = a["href"]
        if re.search(r"/b/\d+", h):
            print("  ", h, "|", a.get_text(strip=True)[:60])
else:
    s = requests.Session()
    s.headers.update(UA)
    r = s.post("https://xszj.org/code", timeout=20)
    data = r.json()
    print("Code:", data.get("Code"), "CId:", data.get("CId"))
    img_b64 = data["Image"].split(",", 1)[-1]
    with open(IMG, "wb") as f:
        f.write(base64.b64decode(img_b64))
    with open(IDFILE, "w") as f:
        f.write(data["CId"])
    print("image:", IMG, os.path.getsize(IMG), "bytes")
    print("id:", data["CId"])
