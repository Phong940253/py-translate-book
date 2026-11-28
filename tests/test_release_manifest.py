"""The release step that makes a build visible to the phone.

`tools/android/release_manifest.py` runs from the Gradle `doLast` hook and is the
only thing that decides what "the newest release" means. Two details there are
load-bearing and easy to get wrong later:

* the manifest's `versionName` must be the one from `build.gradle`, not from the
  file name, so a mislabelled APK is refused instead of published;
* release notes are read from one `## <version>` section and must stop at the
  next heading — otherwise every release inherits the newest notes.

A missing changelog, missing python or an unreadable gradle file must never turn
a produced APK into a failed release, so those paths return calmly.
"""

import importlib.util
import json
import os
import shutil
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


release = _load("release_manifest", os.path.join("tools", "android", "release_manifest.py"))


class ReleaseManifestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.apk = os.path.join(self.tmp, "py-translate-book-9.9.apk")
        with open(self.apk, "wb") as handle:
            handle.write(b"PK\x03\x04" + b"apk-bytes" * 100)
        self.out = os.path.join(self.tmp, "app")

    def write_changelog(self, text):
        path = os.path.join(self.tmp, "changelog.md")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    def test_notes_belong_to_one_version_only(self):
        path = self.write_changelog(
            "# Changelog\n\n"
            "## 1.6\n\n- Việc của 1.6\n- Việc thứ hai\n\n"
            "## 1.5\n\n- Việc của 1.5\n"
        )

        notes = release.notes_for("1.5", path)

        self.assertEqual(notes, "- Việc của 1.5")

    def test_notes_stop_at_the_next_heading(self):
        path = self.write_changelog("## 1.6\n\n- Việc của 1.6\n\n## 1.5\n\n- Việc của 1.5\n")

        notes = release.notes_for("1.6", path)

        self.assertEqual(notes, "- Việc của 1.6")
        self.assertNotIn("1.5", notes)

    def test_notes_keep_bullets_and_drop_blank_lines(self):
        path = self.write_changelog("## 1.6\n\n\n- một\n\n- hai\n")

        self.assertEqual(release.notes_for("1.6", path), "- một\n- hai")

    def test_a_wrapped_bullet_is_still_one_bullet(self):
        # The changelog is wrapped to fit a text editor, and the sheet on the
        # phone showed the tail of each sentence as a bullet of its own.
        path = self.write_changelog(
            "## 1.6\n\n- Sửa lỗi bấm liên tục bị chồng tiếng:\n  chỉ một engine phát\n- Việc khác\n"
        )

        notes = release.notes_for("1.6", path)

        self.assertEqual(notes.splitlines()[0],
                         "- Sửa lỗi bấm liên tục bị chồng tiếng: chỉ một engine phát")
        self.assertEqual(len(notes.splitlines()), 2)

    def test_an_unknown_version_has_no_notes(self):
        path = self.write_changelog("## 1.6\n\n- một\n")
        self.assertEqual(release.notes_for("3.0", path), "")
        self.assertEqual(release.notes_for("1.6", os.path.join(self.tmp, "nope.md")), "")

    def test_the_version_code_comes_from_gradle(self):
        code, name = release.gradle_version()
        self.assertIsInstance(code, int)
        self.assertRegex(name or "", r"^\d+(\.\d+)*$")

    def test_publishing_copies_the_apk_and_writes_the_manifest(self):
        manifest = release.publish(self.apk, version_code=42, version_name="9.9",
                                   notes="- thử", out_dir=self.out)

        self.assertEqual(manifest["versionName"], "9.9")
        self.assertEqual(manifest["versionCode"], 42)
        self.assertEqual(manifest["sha256"], release.sha256_of(self.apk))
        self.assertEqual(manifest["size"], os.path.getsize(self.apk))
        self.assertTrue(os.path.isfile(os.path.join(self.out, "py-translate-book-9.9.apk")))
        with open(os.path.join(self.out, "release.json"), encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["notes"], "- thử")

    def test_no_partial_manifest_is_left_behind(self):
        release.publish(self.apk, version_code=42, version_name="9.9", out_dir=self.out)

        self.assertFalse(os.path.exists(os.path.join(self.out, "release.json.part")))

    def test_a_mislabelled_apk_is_refused(self):
        with self.assertRaises(SystemExit):
            release.publish(self.apk, version_name="9.8", out_dir=self.out)

    def test_a_file_that_is_not_a_release_apk_is_refused(self):
        other = os.path.join(self.tmp, "app-release.apk")
        shutil.copy2(self.apk, other)
        with self.assertRaises(SystemExit):
            release.publish(other, out_dir=self.out)

    def test_the_newest_built_apk_is_picked_numerically(self):
        built = os.path.join(self.tmp, "built")
        os.makedirs(built)
        for version in ("1.9", "1.10", "1.4"):
            shutil.copy2(self.apk, os.path.join(built, "py-translate-book-%s.apk" % version))

        self.assertEqual(os.path.basename(release.newest_built(built)),
                         "py-translate-book-1.10.apk")

    def test_an_empty_build_folder_means_nothing_to_publish(self):
        built = os.path.join(self.tmp, "empty")
        os.makedirs(built)
        self.assertIsNone(release.newest_built(built))


if __name__ == "__main__":
    unittest.main()
