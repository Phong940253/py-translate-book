"""Remove names that do not belong to a book from its *.rules.json.

The chapter-analysis prompt used to show a real-looking example pair
(白清夏=Bạch Thanh Hạ, 陆远秋=Lục Viễn Thu). Models copy prompt examples, so
those two names were merged into the glossary of every book translated since,
and the glossary is fed back to the model as "established characters" — which
is why a reader of one book sees the cast of another in its rules.

The prompt, the merge path and the load path are fixed:
  * translator/engines/base.py shows a template pair, not a real one;
  * GlobalRulesManager.merge_from_analysis drops names the chapter text does
    not contain;
  * GlobalRulesManager.load() prunes the two legacy names automatically.
This script cleans any other stray name (and gives a dry run + backup for the
legacy ones when you want to see the diff).

    python tools/qa/strip_foreign_names.py --names 白清夏,陆远秋 --dry-run *.rules.json
    python tools/qa/strip_foreign_names.py --names 白清夏,陆远秋 *.rules.json

Each file is backed up to <file>.bak-names-<timestamp> before it is written.
Stop the job/reader that owns a file first: a running translator holds the
state in memory and rewrites the file on its next save.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import shutil
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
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


from pytb.global_rules import prune_names  # noqa: E402


def clean(data: dict, targets: set[str]) -> dict:
    """Strip *targets* from one loaded rules file; returns a report."""
    return prune_names(data, targets)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--names", required=True, help="comma-separated names to remove")
    parser.add_argument("--dry-run", action="store_true", help="report only, write nothing")
    parser.add_argument("--no-backup", action="store_true", help="do not keep a .bak-names-<ts> copy")
    parser.add_argument("files", nargs="*", help="rules JSON files (globs allowed)")
    args = parser.parse_args(argv)

    targets = {n.strip() for n in args.names.split(",") if n.strip()}
    if not targets:
        parser.error("--names is empty")

    paths: list[str] = []
    for pattern in args.files:
        paths.extend(glob.glob(pattern) or [pattern])
    if not paths:
        parser.error("no rules file given")

    stamp = time.strftime("%Y%m%d-%H%M%S")
    total = 0
    for path in paths:
        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError) as error:
            print(f"skip {path}: {error}")
            continue
        report = clean(data, targets)
        touched = sum(report.values())
        total += touched
        print(f"{path}: " + ", ".join(f"{k}={v}" for k, v in report.items() if v))
        if not touched or args.dry_run:
            continue
        if not args.no_backup:
            shutil.copy2(path, f"{path}.bak-names-{stamp}")
        tmp = f"{path}.tmp-{stamp}"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    print(f"{'would touch' if args.dry_run else 'touched'} {total} record(s) in {len(paths)} file(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
