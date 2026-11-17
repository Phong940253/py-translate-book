# -*- coding: utf-8 -*-
"""Search fanqienovel.com via a real browser (Selenium) and dump results.

Usage:
    python fanqie_search.py "query" [query2 ...] [--out DIR] [--head] [--wait N]

- Headless by default ("--headless=new"). If the search page shows a captcha or
  results never load, rerun with --head (a visible Chrome window opens) and solve
  the slider manually; the script waits --wait seconds per query before dumping.
- Dumps per-query: <out>/<slug>.json (anchors) and <out>/<slug>.txt (page text).
  Default out dir: temp/opencode/fq_search
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
import tempfile
import time
import urllib.parse

from selenium import webdriver
from selenium.webdriver.chrome.options import Options

DEFAULT_OUT = os.path.join(tempfile.gettempdir(), "opencode", "fq_search")


def make_driver(headless: bool) -> webdriver.Chrome:
    opts = Options()
    if headless:
        opts.add_argument("--headless=new")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--window-size=1400,1000")
    opts.add_argument("--lang=zh-CN")
    opts.add_argument("--no-first-run")
    opts.add_argument("--no-default-browser-check")
    opts.add_experimental_option("excludeSwitches", ["enable-automation"])
    opts.add_experimental_option("useAutomationExtension", False)
    opts.set_capability("goog:loggingPrefs", {"performance": "ALL"})
    return webdriver.Chrome(options=opts)


def slugify(s: str) -> str:
    return re.sub(r"\W+", "_", s).strip("_")[:60]


def extract(driver):
    anchors = driver.execute_script(
        "return Array.from(document.querySelectorAll('a'))"
        ".map(a => ({href: a.href, text: (a.innerText || '').trim()}))"
        ".filter(a => a.text)")
    text = driver.execute_script("return document.body.innerText")
    return anchors, text


def net_and_bodies(driver, url_part: str = "search_book"):
    """Read the performance log once: collect api URLs + response bodies."""
    urls, bodies = [], []
    try:
        entries = driver.get_log("performance")
    except Exception:
        return urls, bodies
    for entry in entries:
        try:
            msg = json.loads(entry["message"])["message"]
        except Exception:
            continue
        method = msg.get("method")
        if method == "Network.requestWillBeSent":
            u = msg.get("params", {}).get("request", {}).get("url", "")
            if re.search(r"/api/|search", u):
                urls.append(u)
        elif method == "Network.responseReceived":
            u = msg.get("params", {}).get("response", {}).get("url", "")
            if url_part not in u:
                continue
            rid = msg["params"].get("requestId")
            try:
                body = driver.execute_cdp_cmd("Network.getResponseBody", {"requestId": rid})
                bodies.append({"url": u, "body": body.get("body", "")})
            except Exception as e:
                bodies.append({"url": u, "error": str(e)})
    seen, out = set(), []
    for u in urls:
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out, bodies


def main() -> int:
    if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument("queries", nargs="+")
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--head", action="store_true", help="run with a visible window")
    ap.add_argument("--wait", type=float, default=7.0, help="seconds to wait after load")
    ap.add_argument("--shot", action="store_true", help="save full-page screenshots (readable font)")
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    driver = make_driver(headless=not args.head)
    try:
        for q in args.queries:
            url = "https://fanqienovel.com/search/" + urllib.parse.quote(q)
            print(f"\n===== QUERY: {q} -> {url}")
            driver.get(url)
            time.sleep(args.wait)
            try:
                anchors, text = extract(driver)
            except Exception as e:
                print("  extract error:", repr(e))
                anchors, text = [], ""
            try:
                apis, api_bodies = net_and_bodies(driver, "search_book")
            except Exception as e:
                apis, api_bodies = [], [{"error": repr(e)}]
            print(f"  network urls ({len(apis)}):")
            for u in apis[:25]:
                print("    ", u[:160])
            print(f"  api bodies captured: {len(api_bodies)}")
            for b in api_bodies:
                body = b.get("body") or ""
                if not body:
                    print("    (empty)", b.get("error", ""))
                    continue
                try:
                    j = json.loads(body)
                except Exception:
                    print("    (not json)", body[:120])
                    continue
                data = j.get("data") or {}
                books = (data.get("search_book_data_list")
                         or data.get("book_data") or data.get("books")
                         or data.get("book_list") or [])
                print(f"    keys={list(j.keys())} total={data.get('total_count')} "
                      f"book_rows={len(books)} authors={len(data.get('search_author_data_list') or [])}")
                for bk in books:
                    if not isinstance(bk, dict):
                        print("      row:", str(bk)[:100])
                        continue
                    name = bk.get("book_name") or bk.get("title") or bk.get("name")
                    author = bk.get("author") or bk.get("author_name") or ""
                    absr = (bk.get("abstract") or bk.get("intro") or "")[:60].replace("\n", " ")
                    bid = bk.get("book_id") or bk.get("id") or ""
                    print(f"      {bid} | {name} | {author} | {absr}")
            seen = set()
            books = []
            for a in anchors:
                m = re.search(r"/page/(\d+)", a["href"])
                if not m:
                    continue
                bid = m.group(1)
                if bid in seen:
                    continue
                seen.add(bid)
                books.append({"bid": bid, "href": a["href"], "text": a["text"][:120]})
            print(f"  anchor-books: {len(books)}")
            for b in books[:30]:
                print(f"    {b['bid']} | {b['text']}")
            first = text.find("搜索结果")
            snippet = text[:4000]
            if first != -1:
                snippet = text[first:first + 4000]
            print("  --- page text (first 1500) ---")
            print("  " + snippet[:1500].replace("\n", "\n  "))
            sl = slugify(q)
            if args.shot:
                try:
                    png = driver.execute_cdp_cmd(
                        "Page.captureScreenshot",
                        {"format": "png", "captureBeyondViewport": True})
                    import base64
                    with open(os.path.join(args.out, sl + ".png"), "wb") as f:
                        f.write(base64.b64decode(png["data"]))
                    print("  screenshot:", os.path.join(args.out, sl + ".png"))
                except Exception as e:
                    print("  screenshot error:", repr(e))
            with open(os.path.join(args.out, sl + ".json"), "w", encoding="utf-8") as f:
                json.dump({"query": q, "url": url, "books": books, "apis": apis,
                           "api_bodies": api_bodies, "text": text}, f,
                          ensure_ascii=False, indent=1)
            with open(os.path.join(args.out, sl + ".txt"), "w", encoding="utf-8") as f:
                f.write(text)
    finally:
        driver.quit()
    print("\ndumps saved to", args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
