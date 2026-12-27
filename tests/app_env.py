"""What ``webui.app`` needs from the machine, made up for the tests.

A fresh checkout has no ``config.yaml`` (git-ignored: it holds API keys) and no
frontend build, and tests must not read the real ones either way. Import this
before ``webui.app``: the paths are resolved when that module loads.
"""

import atexit
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

_DIR = tempfile.mkdtemp(prefix="pytb-test-env-")
atexit.register(shutil.rmtree, _DIR, ignore_errors=True)

if not os.environ.get("PYTB_CONFIG"):
    os.environ["PYTB_CONFIG"] = os.path.join(_DIR, "config.yaml")
    with open(os.environ["PYTB_CONFIG"], "w", encoding="utf-8") as _fh:
        _fh.write("openai:\n  api_key: sk-test\n  model: gpt-4o-mini\n")

# The library index, audio cache and illustrations of the tests go here, not into
# the user's var/. The folders must exist, or paths.py falls back to old ones.
if not os.environ.get("PYTB_DATA_ROOT"):
    os.environ["PYTB_DATA_ROOT"] = os.path.join(_DIR, "var")
    for _folder in ("cache", "music", os.path.join("images", "generated")):
        os.makedirs(os.path.join(_DIR, "var", _folder))

# Importing webui.app opens the default registry, which relabels the "running"
# jobs it finds: keep it away from the folder of someone who is translating.
if not os.environ.get("PYTB_JOB_DIR"):
    os.environ["PYTB_JOB_DIR"] = os.path.join(_DIR, "jobs")


def use_fake_build(webui_app) -> None:
    """Point the app at a one-page build when the frontend was never built."""
    if os.path.isfile(os.path.join(webui_app.DIST, "index.html")):
        return
    dist = os.path.join(_DIR, "dist")
    shutil.copytree(os.path.join(ROOT, "frontend", "public"), dist)
    with open(os.path.join(dist, "index.html"), "w", encoding="utf-8") as handle:
        handle.write('<!DOCTYPE html><html><body><div id="root"></div></body></html>')
    webui_app.DIST = dist
