# -*- coding: utf-8 -*-
"""Probe a mianhuatang-style mirror chapter page in real Chrome.

The site serves only the first part of a chapter to plain HTTP clients and
loads the rest with an obfuscated script.  This probe sets the site's trivial
Cloudflare clearance cookie and waits for the script to finish.

Usage:
  python tools/mirrors/probe_mht.py <url> [out_prefix] [--mobile]
"""
import io
import os
import sys
import time

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, r"F:\learning\py-translate-book")

import crawler.shu69 as shu69  # noqa: E402

DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/155.0.0.0 Safari/537.36"
)
MOBILE_UA = (
    "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/155.0.0.0 Mobile Safari/537.36"
)


def main():
    url = sys.argv[1]
    prefix = sys.argv[2] if len(sys.argv) > 2 else "probe_mht"
    mobile = "--mobile" in sys.argv
    uc = shu69._load_uc()
    opts = uc.ChromeOptions()
    opts.add_argument("--start-minimized")
    opts.add_argument("--disable-gpu")
    opts.add_argument(f"--user-agent={MOBILE_UA if mobile else DESKTOP_UA}")
    driver = uc.Chrome(options=opts, version_main=155)
    try:
        driver.get("https://www.mianhuatang123.com/")
        time.sleep(2)
        driver.add_cookie({"name": "__sc_clearance", "value": "1", "domain": ".mianhuatang123.com", "path": "/"})
        driver.get(url)
        last = -1
        stable = 0
        for _ in range(30):
            time.sleep(1)
            try:
                text = driver.execute_script(
                    "const n=document.getElementById('chaptercontent');return n?n.innerText:''"
                )
            except Exception:
                text = ""
            size = len(text)
            if size == last:
                stable += 1
            else:
                stable = 0
            last = size
            if size > 1200 and "更多内容加载中" not in text and stable >= 2:
                break
        html = driver.page_source
        out = os.path.join(HERE, f"{prefix}_page.html")
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(html)
        print(f"TITLE: {driver.title}")
        print(f"URL: {driver.current_url}")
        print(f"COOKIES: {driver.get_cookies()}")
        print(f"DOC COOKIE: {driver.execute_script('return document.cookie')}")
        print(f"HAS var c: {'var c=' in html}")
        print(f"LEN: {len(html)} -> {out}")
        print(f"CONTENT: {last}")
        print("TAIL:", text[-300:])
    finally:
        try:
            driver.quit()
        except Exception:
            pass


if __name__ == "__main__":
    main()
