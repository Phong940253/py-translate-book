# -*- coding: utf-8 -*-
"""Apply an explicit name-migration map to an already-translated EPUB.

This is the "migrate" pass used when the translation model glued name
variants together (``Thẩm U Hữu Hữu``, ``Lạc Thanh Hàn Thanh Hàn``): the
EPUB text is rewritten in place, every other archive entry is copied
byte-for-byte (no ebooklib round-trip, so headings/nav stay untouched).

Surfaces are applied longest-first, exactly like
``pytb.epub_utils.normalize_names_in_html``; a dry run prints the
effective count of every surface before anything is written.

Usage
-----
    python tools/epub/migrate_names.py --epub PATH \
        --map-file tools/epub/name_maps/7425931583963548734.json

    python tools/epub/migrate_names.py --epub PATH \
        --map "Thẩm U Hữu Hữu=>Thẩm U" --map "Lạc Thanh Hàn Thanh Hàn=>Lạc Thanh Hàn"

    python tools/epub/migrate_names.py ... --apply     # backup + rewrite

Map-file JSON::

    {"book": "...", "replacements": [["old surface", "canonical"], ...]}
"""
import argparse
import json
import os
import re
import shutil
import sys
import time
import zipfile

sys.stdout.reconfigure(encoding="utf-8")

PROJECT_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)
# The domain package now lives in src/ — make it importable when this script is
# run directly (`python tools/qa/x.py`), matching docs/refactor-plan.md.
import os as _os
import sys as _sys

_root = _os.path.dirname(_os.path.abspath(__file__))
while not _os.path.isfile(_os.path.join(_root, "pyproject.toml")):
    _parent = _os.path.dirname(_root)
    if _parent == _root:
        break
    _root = _parent
for _path in (_root, _os.path.join(_root, "src")):
    if _path not in _sys.path:
        _sys.path.insert(0, _path)


from pytb.epub_utils import normalize_names_in_html  # noqa: E402

TEXT_SUFFIXES = (".xhtml", ".html", ".htm", ".ncx")
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_LATIN_RE = re.compile(r"[A-Za-zÀ-ỹ]")


def load_map_file(path: str) -> list:
    """Read ``{"replacements": [[old, new], ...]}`` from *path*."""
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    pairs = data.get("replacements") if isinstance(data, dict) else data
    if not isinstance(pairs, list) or not pairs:
        raise ValueError(f"{path}: no 'replacements' list")
    out = []
    for item in pairs:
        if not (isinstance(item, (list, tuple)) and len(item) == 2):
            raise ValueError(f"{path}: each replacement must be [old, new]")
        out.append((str(item[0]), str(item[1])))
    return out


def build_mapping(pairs) -> dict:
    """Validate ``[(old, new), ...]`` into a surface → canonical dict."""
    mapping: dict[str, str] = {}
    for old, new in pairs:
        old, new = (old or "").strip(), (new or "").strip()
        if not old or not new:
            raise ValueError("empty surface or canonical")
        if old == new:
            raise ValueError(f"surface equals canonical: {old!r}")
        if _CJK_RE.search(new):
            raise ValueError(f"canonical must be Vietnamese, not Chinese: {new!r}")
        if _CJK_RE.search(old) and not _LATIN_RE.search(old):
            raise ValueError(f"pure-Chinese surface is never rewritten: {old!r}")
        if old in mapping and mapping[old] != new:
            raise ValueError(f"conflicting targets for {old!r}")
        mapping[old] = new
    if not mapping:
        raise ValueError("empty migration map")
    return mapping


def plan_counts(epub_path: str, mapping: dict):
    """Return ``({surface: effective_count}, documents_touched)``.

    Each surface is counted through the same rewriter ``apply_to_zip``
    uses, after the longer ones have already been applied, so
    ``Thẩm U Hữu`` does not count the occurrences that ``Thẩm U Hữu Hữu``
    swallowed first and word-boundary skips are reflected too — the number
    equals what the rewrite will report.
    """
    order = sorted(mapping, key=len, reverse=True)
    counts = {surface: 0 for surface in order}
    documents = 0
    with zipfile.ZipFile(epub_path, "r") as zf:
        for info in zf.infolist():
            if not info.filename.lower().endswith(TEXT_SUFFIXES):
                continue
            try:
                text = zf.read(info.filename).decode("utf-8")
            except UnicodeDecodeError:
                continue
            touched = 0
            for surface in order:
                text, hits = normalize_names_in_html(
                    text, {surface: mapping[surface]}
                )
                if hits:
                    counts[surface] += hits
                    touched += hits
            if touched:
                documents += 1
    return counts, documents


def apply_to_zip(epub_path: str, mapping: dict, tag: str = "namefix"):
    """Rewrite *epub_path* atomically; return ``(replacements, backup)``."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = f"{epub_path}.bak-{tag}-{stamp}"
    shutil.copy2(epub_path, backup)

    part = epub_path + ".part"
    total = 0
    try:
        with zipfile.ZipFile(epub_path, "r") as src:
            with zipfile.ZipFile(part, "w") as dst:
                for info in src.infolist():
                    data = src.read(info.filename)
                    if info.filename.lower().endswith(TEXT_SUFFIXES):
                        try:
                            text = data.decode("utf-8")
                        except UnicodeDecodeError:
                            text = None
                        if text is not None:
                            new_text, hits = normalize_names_in_html(text, mapping)
                            if hits:
                                data = new_text.encode("utf-8")
                                total += hits
                    dst.writestr(info, data)
        os.replace(part, epub_path)
    finally:
        if os.path.exists(part):
            try:
                os.remove(part)
            except OSError:
                pass
    return total, backup


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Name migration for a translated EPUB")
    ap.add_argument("--epub", required=True, help="translated .epub to rewrite")
    ap.add_argument("--map-file", default="", help="JSON with a 'replacements' list")
    ap.add_argument("--map", dest="pairs", action="append", default=[],
                    metavar="OLD=>NEW", help="inline replacement (repeatable)")
    ap.add_argument("--apply", action="store_true", help="write (default: dry run)")
    ap.add_argument("--tag", default="namefix", help="backup tag (default: namefix)")
    args = ap.parse_args(argv)

    epub = os.path.abspath(args.epub)
    if not os.path.isfile(epub):
        print(f"no such EPUB: {epub}")
        return 1

    pairs = []
    if args.map_file:
        try:
            pairs.extend(load_map_file(args.map_file))
        except (OSError, ValueError) as exc:
            print(f"map file: {exc}")
            return 1
    for raw in args.pairs:
        if "=>" not in raw:
            print(f"--map needs OLD=>NEW, got {raw!r}")
            return 1
        old, new = raw.split("=>", 1)
        pairs.append((old, new))
    try:
        mapping = build_mapping(pairs)
    except ValueError as exc:
        print(f"invalid map: {exc}")
        return 1

    counts, documents = plan_counts(epub, mapping)
    total = sum(counts.values())
    print(f"EPUB   : {epub}")
    print(f"mapping: {len(mapping)} surfaces (longest first)")
    for surface in sorted(mapping, key=len, reverse=True):
        print(f"  {counts[surface]:>7}  {surface}  ->  {mapping[surface]}")
    print(f"total  : {total} replacements in {documents} documents")
    if not total:
        print("nothing to do")
        return 0
    if not args.apply:
        print("dry run — pass --apply to rewrite (a .bak-namefix backup is made)")
        return 0

    written, backup = apply_to_zip(epub, mapping, tag=args.tag)
    print(f"backup : {backup}")
    print(f"written: {written} replacements")
    left, _ = plan_counts(epub, mapping)
    print(f"verify : {sum(left.values())} occurrences left")
    with zipfile.ZipFile(epub) as zf:
        if zf.testzip() is not None:
            print("warning: zip integrity check failed")
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
