"""Web management UI package for py-translate-book.

Local-only Flask app. Run with:  python webui/app.py
Then open http://127.0.0.1:5000
"""

import os as _os
import sys as _sys

# The domain package lives in src/ (standard src layout). The app is run from a
# checkout, not installed, so make it importable from every entry point
# (python -m webui.app, python -m unittest, apps/*.py, tools/*.py).
_SRC = _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "src")
if _os.path.isdir(_SRC) and _SRC not in _sys.path:
    _sys.path.insert(0, _SRC)
