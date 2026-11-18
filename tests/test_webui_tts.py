"""Compatibility module for the read-aloud tests.

They were one 1 500-line class; they now live in ``tests/test_webui_tts_*.py``
by subject (stream, cache, pre-render) on the shared base in
``tests/web_support.py``. This module keeps ``python -m unittest
tests.test_webui_tts`` working.
"""

from tests import (  # noqa: F401  (so discovery via this module still runs them)
    test_webui_tts_cache,
    test_webui_tts_prerender,
    test_webui_tts_stream,
)
