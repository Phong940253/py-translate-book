# -*- coding: utf-8 -*-
"""Verify the two stitched sentences in chapter 1."""
import sys

sys.path.insert(0, r"F:\learning\py-translate-book")

from crawler import xszj

s = xszj.new_session()
_, paras = xszj.fetch_chapter(s, "https://xszj.org/b/336003/c/1772342")
for i, p in enumerate(paras):
    if "虽然这个未婚" in p or "众新生看到苏清洛" in p:
        print(i, "|", p)
