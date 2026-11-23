"""Realign a translated EPUB after chapters were inserted into its source.

When ``crawler`` gains chapters mid-book (a mirror silently dropped a block of
them and they are filled from another source), every chapter after the
insertion point moves by a fixed offset. The translated EPUB still holds the
old numbering, so the reader would show chapter 356's translation under
chapter 344's title — silently wrong text, which is worse than untranslated
text.

This tool rebuilds the translated EPUB on top of the **new** source EPUB, so
the container (nav, OPF, spine order) belongs to the new book, and picks each
chapter's body from the old translated EPUB at its old position:

    n <  insert_at            -> old[n]
    insert_at <= n < ins+count -> source[n]      (no translation exists yet)
    n >= insert_at + count     -> old[n - count]

Chapters with no counterpart keep the source text, so a realigned book is
never worse than the untranslated one.

    python tools/epub/realign_translated.py --source data/<bid>/<book>.epub \
        --translated <book>.epub.translated.epub --insert-at 344 --count 12
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))

from pytb.epub_utils import replace_with_retry  # noqa: E402

CHAP_RX = re.compile(r"^EPUB/chap_(\d+)\.xhtml$")


def chap_name(n: int) -> str:
    return f"EPUB/chap_{n:04d}.xhtml"


def plan_entries(
    source_names: list[str], old_names: set[str], insert_at: int, count: int
) -> tuple[list[tuple[str, str]], int, int, int]:
    """Map every source entry to where its body comes from.

    ``where`` is either the literal ``"source"`` (use the new source text) or
    the *old* entry name to copy the translated body from. Returns
    ``(plan, reused, inserted, orphaned)``.
    """
    plan: list[tuple[str, str]] = []
    reused = inserted = orphaned = 0
    for name in source_names:
        m = CHAP_RX.match(name)
        if not m:
            plan.append((name, "source"))
            continue
        n = int(m.group(1))
        if n < insert_at:
            want = name
        elif n < insert_at + count:
            want = None
        else:
            want = chap_name(n - count)
        if want and want in old_names:
            plan.append((name, want))
            reused += 1
        else:
            plan.append((name, "source"))
            if want is None:
                inserted += 1
            elif want is not None:
                orphaned += 1
    return plan, reused, inserted, orphaned


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True, help="rebuilt source EPUB (new numbering)")
    ap.add_argument("--translated", required=True, help="translated EPUB (old numbering)")
    ap.add_argument("--insert-at", type=int, required=True, dest="insert_at")
    ap.add_argument("--count", type=int, required=True, help="chapters inserted")
    ap.add_argument("--output", default=None, help="default: overwrite --translated")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    out_path = args.output or args.translated
    src = zipfile.ZipFile(args.source)
    old = zipfile.ZipFile(args.translated)

    plan, reused, inserted, orphaned = plan_entries(
        src.namelist(), set(old.namelist()), args.insert_at, args.count
    )
    print(f"reuse {reused} translated chapters, {inserted} new chapters keep source text, "
          f"{orphaned} without a counterpart")
    if args.dry_run:
        return 0

    part = out_path + ".part"
    with zipfile.ZipFile(part, "w") as dst:
        for name, where in plan:
            if where == "source":
                data = src.read(name)
            else:
                data = old.read(where)
            info = zipfile.ZipInfo(name, date_time=src.getinfo(name).date_time)
            info.compress_type = zipfile.ZIP_STORED if name == "mimetype" else zipfile.ZIP_DEFLATED
            dst.writestr(info, data)

    replace_with_retry(part, out_path)
    print(f"wrote {out_path} ({len(plan)} entries)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
