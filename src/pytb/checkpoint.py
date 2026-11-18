"""The translation checkpoint file, read by the reader and by pre-render.

``<output>.checkpoint.json`` is written by the translation job once per finished
chapter, so it is both "where the translator is" and the progress signal a
waiting pre-render chapter loop polls. Kept in the domain package because both
sides need it and neither owns it.
"""

from __future__ import annotations

import json


def checkpoint_info(path: str):
    """``<book>.checkpoint.json`` as ``{last_completed, completed, to_chapter}``.

    Returns None when there is no (readable) checkpoint.
    """
    if not path:
        return None
    try:
        with open(f"{path}.checkpoint.json", "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    if not isinstance(data, dict):
        return None

    def _int(key):
        try:
            return int(data.get(key) or 0)
        except (TypeError, ValueError):
            return 0

    return {
        "last_completed": _int("last_completed_chapter"),
        "completed": bool(data.get("completed")),
        "to_chapter": _int("to_chapter"),
    }
