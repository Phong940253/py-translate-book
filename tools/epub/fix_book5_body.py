# -*- coding: utf-8 -*-
"""One-off: rewrite pure-Chinese name leftovers inside <body> of the
translated EPUB (book 5).

Kept source titles stay untouched: <head>/<title> is never touched, and any
heading element (h1-h6) whose text carries CJK is a kept source title too
(some chapters carry the Chinese 第N章 heading inside the body).

Dry run by default; --apply rewrites the zip (a .bak-bodyfix-* is written).
"""
import io
import os
import re
import shutil
import sys
import time
import zipfile

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

EPUB = r"F:\learning\py-translate-book\娇娇青梅一红眼，野戾太子爷轻哄.epub.translated.epub"
APPLY = "--apply" in sys.argv

# ordered pairs: the annotation goes first so "梨梨 (Lê Lê)" collapses to
# "Lê Lê" instead of "Lê Lê (Lê Lê)"
FIX = [
    ("梨梨 (Lê Lê)", "Lê Lê"),
    ("梨梨", "Lê Lê"),
    ("沈梨初", "Thẩm Lê Sơ"),
]
SUFFIXES = (".xhtml", ".html", ".htm")
CJK_RE = re.compile(r"[㐀-䶿一-鿿豈-﫿]")
HEADING_RE = re.compile(r"<h[1-6][^>]*>[\s\S]*?</h[1-6]>")

total = {src: 0 for src, _ in FIX}
skipped_titles = []
samples = []


def fix_text(text: str) -> str:
    for src, dst in FIX:
        n = text.count(src)
        if n:
            total[src] += n
            text = text.replace(src, dst)
    return text


patched = {}
with zipfile.ZipFile(EPUB, "r") as zin:
    for name in zin.namelist():
        if not name.lower().endswith(SUFFIXES):
            continue
        data = zin.read(name)
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        b = text.find("<body")
        if b < 0:
            continue
        head, body = text[:b], text[b:]

        parts = []
        last = 0
        for m in HEADING_RE.finditer(body):
            parts.append(("text", body[last:m.start()]))
            seg = m.group(0)
            plain = re.sub(r"<[^>]+>", "", seg)
            parts.append(("heading-cjk" if CJK_RE.search(plain) else "heading", seg))
            last = m.end()
        parts.append(("text", body[last:]))

        new_body = ""
        for kind, seg in parts:
            if kind == "heading-cjk":
                if any(src in seg for src, _ in FIX):
                    skipped_titles.append((name, re.sub(r"<[^>]+>", "", seg)[:40]))
                new_body += seg
                continue
            fixed = fix_text(seg)
            if fixed != seg:
                for src, _ in FIX:
                    i = seg.find(src)
                    if i >= 0 and len(samples) < 8:
                        samples.append((name, seg[max(0, i - 40): i + len(src) + 40].replace("\n", " ")))
            new_body += fixed

        if new_body != body:
            patched[name] = (head + new_body).encode("utf-8")

for src, dst in FIX:
    print(f"{src} -> {dst}: {total[src]}")
print("files touched:", len(patched))
print("kept (CJK headings skipped):", len(skipped_titles))
for name, t in skipped_titles:
    print(f"   [{name}] {t}")
print("samples:")
for name, s in samples:
    print(f"   [{name}] ...{s}...")

if not APPLY:
    print("(dry run - pass --apply to write)")
    sys.exit(0)

bak = EPUB + ".bak-bodyfix-" + time.strftime("%Y%m%d-%H%M%S")
shutil.copy2(EPUB, bak)
print("backup ->", os.path.basename(bak))
part = EPUB + ".part"
with zipfile.ZipFile(EPUB, "r") as zin, zipfile.ZipFile(part, "w") as zout:
    for info in zin.infolist():
        data = patched.get(info.filename)
        if data is None:
            data = zin.read(info.filename)
        zout.writestr(info, data)
os.replace(part, EPUB)
print("written:", EPUB)
