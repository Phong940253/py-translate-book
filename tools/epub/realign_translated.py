"""Realign a translated EPUB after chapters were inserted into its source.

When ``crawler`` gains chapters mid-book (a mirror silently dropped a block of
them and they are filled from another source), every chapter after the
insertion point moves by a fixed offset. The translated EPUB still holds the
old numbering, so the reader would show chapter 356's translation under
chapter 344's title — silently wrong text, which is worse than untranslated
text.

This tool rebuilds the translated EPUB on top of the **new** source EPUB, so
the container (nav, OPF, spine order) belongs to the new book, and picks each
chapter's body from the old translated EPUB at its old position. Insertions are
listed as positions in the *new* numbering (``--insert`` repeatable), because a
hole can be filled anywhere in the book — eight chapters scattered over 900 is
as ordinary as one block of twelve:

    n in inserts            -> source[n]      (no translation exists yet)
    n not in inserts        -> old[n - (#inserts before n)]

Chapters with no counterpart keep the source text, so a realigned book is
never worse than the untranslated one.

    python tools/epub/realign_translated.py --source data/<bid>/<book>.epub \
        --translated <book>.epub.translated.epub --insert 167 --insert 260

The older ``--insert-at N --count K`` form still works and means the same as
``--insert N --insert N+1 … --insert N+K-1``.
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
    source_names: list[str],
    old_names: set[str],
    inserts: list[int] | None = None,
    insert_at: int | None = None,
    count: int | None = None,
) -> tuple[list[tuple[str, str]], int, int, int]:
    """Map every source entry to where its body comes from.

    ``where`` is either the literal ``"source"`` (use the new source text) or
    the *old* entry name to copy the translated body from. ``inserts`` are
    positions in the new numbering. Returns
    ``(plan, reused, inserted, orphaned)``.
    """
    if isinstance(inserts, int):         # legacy call: (names, old, insert_at, count)
        inserts, insert_at, count = [], inserts, insert_at
    inserts = list(inserts or [])
    if insert_at is not None:            # legacy single block: --insert-at/--count
        if count is None:
            raise ValueError("insert_at needs count")
        inserts += list(range(insert_at, insert_at + count))
    inserts = sorted(set(inserts))
    plan: list[tuple[str, str]] = []
    reused = inserted = orphaned = 0
    for name in source_names:
        m = CHAP_RX.match(name)
        if not m:
            plan.append((name, "source"))
            continue
        n = int(m.group(1))
        before = sum(1 for pos in inserts if pos < n)
        if n in inserts:
            want = None
        else:
            want = chap_name(n - before)
        if want and want in old_names:
            plan.append((name, want))
            reused += 1
        else:
            plan.append((name, "source"))
            if want is None:
                inserted += 1
            else:
                orphaned += 1
    return plan, reused, inserted, orphaned


NAV_RX = re.compile(r'<a href="(chap_\d+\.xhtml)">(.*?)</a>', re.S)


def merge_nav(nav_text: str, old_nav: str, inserts: list[int]) -> str:
    """Keep the translated table of contents on top of the new container.

    The container comes from the new source EPUB, whose nav carries the raw
    Chinese titles. A translated book should list the same titles its chapters
    show, so each entry takes the old nav's text at its old position and only
    the inserted chapters keep the source title. Inner text is copied verbatim:
    it is already escaped in the old nav, so no re-escaping is involved.
    """
    old_titles = {m.group(1): m.group(2) for m in NAV_RX.finditer(old_nav or "")}
    if not old_titles:
        return nav_text
    inserted = set(inserts)

    def repl(m: re.Match) -> str:
        href = m.group(1)
        index = int(CHAP_RX.match("EPUB/" + href).group(1))
        if index in inserted:
            return m.group(0)          # no translation exists: source title
        before = sum(1 for pos in inserts if pos < index)
        title = old_titles.get(f"chap_{index - before:04d}.xhtml")
        return m.group(0) if title is None else f'<a href="{href}">{title}</a>'

    return NAV_RX.sub(repl, nav_text)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True, help="rebuilt source EPUB (new numbering)")
    ap.add_argument("--translated", required=True, help="translated EPUB (old numbering)")
    ap.add_argument("--insert", type=int, action="append", default=[],
                    dest="inserts", help="new-numbering positions, repeatable")
    ap.add_argument("--insert-at", type=int, default=None, dest="insert_at",
                    help="legacy: first inserted position; needs --count")
    ap.add_argument("--count", type=int, default=None,
                    help="legacy: how many chapters were inserted at --insert-at")
    ap.add_argument("--output", default=None, help="default: overwrite --translated")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    inserts = list(args.inserts)
    if args.insert_at is not None:
        if args.count is None:
            ap.error("--insert-at needs --count")
        inserts += list(range(args.insert_at, args.insert_at + args.count))
    if not inserts:
        ap.error("give at least one --insert (or --insert-at/--count)")

    out_path = args.output or args.translated
    part = out_path + ".part"
    # Both archives are closed before the swap: Windows refuses to replace a
    # file that is open, and the default output *is* the translated EPUB.
    with zipfile.ZipFile(args.source) as src, zipfile.ZipFile(args.translated) as old:
        entries = realign(src, old, inserts, None if args.dry_run else part)
    if args.dry_run:
        return 0
    replace_with_retry(part, out_path)
    print(f"wrote {out_path} ({entries} entries)")
    return 0


def realign(src: zipfile.ZipFile, old: zipfile.ZipFile, inserts: list[int],
            part: str | None) -> int:
    """Write the realigned EPUB to ``part`` (``None``: only print the plan)."""
    plan, reused, inserted, orphaned = plan_entries(
        src.namelist(), set(old.namelist()), inserts
    )
    old_chapters = sum(1 for n in old.namelist() if CHAP_RX.match(n))
    in_chapters = len(inserts) + old_chapters
    print(f"source chapters: {sum(1 for n in src.namelist() if CHAP_RX.match(n))} "
          f"(old {old_chapters} + {len(inserts)} inserted = {in_chapters})")
    print(f"reuse {reused} translated chapters, {inserted} new chapters keep source text, "
          f"{orphaned} without a counterpart")
    if orphaned:
        print("WARNING: the old EPUB is missing chapters the new numbering expects")
    if part is None:
        for name, where in plan:
            if CHAP_RX.match(name):
                title = re.search(r"<h2>(.*?)</h2>", src.read(name).decode("utf-8"))
                print(f"  {name} <- {where}  {title.group(1)[:30] if title else ''}")
        return len(plan)

    old_nav = ""
    if "EPUB/nav.xhtml" in old.namelist():
        old_nav = old.read("EPUB/nav.xhtml").decode("utf-8")

    with zipfile.ZipFile(part, "w") as dst:
        for name, where in plan:
            if where == "source":
                data = src.read(name)
            else:
                data = old.read(where)
            if name == "EPUB/nav.xhtml":
                merged = merge_nav(data.decode("utf-8"), old_nav, inserts)
                if merged != data.decode("utf-8"):
                    data = merged.encode("utf-8")
                    print(f"kept the translated titles in {name}")
            info = zipfile.ZipInfo(name, date_time=src.getinfo(name).date_time)
            info.compress_type = zipfile.ZIP_STORED if name == "mimetype" else zipfile.ZIP_DEFLATED
            dst.writestr(info, data)
    return len(plan)


if __name__ == "__main__":
    raise SystemExit(main())
