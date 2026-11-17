# -*- coding: utf-8 -*-
"""Find which raw strings make BeautifulSoup emit the bare `p>` corruption."""
import sys

from bs4 import BeautifulSoup

sys.stdout.reconfigure(encoding="utf-8")

candidates = [
    "<p>a</p>",
    "<p>a p>",
    "<p>a</p >",
    "<p>a</ p>",
    "<p>a</\tp>",
    "<p>a</p\n>",
    "<p>a</p\n<p>b</p>",
    "<p>a</p <p>b</p>",
    "<p>a</p<<p>b</p>",
    "<p>a<3 b</p>",
    "<p>a< b</p>",
    "<p>a<3</p><p>b</p>",
    "<p>a < b</p><p>b</p>",
    "<p>a</p\n\n<p>b</p>",
    "<p>a</p\n <p>b</p>",
    "<p>a</p><p>b</p>",
    "<p>a</p > <p>b</p>",
    "<p>a</p\t><p>b</p>",
    "<p>a</p\n><p>b</p>",
    "<p>a</p/<p>b</p>",
    "<p>a</p<<>p>b</p>",
    "<p>a<p>b</p>",
    "<p>a</p</p><p>b</p>",
    "<p>a</P><p>b</p>",
    "<p>a</p>",
    "<p>a</p >",
    # model escaped the closing bracket only
    '<p>a</p&gt;<p>b</p>',
    '<p>a&lt;/p&gt;<p>b</p>',
    '<p>a&lt;p&gt;</p>',
    # markdown-escaped
    '<p>a\\</p\\><p>b</p>',
    '<p>a\\</p><p>b</p>',
    # stray backslash-slash
    '<p>a<\\/p><p>b</p>',
    '<p>a</p\\\\<p>b</p>',
]

for s in candidates:
    out = str(BeautifulSoup(s, "html.parser"))
    if "p&gt;" in out.replace("p&gt;", "p&gt;", 1):
        # check for BARE p> (i.e. p&gt; that is not part of a real tag)
        import re
        bare = re.findall(r"(?<![/<])p&gt;", out)
        if bare:
            print("HIT ", repr(s), "->", repr(out))
            continue
    print("ok  ", repr(s), "->", repr(out))
