"""The frontend/backend URL contract.

``webui/links.py`` lists every path the React app calls. These tests keep the
two halves honest:

* every path the frontend builds matches a route the app actually serves, so a
  renamed route fails here instead of in the browser;
* every path in the table is served by ``create_app()``;
* the table does not drift from the frontend (no path called but unlisted).

Only string/template literals starting with ``/api/`` are read — the app builds
some URLs from constants, so the check is a floor, not a proof.
"""

from __future__ import annotations

import os
import re
import unittest

from tests.web_support import webui_app  # noqa: F401  (sets PYTB_JOB_DIR first)
from webui.links import API_PATHS, all_paths, resolve

FRONTEND_SRC = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend", "src"
)
_LITERAL = re.compile(r"[\"'`](/api/[^\"'`]*)[\"'`]")


def _frontend_paths() -> list[str]:
    found: set[str] = set()
    for root, _dirs, files in os.walk(FRONTEND_SRC):
        for name in files:
            if not name.endswith((".ts", ".tsx", ".mjs")):
                continue
            with open(os.path.join(root, name), encoding="utf-8") as handle:
                for path in _LITERAL.findall(handle.read()):
                    found.add(_canonical(path))
    return sorted(found)


#: Expressions whose value is a query string, not a path segment.
_QUERY_EXPR = ("query", "qs", "params", "toString", "search")


def _canonical(path: str) -> str:
    """Cut a URL down to its route shape.

    Query strings are dropped, ``${...}`` becomes ``<var>`` when it fills a
    path segment, and a trailing query expression (``${query}``) is dropped too.
    Nested template literals stop the regex early, so a stray ``${`` ends it.
    """
    def drop(match):
        expr = match.group(1)
        return "" if any(w in expr for w in _QUERY_EXPR) else "<var>"

    path = path.split("?", 1)[0]
    path = re.sub(r"\$\{([^{}]*)\}", drop, path)
    path = re.sub(r"\$\{.*$", "", path)
    return path


def _shape(route: str) -> str:
    return re.sub(r"<[^>]+>", "<var>", route)


class TestFrontendPathContract(unittest.TestCase):
    def test_every_api_path_the_app_calls_is_served(self):
        served = {_shape(rule.rule) for rule in self.app.url_map.iter_rules()}
        missing = sorted(p for p in _frontend_paths() if p not in served)
        self.assertEqual(missing, [], f"no route serves: {missing}")

    def test_every_api_path_the_app_calls_is_in_the_table(self):
        table = {_shape(p) for p in all_paths()}
        unlisted = sorted(p for p in _frontend_paths() if p not in table)
        self.assertEqual(unlisted, [], f"add to webui/links.py: {unlisted}")

    @property
    def app(self):
        from webui.app import create_app

        if not hasattr(self, "_app"):
            self._app = create_app()
        return self._app

    def test_every_table_entry_resolves(self):
        unresolved = [p for p in all_paths() if resolve(p, self.app.url_map) is None]
        self.assertEqual(unresolved, [], f"stale entries in webui/links.py: {unresolved}")

    def test_the_table_is_grouped_and_each_path_appears_once(self):
        self.assertGreaterEqual(len(API_PATHS), 5)
        paths = all_paths()
        self.assertEqual(len(paths), len(set(paths)), "duplicate path in the table")


if __name__ == "__main__":
    unittest.main()
