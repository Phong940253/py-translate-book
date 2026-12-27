import os as _os
import sys as _sys

# The domain package lives in src/ (standard src layout). The app is run from a
# checkout, not installed, so make it importable from every entry point
# (python -m webui.app, python -m unittest, apps/*.py, tools/*.py).
_ROOT = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
_SRC = _os.path.join(_ROOT, "src")
for _path in (_ROOT, _SRC):
    if _os.path.isdir(_path) and _path not in _sys.path:
        _sys.path.insert(0, _path)


# Before any test imports the app: its paths are resolved at import time.
from tests import app_env as _app_env  # noqa: E402,F401
