# -*- coding: utf-8 -*-
"""Phase 2: re-fetch sweep hits, find REAL book entries (title-in-anchor or author name).

Usage: python legado_phase2.py [hits.json [title [author]]]
"""
import concurrent.futures as cf
import io
import json
import os
import re
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import legado_sweep  # noqa: E402
from legado_sweep import build_request, get_session, log  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
HITS = os.path.join(HERE, "legado_hits.json")
SRC_FILE = os.path.join(HERE, "legado_sources_clean.json")
OUT = os.path.join(HERE, "legado_phase2.json")

TITLE = "逃进校霸怀里"
AUTHOR = "海盐柚子奶"

TIMEOUT = 12


def mentions(content, name):
    """Whether the page bytes hold ``name`` in either encoding the sites use."""
    return any(nd in content for nd, _ in legado_sweep.make_needles(name)) if name else False


def decode_best(content):
    for enc in ("utf-8", "gbk", "big5"):
        try:
            t = content.decode(enc)
            if TITLE in t or (AUTHOR and AUTHOR in t):
                return t
        except Exception:
            pass
    return content.decode("utf-8", errors="ignore")


def strip_boilerplate_regions(html):
    """Blank out <title>, <meta>, <script>, query echoes so anchor search is meaningful."""
    h = re.sub(r"<script[\s\S]*?</script>", " ", html, flags=re.I)
    h = re.sub(r"<style[\s\S]*?</style>", " ", h, flags=re.I)
    h = re.sub(r"<meta[^>]*>", " ", h, flags=re.I)
    h = re.sub(r"<title[\s\S]*?</title>", " ", h, flags=re.I)
    h = re.sub(r"<!--[\s\S]*?-->", " ", h)
    return h


def analyze(name, req_url, content):
    txt = decode_best(content)
    out = {"name": name, "req": req_url, "author_hit": False, "anchor_links": [], "nearby": []}
    if mentions(content, AUTHOR):
        out["author_hit"] = True
    clean = strip_boilerplate_regions(txt)
    # anchor whose text (or nested tags) contains title
    for m in re.finditer(r"<a\s[^>]*href=[\"']?([^\"'>\s]+)[\"']?[^>]*>([\s\S]{0,200}?)</a>", clean, re.I):
        href, inner = m.group(1), m.group(2)
        text = re.sub(r"<[^>]+>", "", inner)
        if TITLE in text:
            out["anchor_links"].append({"href": href, "text": re.sub(r"\s+", " ", text)[:120]})
    # generic: title occurrence in clean text near an href (for non-anchor layouts)
    if not out["anchor_links"]:
        for m in list(re.finditer(re.escape(TITLE), clean))[:3]:
            seg = clean[max(0, m.start() - 500):m.start() + 500]
            hrefs = re.findall(r"href=[\"']([^\"']+)[\"']", seg)
            out["nearby"].extend(hrefs[:5])
    return out


def fetch(item):
    name, src = item
    built = build_request(src)
    if not built:
        return None
    url, method, data, headers = built
    s = get_session()
    try:
        if method == "GET":
            r = s.get(url, headers=headers, timeout=TIMEOUT, allow_redirects=True)
        else:
            r = s.request(method, url, data=data, headers=headers, timeout=TIMEOUT, allow_redirects=True)
        if not mentions(r.content, TITLE) and not mentions(r.content, AUTHOR):
            return None
        return analyze(name, url, r.content)
    except Exception:
        return None


def main():
    global HITS, OUT, TITLE, AUTHOR
    if len(sys.argv) > 1:
        HITS = sys.argv[1]
    if len(sys.argv) > 2:
        TITLE = sys.argv[2]
        # Search for this book too: the request is built from the sweep's
        # keyword, and the default author belongs to the default title.
        legado_sweep.KEYWORD = TITLE
        AUTHOR = sys.argv[3] if len(sys.argv) > 3 else ""
        OUT = os.path.join(HERE, "legado_phase2_" + re.sub(r"\W+", "_", TITLE) + ".json")
    log(f"phase2: hits={os.path.basename(HITS)} title={TITLE!r} out={os.path.basename(OUT)}")
    hits = json.load(open(HITS, encoding="utf-8"))
    srcs = json.load(open(SRC_FILE, encoding="utf-8"))
    by_url = {}
    for s in srcs:
        u = (s.get("bookSourceUrl") or "").strip()
        if u and u not in by_url:
            by_url[u] = s
    items = []
    for h in hits:
        s = by_url.get(h.get("srcUrl") or "")
        if s:
            items.append((h["name"], s))
    log(f"phase2: {len(items)} hit-sources")

    results = []
    done = 0
    t0 = time.time()
    with cf.ThreadPoolExecutor(max_workers=16) as ex:
        futs = [ex.submit(fetch, it) for it in items]
        for fut in cf.as_completed(futs):
            done += 1
            try:
                res = fut.result()
            except Exception:
                res = None
            if res and (res["author_hit"] or res["anchor_links"] or res["nearby"]):
                results.append(res)
                tag = "AUTHOR!" if res["author_hit"] else "anchor"
                links = [a["href"] for a in res["anchor_links"]][:3]
                log(f"  [{tag}] {res['name']} | links={links or res['nearby'][:3]}")
            if done % 50 == 0:
                log(f"... {done}/{len(items)} ({time.time()-t0:.0f}s) real={len(results)}")

    log(f"DONE | real candidates: {len(results)}")
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=1)
    log("saved", OUT)


if __name__ == "__main__":
    main()
