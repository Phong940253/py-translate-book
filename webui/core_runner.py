"""Backwards-compatible alias: this module now lives in pytb.runner."""

import os
import sys

_SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from pytb import runner as _module

sys.modules[__name__] = _module
