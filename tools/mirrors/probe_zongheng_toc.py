# -*- coding: utf-8 -*-
"""Probe the Zongheng detail page for its chapter-list API.

The Nuxt detail page renders the catalog tab asynchronously.  This probe opens
it in undetected Chrome, captures performance-log network requests, and prints
any request that looks like a chapter/catalog API.  It also saves the rendered
HTML so the chapter links can be inspected.

Usage:
  python tools/mirrors/probe_zongheng_toc.py [book_id]
"""

import io
import json
import os
import sys
import time

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)

import crawler.shu69 as shu69  # noqa: E402
from bs4 import BeautifulSoup  # noqa: E402


def main():
    bid = sys.argv[1] if len(sys.argv) > 1 else "1327709"
    uc = shu69._load_uc()
    opts = uc.ChromeOptions()
    opts.add_argument("--start-minimized")
    opts.add_argument("--disable-gpu")
    opts.set_capability("goog:loggingPrefs", {"performance": "ALL"})
    driver = uc.Chrome(options=opts, version_main=155)
    try:
        url = f"https://www.zongheng.com/detail/{bid}?tabsName=catalogue"
        driver.get(url)
        for _ in range(20):
            time.sleep(1)
            links = driver.execute_script(
                "return Array.from(document.querySelectorAll('a')).filter(a=>/第\\d+章/.test(a.innerText)).length"
            )
            if links and links > 10:
                break
        html = driver.page_source
        out = os.path.join(HERE, f"zongheng_{bid}_rendered.html")
        with open(out, "w", encoding="utf-8") as f:
            f.write(html)
        print("TITLE:", driver.title)
        print("URL:", driver.current_url)
        print("LEN:", len(html), "->", out)

        soup = BeautifulSoup(html, "html.parser")
        chapters = []
        for a in soup.find_all("a", href=True):
            t = a.get_text(" ", strip=True)
            if t and "第" in t and "章" in t:
                chapters.append((a["href"], t))
        print("chapter links:", len(chapters))
        for x in chapters[:5]:
            print(" ", x)
        print(" ...")
        for x in chapters[-5:]:
            print(" ", x)

        print("--- network ---")
        seen = set()
        for entry in driver.get_log("performance"):
            try:
                msg = json.loads(entry["message"])["message"]
            except Exception:
                continue
            if msg.get("method") not in ("Network.requestWillBeSent", "Network.responseReceived"):
                continue
            params = msg.get("params", {})
            req_url = params.get("request", {}).get("url") or params.get("response", {}).get("url", "")
            if not req_url or req_url in seen:
                continue
            low = req_url.lower()
            if any(k in low for k in ("chapter", "catalog", "api", "book/1327709", "detail/1327709")):
                seen.add(req_url)
                print(msg["method"], req_url[:300])
    finally:
        try:
            driver.quit()
        except Exception:
            pass


if __name__ == "__main__":
    main()
