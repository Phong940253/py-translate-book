"""Compatibility module for the web API tests.

The suite was 3 700 lines in one class; it now lives in ``tests/test_webui_*.py``
by area, on the shared base in ``tests/web_support.py``. This module re-exports
the fixtures other test modules import (``from tests.test_webui import
_FakeBookDoc``) and keeps ``python -m unittest tests.test_webui`` working.
"""

from tests.web_support import (  # noqa: F401  (re-exported fixtures)
    PROJECT_ROOT,
    BadStructureEngine,
    StubEngine,
    WebUITestCase,
    _FakeBookDoc,
    _make_epub,
    _make_epub_with_cover,
    _PNG,
    _SubprocSlowEngine,
)
from tests import (  # noqa: F401  (so discovery via this module still runs them)
    test_webui_jobs,
    test_webui_library,
    test_webui_pages,
    test_webui_reader,
    test_webui_tts_cache,
    test_webui_tts_prerender,
    test_webui_tts_stream,
)
