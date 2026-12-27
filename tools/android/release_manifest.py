"""Publish a release APK so the app can offer it to itself.

Run by the Gradle release hook (`doLast` of `assembleRelease`), right after the
APK is copied to the Dropbox folder. It does two things:

1. copies the APK into `var/app/` (git-ignored) where `webui/api/app_update.py`
   serves it, and
2. writes `var/app/release.json` — the numbers a file name cannot carry: the
   version **code** Android compares against the installed build, the sha256 the
   phone verifies before handing the file to `PackageInstaller`, and the release
   notes the update sheet shows.

The APK itself stays the source of truth: without this sidecar the route still
publishes the file and the client falls back to comparing version names.

    python tools/android/release_manifest.py                 # newest built APK
    python tools/android/release_manifest.py --apk <path> --print
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src"))

from pytb import paths  # noqa: E402  (needs the path above)

BUILD_GRADLE = os.path.join(ROOT, "frontend", "android", "app", "build.gradle")
CHANGELOG = os.path.join(ROOT, "frontend", "android", "changelog.md")
OUTPUT_DIR = os.path.join(ROOT, "frontend", "android", "app", "build", "outputs",
                          "apk", "release")
MANIFEST = "release.json"
APK_RX = re.compile(r"^py-translate-book-(?P<version>\d+(?:\.\d+)*)\.apk$")


def gradle_version(path: str = BUILD_GRADLE) -> tuple[int | None, str | None]:
    """``(versionCode, versionName)`` as written in ``build.gradle``."""
    try:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return None, None
    code = re.search(r"^\s*versionCode\s+(\d+)", text, re.MULTILINE)
    name = re.search(r'^\s*versionName\s+"([^"]+)"', text, re.MULTILINE)
    return (int(code.group(1)) if code else None,
            name.group(1) if name else None)


def notes_for(version: str, path: str = CHANGELOG) -> str:
    """The `## <version>` section of the changelog, as plain text.

    Release notes have to be readable on a phone in a bottom sheet, so the
    markdown is stripped down to bullets: heading out, `- ` kept, everything
    else as one line. An unknown version yields an empty string — the sheet then
    shows just the version and the size.
    """
    try:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return ""
    lines = text.splitlines()
    start = None
    for index, line in enumerate(lines):
        if re.match(r"^##\s+v?%s\s*$" % re.escape(version), line):
            start = index + 1
            break
    if start is None:
        return ""
    collected = []
    for line in lines[start:]:
        if line.startswith("## "):
            break
        stripped = line.strip()
        if not stripped:
            continue
        # A bullet wrapped over several lines is one bullet: the changelog is
        # written to fit a text editor column, not a sheet. Prefixing every
        # physical line with "- " turned one sentence into three bullets that
        # each ended mid-word on the phone.
        if stripped.startswith("- "):
            collected.append(stripped)
        elif collected:
            collected[-1] += " " + stripped
        else:
            collected.append("- " + stripped)
    return "\n".join(collected)


def sha256_of(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def newest_built(directory: str = OUTPUT_DIR) -> str | None:
    try:
        names = [n for n in os.listdir(directory) if APK_RX.match(n)]
    except OSError:
        return None
    if not names:
        return None
    names.sort(key=lambda n: [int(p) for p in APK_RX.match(n).group("version").split(".")])
    return os.path.join(directory, names[-1])


def build_manifest(apk: str, *, version_code: int | None = None,
                   version_name: str | None = None, notes: str | None = None) -> dict:
    """The manifest describing ``apk``; writes nothing."""
    name = os.path.basename(apk)
    match = APK_RX.match(name)
    if not match:
        raise SystemExit("not a release APK: %s (expected py-translate-book-<ver>.apk)" % name)
    version = match.group("version")
    if version_name and version_name != version:
        raise SystemExit("build.gradle says %s but the file is %s" % (version_name, name))
    return {
        "versionName": version,
        "versionCode": version_code,
        "size": os.path.getsize(apk),
        "sha256": sha256_of(apk),
        "notes": notes if notes is not None else notes_for(version),
        "releasedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "apk": name,
    }


def publish(apk: str, *, version_code: int | None = None, version_name: str | None = None,
            notes: str | None = None, out_dir: str | None = None) -> dict:
    """Copy ``apk`` into the served folder and return the manifest it wrote."""
    manifest = build_manifest(apk, version_code=version_code, version_name=version_name,
                              notes=notes)
    out_dir = out_dir or paths.APP_DIR
    os.makedirs(out_dir, exist_ok=True)
    target = os.path.join(out_dir, manifest["apk"])
    if os.path.realpath(apk) != os.path.realpath(target):
        shutil.copy2(apk, target)
    # One writer, one file: the route reads it whole or not at all, so a half
    # written manifest must never be visible under the real name.
    partial = os.path.join(out_dir, MANIFEST + ".part")
    with open(partial, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.replace(partial, os.path.join(out_dir, MANIFEST))
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", help="APK to publish (default: newest in the build folder)")
    parser.add_argument("--print", dest="show", action="store_true",
                        help="print the manifest instead of writing the file")
    args = parser.parse_args(argv)
    apk = args.apk or newest_built()
    if not apk or not os.path.isfile(apk):
        print("no release APK found; build one first", file=sys.stderr)
        return 1
    code, name = gradle_version()
    if args.show:
        manifest = build_manifest(apk, version_code=code, version_name=name)
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
        return 0
    manifest = publish(apk, version_code=code, version_name=name)
    print("published %s (%d bytes) -> %s" % (manifest["apk"], manifest["size"],
                                             paths.APP_DIR))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
