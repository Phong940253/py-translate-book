# -*- coding: utf-8 -*-
"""Local analysis: character substitutions site-vs-archive, junk patterns, ch153 content, metadata word counts."""
import io
import json
import re
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
HERE = r"C:\Users\phong\AppData\Local\Temp\opencode"
DATA = r"F:\learning\py-translate-book\data\7510071190824684568"


def flat(p):
    t = open(p, encoding="utf-8").read()
    lines = t.split("\n")
    title = lines[0]
    body = "".join(re.sub(r"[\s\u3000]+", "", l) for l in lines[1:])
    return title, body


title151, arch151 = flat(DATA + r"\raw\0151.txt")
print("raw/0151 title:", title151, "| len:", len(arch151))

s151 = re.sub(r"[^\u4e00-\u9fff，。！？：；“”‘’（）《》、—…]", "",
              open(HERE + r"\wb_ch151.txt", encoding="utf-8").read())
print("site ch151 len:", len(s151))

print("\n== char counts ==")
for ch in "四西直首已己":
    print(f"   {ch}: arch={arch151.count(ch)} site={s151.count(ch)}")

print("\n== arch contexts [四西] ==")
for m in list(re.finditer("[四西]", arch151))[:30]:
    print("   ...", arch151[max(0, m.start() - 8):m.start() + 9], "...")
print("== site contexts [四西] ==")
for m in list(re.finditer("[四西]", s151))[:30]:
    print("   ...", s151[max(0, m.start() - 8):m.start() + 9], "...")
print("== arch contexts [直] ==")
for m in list(re.finditer("直", arch151))[:40]:
    print("   ...", arch151[max(0, m.start() - 8):m.start() + 9], "...")
print("== site contexts [首] ==")
for m in list(re.finditer("首", s151))[:40]:
    print("   ...", s151[max(0, m.start() - 8):m.start() + 9], "...")
print("== arch contexts [已己] ==")
for m in list(re.finditer("[已己]", arch151))[:50]:
    print("   ...", arch151[max(0, m.start() - 8):m.start() + 9], "...")
print("== site contexts [已己] ==")
for m in list(re.finditer("[已己]", s151))[:50]:
    print("   ...", s151[max(0, m.start() - 8):m.start() + 9], "...")

print("\n== suspect patterns per site page ==")
for f in ("wb_ch151.txt", "wb_ch152.txt", "wb_ch153.txt", "wb_ch155.txt"):
    t = open(HERE + "\\" + f, encoding="utf-8").read()
    hits = {}
    for pat in ["首到", "直到", "首起", "直起", "一首", "一直", "己经", "已经", "而己", "而已", "高西", "高四",
                "西", "四", "首", "直"]:
        c = t.count(pat)
        if c:
            hits[pat] = c
    print(f"   {f}: {hits}")

h = open(HERE + r"\wb_ch151.html", encoding="utf-8").read()
print("\n@font-face in html:", "@font-face" in h)
for m in list(re.finditer(r"font-family\s*:\s*([^;\"'}]+)", h))[:12]:
    print("   font-family:", m.group(1)[:60].strip())
i = h.find("首起上身")
print("html around 「首起上身」:", repr(h[max(0, i - 260):i + 120]) if i != -1 else "NOT FOUND")
i2 = h.find("西那年")
print("html around 「西那年」:", repr(h[max(0, i2 - 140):i2 + 80]) if i2 != -1 else "NOT FOUND")

print("\n== wb_ch153.txt FULL ==")
print(re.sub(r"\s+", "", open(HERE + r"\wb_ch153.txt", encoding="utf-8").read()))

print("\n== placeholders ==")
for n in (152, 156, 158):
    p = DATA + rf"\raw\0{n:03d}.txt"
    c = open(p, encoding="utf-8").read()
    print(f"--- raw/{n:04d}.txt ---")
    print(c[:280])
    print()

import requests
ids = {152: "7543651848649966104", 153: "7543652057652150808", 154: "7544023232727220760",
       155: "7544026351372616216", 156: "7544331629351682584", 157: "7544756496727278104",
       158: "7545138799680946712"}
UA = ("Mozilla/5.0 (Linux; Android 10) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/126.0.0.0 Mobile Safari/537.36")
try:
    r = requests.get("https://novel.snssdk.com/api/novel/book/directory/detail/v1/",
                     params={"aid": "1967", "item_ids": ",".join(ids.values())},
                     headers={"User-Agent": UA}, timeout=25)
    j = r.json()
    data = j.get("data")
    print("\nmetadata data type:", type(data).__name__)
    if isinstance(data, dict):
        print("keys:", list(data.keys())[:15])
        rows = data.get("chapterList") or data.get("chapters") or []
    elif isinstance(data, list):
        rows = data
    else:
        rows = []
    if not rows:
        print("raw snippet:", json.dumps(j, ensure_ascii=False)[:500])
    for c in rows:
        if isinstance(c, dict):
            wc = c.get("chapterWordNumber") or c.get("wordCount") or c.get("chapter_word_number")
            print("  wc=", wc, "|", str(c.get("title"))[:56], "|", c.get("itemId") or c.get("item_id"))
        else:
            print("  row:", str(c)[:100])
except Exception as e:
    print("meta ERR", type(e).__name__, str(e)[:120])
