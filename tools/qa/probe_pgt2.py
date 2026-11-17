"""Probe which raw model-output shapes become literal ``p&gt;`` after a bs4 round trip."""

import re

from bs4 import BeautifulSoup

CASES = [
    '<p>a</p><p>b</p>',
    '<p>a</p<p>b</p>',
    '<p>a</p <<>p>b</p>',
    '<p>a</ p><p>b</p>',
    '<p>a</p ><p>b</p>',
    '<p>a<p>b</p>',
    'a</p><p>b</p>',
    '<p>a</p',
    '<p>a</p ',
    '<p>a</',
    '<p>a</p>',
    '<p>a</p&lt;',
    '<p>a</p&gt;',
    '<p>a&lt;/p&gt;<p>b</p>',
    '<p>a\\</p><p>b</p>',
    '<p>a</p\\><p>b</p>',
    '<p>a</p-><p>b</p>',
    '<p>a</p--><p>b</p>',
    '<p>a</p > <p>b</p>',
    '<p>a</p\n><p>b</p>',
    '<p>a</p\t><p>b</p>',
    '<p>a</p< <p>b</p>',
    '<p>a</p<o><p>b</p>',
    '<p>a</P><p>b</p>',
    '<p>a</p ><p>b</p>',
    '<p>a</p  ><p>b</p>',
    '<p>a</p/></p><p>b</p>',
    '<p>a</ p >',
    '<p>a</P >',
    '<p>a</p >>',
    'text</p',
    'text</p>',
    '<p>a</p><p>b</p',
]

PATTERN = re.compile(r"(?<![/<])p>")


def roundtrip(raw: str) -> str:
    soup = BeautifulSoup(raw, "html.parser")
    return str(soup)


for raw in CASES:
    out = roundtrip(raw)
    hits = PATTERN.findall(out)
    esc = out.count("p&gt;")
    flag = "  <== p&gt;" if (hits or esc) else ""
    print(f"{raw!r:40} -> {out!r}{flag}")
