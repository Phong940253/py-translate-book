"""Download the reading faces and regenerate the two stylesheets that use them.

The reader offers a lot of typefaces, and every one of them has to be declared in
*two* places: the app shell (``frontend/src/fonts.css``, which also renders the
picker's preview tiles) and the chapter iframe (``webui/reader_fonts.py``,
because ``@font-face`` does not cross a document boundary). Writing both by hand
is how a family ends up in the picker but not in the chapter — the browser then
falls back silently and nobody notices until a reader complains.

So this script is the manifest: it fetches the Google Fonts CSS, keeps only the
``latin`` + ``vietnamese`` subsets (a face without Vietnamese glyphs splits words
like "đến" into two fonts mid-word), downloads the files, and rewrites both
stylesheets plus the licence notice.

Usage::

    python tools/fonts/build_fonts.py --dry-run   # report only
    python tools/fonts/build_fonts.py             # download + regenerate

Subsets and files are content-stable, so re-running with no changes only
rewrites identical bytes.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import re
import sys
import urllib.parse
import urllib.request
import os

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36"
)
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FONT_DIR = os.path.join(ROOT, "frontend", "public", "fonts")
CSS_OUT = os.path.join(ROOT, "frontend", "src", "fonts.css")
# The chapter iframe links its own copy: one cached file instead of ~12 kB of
# @font-face rules repeated inside every chapter document.
READER_CSS_OUT = os.path.join(FONT_DIR, "reader.css")
NOTICE_OUT = os.path.join(FONT_DIR, "LICENSES.md")

# Weights/styles per family. The two defaults keep their bold (headings and
# <strong>) and Literata keeps its italic; the rest ship a single regular face so
# the download stays small — the browser synthesises the rest.
DEFAULT_WEIGHTS = [(400, "normal"), (400, "italic"), (700, "normal")]
SANS_DEFAULT_WEIGHTS = [(400, "normal"), (600, "normal")]
SINGLE_WEIGHT = [(400, "normal")]

# (google family name, category, weights/styles)
FAMILIES = [
    ("Literata", "serif", DEFAULT_WEIGHTS),
    ("EB Garamond", "serif", SINGLE_WEIGHT),
    ("Lora", "serif", SINGLE_WEIGHT),
    ("Merriweather", "serif", SINGLE_WEIGHT),
    ("Source Serif 4", "serif", SINGLE_WEIGHT),
    ("Noto Serif", "serif", SINGLE_WEIGHT),
    ("IBM Plex Serif", "serif", SINGLE_WEIGHT),
    ("Crimson Pro", "serif", SINGLE_WEIGHT),
    ("Alegreya", "serif", SINGLE_WEIGHT),
    ("Bitter", "serif", SINGLE_WEIGHT),
    ("Newsreader", "serif", SINGLE_WEIGHT),
    ("Playfair Display", "serif", SINGLE_WEIGHT),
    ("Cormorant Garamond", "serif", SINGLE_WEIGHT),
    ("Vollkorn", "serif", SINGLE_WEIGHT),
    ("Be Vietnam Pro", "sans", SANS_DEFAULT_WEIGHTS),
    ("Noto Sans", "sans", SINGLE_WEIGHT),
    ("Source Sans 3", "sans", SINGLE_WEIGHT),
    ("Inter", "sans", SINGLE_WEIGHT),
    ("Roboto", "sans", SINGLE_WEIGHT),
    ("Open Sans", "sans", SINGLE_WEIGHT),
    ("Montserrat", "sans", SINGLE_WEIGHT),
    ("Nunito Sans", "sans", SINGLE_WEIGHT),
    ("Raleway", "sans", SINGLE_WEIGHT),
    ("IBM Plex Sans", "sans", SINGLE_WEIGHT),
    ("Work Sans", "sans", SINGLE_WEIGHT),
    ("Mulish", "sans", SINGLE_WEIGHT),
    ("Plus Jakarta Sans", "sans", SINGLE_WEIGHT),
    ("JetBrains Mono", "mono", SINGLE_WEIGHT),
    ("IBM Plex Mono", "mono", SINGLE_WEIGHT),
]

SUBSETS = ("latin", "vietnamese")


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": UA})
    return urllib.request.urlopen(request, timeout=30).read()


def css_url(family: str, faces: list[tuple[int, str]]) -> str:
    parts = []
    for weight, style in faces:
        parts.append(f"{1 if style == 'italic' else 0},{weight}")
    spec = ";".join(parts)
    return (
        "https://fonts.googleapis.com/css2"
        f"?family={urllib.parse.quote(family)}:ital,wght@{spec}&display=swap"
    )


def parse_faces(css: str) -> list[dict[str, object]]:
    """Return the latin + vietnamese faces in a Google Fonts stylesheet."""
    faces = []
    for subset, body in re.findall(r"/\* ([\w-]+) \*/\s*@font-face \{(.*?)\}", css, re.S):
        if subset not in SUBSETS:
            continue
        faces.append(
            {
                "subset": subset,
                "family": re.search(r"font-family: '([^']+)'", body).group(1),
                "style": re.search(r"font-style: (\w+)", body).group(1),
                "weight": re.search(r"font-weight: (\d+)", body).group(1),
                "url": re.search(r"url\((https://[^)]+)\)", body).group(1),
                "range": re.search(r"unicode-range: ([^;]+);", body).group(1).strip(),
            }
        )
    return faces


def collect(family: str, faces: list[tuple[int, str]]) -> tuple[str, list[dict], str]:
    """Fetch one family. Returns (status, faces, message)."""
    try:
        css = fetch(css_url(family, faces)).decode("utf-8")
    except Exception as error:  # noqa: BLE001 - a missing family is data, not a crash
        return "error", [], str(error)
    parsed = parse_faces(css)
    if not any(face["subset"] == "vietnamese" for face in parsed):
        return "no-vietnamese", [], "no vietnamese subset served"
    return "ok", parsed, ""


def face_css(face: dict, path: str) -> str:
    return (
        f"@font-face{{font-family:\"{face['family']}\";font-style:{face['style']};"
        f"font-weight:{face['weight']};font-display:{face['display']};"
        f"src:url({path}) format(\"woff2\");unicode-range:{face['range']}}}"
    )


def pretty(face: dict) -> str:
    return (
        "@font-face {\n"
        f'  font-family: "{face["family"]}";\n'
        f"  font-style: {face['style']};\n"
        f"  font-weight: {face['weight']};\n"
        f"  font-display: {face['display']};\n"
        f'  src: url("/fonts/{face["file"]}") format("woff2");\n'
        f"  unicode-range: {face['range']};\n"
        "}"
    )


READER_HEADER = """/* Font faces for the chapter document — generated, do not edit by hand.
   @font-face does not cross a document boundary, so the reader iframe needs its
   own copy of the rules in frontend/src/fonts.css (same URLs, so the browser
   still downloads each file once). font-display is swap here rather than
   optional: inside a chapter the chosen typeface is the content. */

"""

HEADER = """/* Reading faces, self-hosted. Subset into latin + vietnamese so the reader can
   pick them by name on every device (Android has no Cambria) and the service
   worker can cache them for offline reading. Source: Google Fonts, OFL/UFL —
   see public/fonts/LICENSES.md.

   `font-display: optional` here, not `swap`: in the app shell the faces are
   decoration, and swapping them in after first paint reflows every card whose
   text changes width (measured: the statistics route jumped 0.067 CLS on a
   phone — the limit is 0.02). Optional means "use it if it is already there",
   so the precaching service worker gets it on the next visit and nothing moves.
   The chapter document keeps `swap`: there the chosen face *is* the content.

   Generated by tools/fonts/build_fonts.py — edit the manifest there, not here.
   The chapter iframe needs its own copy of these rules
   (public/fonts/reader.css), which the same script writes. */

"""

def write_if_changed(path: str, text: str) -> bool:
    try:
        with open(path, encoding="utf-8") as handle:
            if handle.read() == text:
                return False
    except FileNotFoundError:
        pass
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    return True


def _read_bytes(path: str) -> bytes:
    with open(path, "rb") as handle:
        return handle.read()


def licence_note(family: str) -> str:
    """Best-effort copyright line: Google keeps fonts under ofl/, apache/ or ufl/.

    The repository spells a family as one word (`sourceserif4`, `ebgaramond`),
    not with the dashes this script uses for file names.
    """
    compact = re.sub(r"[^a-z0-9]", "", family.lower())
    for folder in ("ofl", "apache", "ufl"):
        for name in (compact, slug(family)):
            note = _try_licence(folder, name, family)
            if note:
                return note
    return f"- **{family}** — see https://fonts.google.com/specimen/{urllib.parse.quote(family)}"


def _try_licence(folder: str, name: str, family: str) -> str:
    for filename in ("OFL.txt", "LICENSE.txt"):
        url = f"https://raw.githubusercontent.com/google/fonts/main/{folder}/{name}/{filename}"
        try:
            text = fetch(url).decode("utf-8")
        except Exception:  # noqa: BLE001 - licence text is optional detail
            continue
        first = next((line for line in text.splitlines() if line.strip()), "")
        licence = "OFL 1.1" if "SIL Open Font License" in text else folder.upper()
        return f"- **{family}** — {first.strip()} ({licence})"
    return ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="report, write nothing")
    args = parser.parse_args(argv)

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda row: (row,) + collect(row[0], row[2]), FAMILIES))

    faces: list[dict] = []
    skipped = []
    for (family, category, _weights), status, parsed, message in results:
        if status != "ok":
            skipped.append((family, status, message))
            continue
        for face in parsed:
            face = dict(face)
            face["category"] = category
            face["file"] = (
                f"{slug(str(face['family']))}-{face['subset']}-{face['weight']}"
                f"{'i' if face['style'] == 'italic' else ''}.woff2"
            )
            face["display"] = "optional"
            faces.append(face)

    if not args.dry_run:
        os.makedirs(FONT_DIR, exist_ok=True)
        downloads = [(face["file"], str(face["url"])) for face in faces]
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            blobs = list(pool.map(lambda job: fetch(job[1]), downloads))
        for (name, _url), data, face in zip(downloads, blobs, faces):
            face["bytes"] = len(data)
            path = os.path.join(FONT_DIR, name)
            if not os.path.exists(path) or _read_bytes(path) != data:
                with open(path, "wb") as handle:
                    handle.write(data)

    total = sum(int(face.get("bytes", 0)) for face in faces)
    by_category: dict[str, list[str]] = {}
    for face in faces:
        by_category.setdefault(str(face["category"]), [])
        name = str(face["family"])
        if name not in by_category[str(face["category"])]:
            by_category[str(face["category"])].append(name)

    print(f"families: {len({face['family'] for face in faces})}  files: {len(faces)}")
    for category, names in by_category.items():
        print(f"  {category:5s} ({len(names)}): {', '.join(names)}")
    if not args.dry_run:
        print(f"  downloaded: {total / 1024:.0f} kB")
    for family, status, message in skipped:
        print(f"  SKIP {family}: {status} {message}")

    if args.dry_run:
        return 0
    if skipped:
        # The stylesheets are written whole: without this a network hiccup drops
        # a family from the app while its files are still there.
        print("  not writing the stylesheets: some families failed, run it again")
        return 1

    swap = [dict(face, display="swap") for face in faces]
    css = HEADER + "\n\n".join(pretty(face) for face in faces) + "\n"
    reader = READER_HEADER + "\n".join(
        face_css(face, f"/fonts/{face['file']}") for face in swap
    ) + "\n"
    written = []
    if write_if_changed(CSS_OUT, css):
        written.append("frontend/src/fonts.css")
    if write_if_changed(READER_CSS_OUT, reader):
        written.append("frontend/public/fonts/reader.css")

    notice = ["# Font licences", "",
              "Every face here comes from Google Fonts and ships under the licence below.",
              "Only the `latin` and `vietnamese` subsets are bundled. Files are named",
              "`<family>-<subset>-<weight>[i].woff2`.", ""]
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        notes = list(pool.map(lambda pair: licence_note(pair[0]), FAMILIES))
    notice.extend(notes)
    notice.append("")
    if write_if_changed(NOTICE_OUT, "\n".join(notice)):
        written.append("frontend/public/fonts/LICENSES.md")

    print("  wrote: " + (", ".join(written) if written else "nothing (unchanged)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
