# -*- coding: utf-8 -*-
"""Live smoke test for crawler.xszj (book 336003)."""
import sys

sys.path.insert(0, r"F:\learning\py-translate-book")

from crawler import xszj

s = xszj.new_session()
title, author, chapters = xszj.fetch_toc(s, "336003")
print("Book:", title)
print("Author:", author)
print("Chapters:", len(chapters))
print("first:", chapters[0])
print("last :", chapters[-1])

for url in [chapters[0]["url"], chapters[1]["url"]]:
    pt, paras = xszj.fetch_chapter(s, url)
    print()
    print("page_title:", pt)
    print("paras:", len(paras))
    print("first:", paras[0][:50])
    print("last :", paras[-1][:50])
