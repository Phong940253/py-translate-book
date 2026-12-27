# -*- coding: utf-8 -*-
"""Download legado book-source collections, parse, dedup -> sources_clean.json"""
import io
import json
import os
import sys

import requests

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "legado_sources_clean.json")
BASE = "https://raw.githubusercontent.com/aoaostar/legado/master/sources/"
FILES = [
    "b778fe6b.json",   # 20.9MB
    "3bb7b751.json",   # 11.3MB
    "2a1f129b.json",   # 7.2MB
    "e29e19ee.json",   # 7.1MB
    "4dc410d1.json",   # 0.9MB
    "e3e5d620.json",   # 0.7MB
    "71e56d4f.json",   # 0.17MB
    "12212706.json",
    "19db2f5e.json",
    "3f067eb2.json",
    "5d6324c5.json",
    "856adf0e.json",
    "a03fcd8c.json",
]
XIU2 = "https://raw.githubusercontent.com/XIU2/Yuedu/master/shuyuan"

H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0"}


def load_list(text):
    """Return list-of-sources from various shapes."""
    text = text.strip().lstrip("\ufeff")
    try:
        data = json.loads(text)
    except Exception:
        # sometimes concatenated or jsonl
        items = []
        for line in text.splitlines():
            line = line.strip().rstrip("\n")
            if not line:
                continue
            try:
                items.append(json.loads(line))
            except Exception:
                pass
        return items
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for k in ("sources", "data", "bookSource", "list"):
            if isinstance(data.get(k), list):
                return data[k]
        return [data]
    return []


def main():
    all_src = []
    for fn in FILES:
        url = BASE + fn
        try:
            r = requests.get(url, headers=H, timeout=120)
            if r.status_code != 200:
                print(f"  {fn}: HTTP {r.status_code}")
                continue
            src = load_list(r.text)
            ok = sum(1 for s in src if isinstance(s, dict) and (s.get("bookSourceUrl") or s.get("bookSourceName")))
            print(f"  {fn}: {len(src)} items ({ok} srcs) bytes={len(r.text)}")
            all_src.extend([s for s in src if isinstance(s, dict)])
        except Exception as e:
            print(f"  {fn}: ERR {type(e).__name__} {str(e)[:80]}")
    try:
        r = requests.get(XIU2, headers=H, timeout=60)
        src = load_list(r.text)
        print(f"  XIU2 shuyuan: {len(src)} items")
        all_src.extend([s for s in src if isinstance(s, dict)])
    except Exception as e:
        print("  XIU2 ERR", e)

    # dedup by bookSourceUrl
    seen = {}
    for s in all_src:
        u = (s.get("bookSourceUrl") or "").strip().rstrip("/")
        if not u:
            continue
        if u not in seen:
            seen[u] = s
    print("total parsed:", len(all_src), "| deduped:", len(seen))

    if not seen:
        # Every download failed: keep the collection already on disk.
        print("nothing downloaded, left as it was:", OUT)
        return 1

    # stats: how many have usable searchUrl
    get_ok = 0
    post_ok = 0
    js = 0
    for s in seen.values():
        su = s.get("searchUrl") or ""
        if not su:
            continue
        if su.startswith("@js") or "<js>" in su:
            js += 1
        elif "POST" in su.upper() and "{{key}}" in su:
            post_ok += 1
        elif "{{key}}" in su or "{{Key}}" in su:
            get_ok += 1
    print("searchUrl: GET-like:", get_ok, "| POST-like:", post_ok, "| JS:", js)

    with open(OUT + ".tmp", "w", encoding="utf-8") as f:
        json.dump(list(seen.values()), f, ensure_ascii=False)
    os.replace(OUT + ".tmp", OUT)
    print("saved:", OUT)

    # show 番茄 source definitions
    for s in seen.values():
        name = s.get("bookSourceName") or ""
        if "番茄" in name:
            print("\n== FANQIE SOURCE:", name, "==")
            print("  url:", s.get("bookSourceUrl"))
            print("  searchUrl:", str(s.get("searchUrl"))[:500])
            rs = s.get("ruleSearch") or {}
            for k, v in (rs.items() if isinstance(rs, dict) else []):
                print(f"  ruleSearch.{k}:", str(v)[:300])


if __name__ == "__main__":
    sys.exit(main())
