"""Backwards-compatible entry point: the tool now lives in tools/maintenance/.

Kept because README documents ``python names_tool.py`` and the tests import it.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tools.maintenance.names_tool import *  # noqa: F401,F403
from tools.maintenance.names_tool import (  # noqa: F401
    _rename_key,
    _rename_relations,
)

if __name__ == "__main__":
    raise SystemExit(main())  # noqa: F821  (exported by the star import)
