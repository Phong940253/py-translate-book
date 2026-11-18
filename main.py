"""Backwards-compatible entry point: the CLI now lives in ``apps/translate.py``.

``python main.py ...`` keeps working exactly as before; new docs point at
``python -m apps.translate``.
"""
import sys

from apps.translate import main

if __name__ == "__main__":
    sys.exit(main())
