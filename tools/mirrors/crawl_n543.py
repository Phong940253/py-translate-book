# -*- coding: utf-8 -*-
"""Crawl missing chapters (71, 78-260) of fanqie book 7525855186523262014
from novel543.com (稷下書院) mirror via CF-clearance cookies exported from UC-Chrome.
Writes data/<bid>/raw/NNNN.txt in the same format as the fanqie archive crawl:
  line 0 : simplified chapter title (from chapters.json)
  body   : one paragraph per line, prefixed with ideographic spaces.
"""
import io
import json
import os
import re
import sys
import time

import opencc
import requests

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

BID = "7525855186523262014"
ROOT = r"F:\learning\py-translate-book\data" + "\\" + BID
COOKIES = r"C:\Users\phong\AppData\Local\Temp\opencode\n543_cookies.json"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/155.0.0.0 Safari/537.36"
)
DELAY = 1.2
cc = opencc.OpenCC("t2s")

with open(os.path.join(ROOT, "chapters.json"), encoding="utf-8") as f:
    meta = json.load(f)
titles = {int(c["ordernum"]): c["title"] for c in meta["chapters"]}

s = requests.Session()
s.headers.update({"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"})
with open(COOKIES, encoding="utf-8") as f:
    for c in json.load(f):
        s.cookies.set(
            c["name"], c.get("value", ""),
            domain=c.get("domain") or "www.novel543.com", path=c.get("path") or "/",
        )

BOILERPLATE = ("温馨提示", "本章完", "記住本站", "记住本站", "天才一秒記住")


def fetch_page(page):
    r = s.get("https://www.novel543.com" + page, timeout=25)
    r.encoding = "utf-8"
    return r


def chapter_paras(n):
    """Return list of paragraphs (simplified) for chapter n, following _2/_3 parts."""
    paras = []
    page = "/0823670135/8096_%d.html" % n
    seen = set()
    while page and page not in seen:
        seen.add(page)
        r = fetch_page(page)
        if r.status_code != 200:
            raise RuntimeError("HTTP %d at %s" % (r.status_code, page))
        t = r.text
        if "Just a moment" in t:
            raise RuntimeError("CF challenge at %s (cookies expired?)" % page)
        cm = re.search(
            r"<div class=\"content[^>]*>([\s\S]*?)<div class=\"warp my-5 foot-nav\"", t
        )
        if not cm:
            cm = re.search(r"<div class=\"content[^>]*>([\s\S]*)", t)
        seg = cm.group(1) if cm else ""
        for p in re.findall(r"<p[^>]*>([\s\S]*?)</p>", seg):
            txt = re.sub(r"<[^>]+>", "", p).replace("\u3000", " ").strip()
            if txt:
                paras.append(txt)
        nm = re.search(
            r"href=\"(/0823670135/8096_%d(?:_\d+)?\.html)\"\s*>下一章" % n, t
        )
        if nm and re.search(r"_%d_\d+\.html" % n, nm.group(1)):
            page = nm.group(1)
        else:
            page = None
        time.sleep(DELAY)
    return paras


def clean_join(paras):
    text = cc.convert("".join(paras))
    for kw in BOILERPLATE:
        i = text.find(kw)
        if i > 400:
            text = text[:i]
            break
    return text


targets = [71] + list(range(78, 261))
raw_dir = os.path.join(ROOT, "raw")
ok, fail = [], []
for idx, n in enumerate(targets, 1):
    path = os.path.join(raw_dir, "%04d.txt" % n)
    try:
        paras = chapter_paras(n)
        text = clean_join(paras)
        if len(text) < 500:
            raise RuntimeError("too short: %d chars" % len(text))
        with open(path + ".part", "w", encoding="utf-8", newline="\n") as f:
            f.write(titles[n] + "\n")
            for p in paras:
                p2 = cc.convert(p)
                for kw in BOILERPLATE:
                    i = p2.find(kw)
                    if i > 400:
                        p2 = p2[:i]
                        break
                if p2.strip():
                    f.write("\u3000\u3000" + p2.strip() + "\n")
        os.replace(path + ".part", path)
        ok.append((n, len(text)))
        print("[%3d/%d] ch%03d ok %5d chars" % (idx, len(targets), n, len(text)))
    except Exception as e:  # noqa: BLE001 - report and continue
        fail.append((n, str(e)[:100]))
        print("[%3d/%d] ch%03d FAIL %s" % (idx, len(targets), n, e))
    time.sleep(DELAY)

print("==== done: ok=%d fail=%d" % (len(ok), len(fail)))
for n, err in fail:
    print("  FAIL ch%d: %s" % (n, err))
