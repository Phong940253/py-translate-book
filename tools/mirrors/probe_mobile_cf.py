# -*- coding: utf-8 -*-
"""Probe a Cloudflare-protected novel mirror with a mobile Chrome profile.

Usage:
  python tools/mirrors/probe_mobile_cf.py <url> [out_prefix]

Saves <out_prefix>_page.html and prints title, length and the first body
paragraphs.  Useful to discover whether a site only serves chapter text to
mobile user agents.
"""
import io
import os
import sys
import time

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, r"F:\learning\py-translate-book")

import crawler.shu69 as shu69  # noqa: E402

MOBILE_UA = (
    "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/155.0.0.0 Mobile Safari/537.36"
)


def main():
    url = sys.argv[1]
    prefix = sys.argv[2] if len(sys.argv) > 2 else "probe_mobile"
    uc = shu69._load_uc()
    opts = uc.ChromeOptions()
    opts.add_argument("--start-minimized")
    opts.add_argument("--disable-gpu")
    opts.add_argument(f"--user-agent={MOBILE_UA}")
    opts.add_argument("--window-size=430,900")
    driver = uc.Chrome(options=opts, version_main=155)
    try:
        driver.get(url)
        for _ in range(30):
            time.sleep(2)
            title = driver.title or ""
            if title and "Just a moment" not in title and "检查您的浏览器" not in title:
                break
        html = driver.page_source
        out = os.path.join(HERE, f"{prefix}_page.html")
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(html)
        print(f"TITLE: {driver.title}")
        print(f"UA: {driver.execute_script('return navigator.userAgent')}")
        print(f"URL: {driver.current_url}")
        print(f"LEN: {len(html)} -> {out}")
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "html.parser")
        node = soup.find("div", id="chaptercontent") or soup.find("div", class_="content")
        if node:
            text = node.get_text("\n", strip=True)
            print(f"CONTENT LEN: {len(text)}")
            print(text[:800])
    finally:
        try:
            driver.quit()
        except Exception:
            pass


if __name__ == "__main__":
    main()
