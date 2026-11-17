"""Classify every ``p&gt;``-looking hit in an EPUB: real corruption vs escaped tag."""

import re
import sys
import zipfile

# real corruption: literal text "p>" (serialized by bs4 as p&gt;)
BARE = re.compile(r"(?<![/<])p&gt;")
# legitimately escaped closing/opening paragraph tags
ESC_TAG = re.compile(r"&lt;/?p&gt;")
OPEN_P = re.compile(r"<p[\s>]")
CLOSE_P = re.compile(r"</p\s*>")


def classify(path: str) -> None:
    print(f"=== {path}")
    with zipfile.ZipFile(path) as z:
        for name in z.namelist():
            if not name.endswith((".xhtml", ".html", ".htm", ".xml", ".ncx", ".opf")):
                continue
            text = z.read(name).decode("utf-8", "replace")
            bare = [m for m in BARE.finditer(text) if not text[m.start():m.end()].startswith("&lt;")]
            # exclude matches that are the tail of "&lt;/p&gt;" / "&lt;p&gt;"
            real = [m for m in bare if text[max(0, m.start() - 4):m.start()] != "&lt;"]
            esc = len(ESC_TAG.findall(text))
            if not real and not esc:
                continue
            opens = len(OPEN_P.findall(text))
            closes = len(CLOSE_P.findall(text))
            print(
                f"{name}: bare_pgt={len(real)} escaped_p_tag={esc} "
                f"<p>={opens} </p>={closes} diff={opens - closes}"
            )
            for m in real[:3]:
                print("    ..." + text[max(0, m.start() - 60):m.end() + 30].replace("\n", " "))
            if esc and not real:
                m = ESC_TAG.search(text)
                print("    esc sample: ..." + text[max(0, m.start() - 60):m.end() + 30].replace("\n", " "))


if __name__ == "__main__":
    for arg in sys.argv[1:]:
        classify(arg)
