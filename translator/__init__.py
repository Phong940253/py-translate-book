"""Backwards-compatible alias for the domain package, now ``src/pytb``.

Nothing is defined here any more. This module registers ``pytb`` and each of its
submodules under the old ``translator.*`` names so the 85 scripts in ``tools/``,
older tests and any local clone keep importing what they always did. Importing
``translator.translator`` yields the *same* module object as ``pytb.translator``
(no second copy, so isinstance/patching still work).

New code should import ``pytb`` directly.
"""

import os
import sys

_SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

import pytb  # noqa: E402

_SUBMODULES = (
    "calque",
    "config",
    "diff",
    "discord_notifier",
    "engines",
    "epub_utils",
    "global_rules",
    "html_utils",
    "illustration",
    "job",
    "logging_utils",
    "model_lister",
    "paths",
    "registry",
    "runner",
    "segmenter",
    "translator",
)

for _name in _SUBMODULES:
    _mod = __import__(f"pytb.{_name}", fromlist=["_"])
    sys.modules[f"{__name__}.{_name}"] = _mod

sys.modules["translator"] = pytb
sys.modules["pytb"] = pytb
