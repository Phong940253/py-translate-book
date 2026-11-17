# -*- coding: utf-8 -*-
"""Sanity-check the rebuilt EPUB: chapter count + nav entries."""
import io
import re
import sys
import zipfile

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

path = sys.argv[1] if len(sys.argv) > 1 else "重生高考前99天.epub"
z = zipfile.ZipFile(path)
nav = z.read("EPUB/nav.xhtml").decode("utf-8")
print("nav chapter links:", len(re.findall(r'href="chapter', nav)))
opf = [n for n in z.namelist() if n.endswith(".opf")][0]
manifest = z.read(opf).decode("utf-8")
print("chapter items:", len(re.findall(r'media-type="application/xhtml\+xml"', manifest)))
print("files in epub:", len(z.namelist()))
# spot-check a repaired chapter body is present
ch56 = z.read([n for n in z.namelist() if re.search(r"chapter-?0*56\.xhtml", n)][0]).decode("utf-8")
print("ch56 has mirror title line:", "我先喜欢你的" in ch56)
print("ch56 first para ok:", "2007年6月28日" in ch56)
