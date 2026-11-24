"""One module answers "where does this live?" — and it must stay that way."""

from __future__ import annotations

import ast
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pytb import paths

TRACKED_ROOTS = ("src/pytb", "webui", "apps")


def _python_files(root: str):
    for base, _dirs, files in os.walk(root):
        if "__pycache__" in base:
            continue
        for name in files:
            if name.endswith(".py"):
                yield os.path.join(base, name)


class PathsAreCentral(unittest.TestCase):
    def test_the_domain_package_never_imports_the_web_layer_at_module_level(self):
        """``import pytb`` must not pull Flask in.

        Function-level imports are allowed (``pytb.runner`` reads the EPUB with
        ``webui.reader.load_book`` until that module moves), but nothing may be
        imported at module level, otherwise importing the domain loads the web
        app and its config, and Flask ends up in every worker.
        """
        forbidden = []
        for path in _python_files(os.path.join(paths.PROJECT_ROOT, "src", "pytb")):
            with open(path, encoding="utf-8") as fh:
                tree = ast.parse(fh.read(), filename=path)
            for node in tree.body:  # module level only
                names = []
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names = [node.module]
                for name in names:
                    if name.split(".")[0] in ("flask", "webui"):
                        forbidden.append((os.path.relpath(path, paths.PROJECT_ROOT), name))
        self.assertEqual(forbidden, [])

    def test_importing_the_domain_does_not_load_flask(self):
        import subprocess

        code = (
            "import sys; sys.path.insert(0, 'src'); import pytb; "
            "print('flask' in sys.modules)"
        )
        out = subprocess.run([sys.executable, "-c", code], cwd=paths.PROJECT_ROOT,
                             capture_output=True, text=True, timeout=120)
        self.assertEqual(out.stdout.strip(), "False", out.stderr[-400:])

    def test_no_module_recomputes_the_project_root(self):
        """A second definition is how the path fixes drifted apart before."""
        offenders = []
        for root in TRACKED_ROOTS:
            for path in _python_files(os.path.join(paths.PROJECT_ROOT, root)):
                if os.path.basename(path) == "paths.py":
                    continue
                with open(path, encoding="utf-8") as fh:
                    tree = ast.parse(fh.read(), filename=path)
                for node in ast.walk(tree):
                    if not isinstance(node, ast.Assign):
                        continue
                    targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
                    if "PROJECT_ROOT" not in targets:
                        continue
                    if isinstance(node.value, ast.Attribute):
                        continue  # PROJECT_ROOT = paths.PROJECT_ROOT is fine
                    offenders.append(os.path.relpath(path, paths.PROJECT_ROOT))
        self.assertEqual(offenders, [])

    def test_data_folder_is_outside_the_package(self):
        self.assertFalse(
            paths.DATA_ROOT.lower().startswith(paths.PROJECT_ROOT.lower() + os.sep + "webui"),
            "runtime data must never sit inside a package",
        )
        self.assertFalse(
            paths.DATA_ROOT.lower().startswith(paths.PROJECT_ROOT.lower() + os.sep + "src"),
        )

    def test_data_root_can_be_moved_with_an_env_var(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PYTB_DATA_ROOT": tmp}):
                import importlib

                reloaded = importlib.reload(paths)
                try:
                    self.assertEqual(os.path.realpath(reloaded.DATA_ROOT), os.path.realpath(tmp))
                    self.assertTrue(reloaded.data_path("jobs").startswith(tmp))
                finally:
                    os.environ.pop("PYTB_DATA_ROOT", None)
                    importlib.reload(paths)

    def test_library_falls_back_to_the_checkout_when_books_is_empty(self):
        # Patch both folders: on a machine that has already moved its books into
        # var/books this would otherwise assert against the user's real library.
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(paths, "BOOKS_DIR", os.path.join(tmp, "books")),                  mock.patch.object(paths, "PROJECT_ROOT", tmp):
                self.assertEqual(paths.library_dirs(), [tmp])

    def test_library_uses_the_books_folder_once_it_has_a_book(self):
        with tempfile.TemporaryDirectory() as tmp:
            books = os.path.join(tmp, "books")
            checkout = os.path.join(tmp, "checkout")
            os.makedirs(books)
            os.makedirs(checkout)
            open(os.path.join(books, "a.epub"), "wb").close()
            with mock.patch.object(paths, "BOOKS_DIR", books),                  mock.patch.object(paths, "PROJECT_ROOT", checkout):
                self.assertEqual(paths.library_dirs(), [books])

    def test_a_book_left_in_the_checkout_is_still_listed(self):
        """Dropping an EPUB next to the code must not hide it from the library."""
        with tempfile.TemporaryDirectory() as tmp:
            books = os.path.join(tmp, "books")
            checkout = os.path.join(tmp, "checkout")
            os.makedirs(books)
            os.makedirs(checkout)
            open(os.path.join(books, "moved.epub"), "wb").close()
            open(os.path.join(checkout, "stray.epub"), "wb").close()
            open(os.path.join(checkout, "notes.txt"), "wb").close()
            with mock.patch.object(paths, "BOOKS_DIR", books),                  mock.patch.object(paths, "PROJECT_ROOT", checkout):
                self.assertEqual(paths.library_dirs(), [books, checkout])

    def test_cache_keeps_the_legacy_folder_so_tts_is_not_rendered_again(self):
        legacy = os.path.join(paths.PROJECT_ROOT, "cache")
        if not os.path.isdir(legacy):
            self.skipTest("no legacy cache on this machine")
        self.assertEqual(os.path.realpath(paths.CACHE_DIR), os.path.realpath(legacy))

    def test_migrate_jobs_copies_without_moving(self):
        with tempfile.TemporaryDirectory() as tmp:
            new = os.path.join(tmp, "jobs")
            legacy = os.path.join(tmp, "legacy")
            os.makedirs(legacy)
            with open(os.path.join(legacy, "abc123.json"), "w", encoding="utf-8") as fh:
                fh.write('{"id": "abc123"}')
            with mock.patch.object(paths, "job_dirs", return_value=(new, legacy)):
                self.assertEqual(paths.migrate_jobs(), 1)
                self.assertTrue(os.path.isfile(os.path.join(new, "abc123.json")))
                self.assertTrue(os.path.isfile(os.path.join(legacy, "abc123.json")),
                                "the running server may still be writing there")
                # Idempotent: a second start copies nothing.
                self.assertEqual(paths.migrate_jobs(), 0)
            shutil.rmtree(tmp, ignore_errors=True)

    def test_migrate_jobs_never_copies_a_stop_marker(self):
        """A copied `.stop` (mtime preserved) makes a resumed job stop by itself.

        The legacy folder kept a marker from an old Stop; `copy2` put it back in
        the live folder with its original timestamp, and the worker's "is a stop
        requested?" check saw it and killed the run.
        """
        with tempfile.TemporaryDirectory() as tmp:
            new = os.path.join(tmp, "jobs")
            legacy = os.path.join(tmp, "legacy")
            os.makedirs(legacy)
            for name in ("abc123.json", "abc123.log", "abc123.stop"):
                with open(os.path.join(legacy, name), "w", encoding="utf-8") as fh:
                    fh.write('{"id": "abc123"}' if name.endswith(".json") else "1")
            with mock.patch.object(paths, "job_dirs", return_value=(new, legacy)):
                self.assertEqual(paths.migrate_jobs(), 2)
            copied = sorted(os.listdir(new))
            self.assertEqual(copied, ["abc123.json", "abc123.log"])
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
