# -*- coding: utf-8 -*-
"""Dump the full chapter page + try ?page=2."""
import re

import requests

H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}


def get(url):
    r = requests.get(url, headers=H, timeout=30)
    r.encoding = "utf-8"
    return r


r = get("https://xszj.org/b/336003/c/1772342")
i = r.text.find('id="booktxt"')
print("=== from #booktxt to end of body ===")
print(r.text[i - 200 : i + 3000])
