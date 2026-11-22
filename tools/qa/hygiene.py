"""Hygiene ratchet: measure the code quality numbers that may only go down.

There is no linter in this environment (no ruff, no mypy), and adding one is a
policy decision, so this script measures the handful of things that actually go
wrong in this codebase and compares them with ``docs/hygiene-baseline.json``:

* ``broad_except``    ``except Exception:`` / bare ``except:``
* ``silent_except``   an ``except`` whose body is only ``pass``
* ``print_calls``     ``print(...)`` outside ``tools/`` and ``tests/``
* ``undocumented``    modules and classes without a docstring
* ``long_functions``  functions over 80 lines
* ``large_modules``   modules over 1 200 lines
* ``frontend_big_modules``  ``frontend/src`` TS/TSX files over 600 lines
* ``frontend_god_files``    ... over 1 200 lines
* ``todo_comments``   ``TODO``/``FIXME``/``XXX`` markers

Usage::

    python tools/qa/hygiene.py            # report, exit 1 if a metric grew
    python tools/qa/hygiene.py --write    # record today's numbers as the floor

The ratchet only compares against the baseline: a metric may fall below it at
any time, and ``--write`` should be re-run when it does, so the next change
cannot spend the win.
"""

from __future__ import annotations

import argparse
import ast
import io
import json
import os
import sys
import tokenize

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BASELINE = os.path.join(ROOT, "docs", "hygiene-baseline.json")
SCAN_DIRS = ("src/pytb", "webui", "apps")
SKIP_DIRS = {"__pycache__", "static", "templates", "node_modules"}
FUNCTION_LIMIT = 80
MODULE_LIMIT = 1200
# The React app has no linter either, and ``tsc`` does not care how long a file
# is: ReaderPage.tsx reached 2 179 lines without a single failing check. Same
# ratchet, two more counters, measured on ``frontend/src``.
FRONTEND_DIR = "frontend/src"
FRONTEND_FILE_LIMIT = 600
FRONTEND_GOD_LIMIT = 1200
MARKERS = ("TODO", "FIXME", "XXX")


def _modules() -> list[str]:
    found: list[str] = []
    for folder in SCAN_DIRS:
        for root, dirs, files in os.walk(os.path.join(ROOT, folder)):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for name in files:
                if name.endswith(".py"):
                    found.append(os.path.join(root, name))
    return sorted(found)


def _is_pass_only(body: list[ast.stmt]) -> bool:
    return len(body) == 1 and isinstance(body[0], ast.Pass)


def _comments(source: str) -> list[str]:
    out: list[str] = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(source).readline):
            if tok.type == tokenize.COMMENT:
                out.append(tok.string)
    except (tokenize.TokenError, IndentationError):
        pass
    return out


def _frontend_modules() -> list[str]:
    found: list[str] = []
    for root, dirs, files in os.walk(os.path.join(ROOT, FRONTEND_DIR)):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            if name.endswith((".ts", ".tsx", ".mjs")):
                found.append(os.path.join(root, name))
    return sorted(found)


def measure() -> dict[str, int]:
    counts = {key: 0 for key in (
        "broad_except", "silent_except", "print_calls", "undocumented",
        "long_functions", "large_modules", "todo_comments",
        "frontend_big_modules", "frontend_god_files",
    )}
    for path in _frontend_modules():
        with open(path, encoding="utf-8") as handle:
            lines = len(handle.read().splitlines())
        if lines > FRONTEND_FILE_LIMIT:
            counts["frontend_big_modules"] += 1
        if lines > FRONTEND_GOD_LIMIT:
            counts["frontend_god_files"] += 1
    for path in _modules():
        with open(path, encoding="utf-8") as handle:
            source = handle.read()
        rel = os.path.relpath(path, ROOT).replace("\\", "/")
        if len(source.splitlines()) > MODULE_LIMIT:
            counts["large_modules"] += 1
        counts["todo_comments"] += sum(
            1 for comment in _comments(source) if any(m in comment for m in MARKERS)
        )
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue
        if ast.get_docstring(tree) is None:
            counts["undocumented"] += 1
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and ast.get_docstring(node) is None:
                counts["undocumented"] += 1
            elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                if node.end_lineno and node.lineno and node.end_lineno - node.lineno > FUNCTION_LIMIT:
                    counts["long_functions"] += 1
            elif isinstance(node, ast.ExceptHandler):
                broad = node.type is None or (
                    isinstance(node.type, ast.Name) and node.type.id in ("Exception", "BaseException")
                )
                if broad:
                    counts["broad_except"] += 1
                    if _is_pass_only(node.body):
                        counts["silent_except"] += 1
            elif isinstance(node, ast.Call):
                func = node.func
                if isinstance(func, ast.Name) and func.id == "print" and not rel.startswith("tools/"):
                    counts["print_calls"] += 1
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="record today's numbers")
    args = parser.parse_args(argv)

    today = measure()
    if args.write:
        with open(BASELINE, "w", encoding="utf-8") as handle:
            json.dump(today, handle, indent=2, sort_keys=True)
            handle.write("\n")
        print("baseline written:", BASELINE)
        return 0

    if not os.path.exists(BASELINE):
        print("no baseline; run with --write first")
        return 1

    with open(BASELINE, encoding="utf-8") as handle:
        baseline = json.load(handle)

    failed = False
    for key in sorted(today):
        before = int(baseline.get(key, 0))
        now = today[key]
        flag = ""
        if now > before:
            flag = "  <-- grew"
            failed = True
        elif now < before:
            flag = "  (better, re-run --write)"
        print(f"{key:16} {now:5}  baseline {before:5}{flag}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
