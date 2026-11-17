# -*- coding: utf-8 -*-
"""Find how the watermark is embedded in the HTML."""
import re

import requests

H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
r = requests.get("https://xszj.org/b/336003/c/1772342", headers=H, timeout=30)
r.encoding = "utf-8"
# find the paragraph that ends with the watermark
i = r.text.find("新生代表")
print(r.text[i - 100 : i + 300])
print("=== search for Ι / Ｅ raw ===")
for m in re.finditer(r"M\.Ι\.|Ｅ|M\.", r.text):
    s = max(0, m.start() - 60)
    print(repr(r.text[s : m.end() + 40]))
    print("---")
