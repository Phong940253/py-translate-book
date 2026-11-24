"""EPUB reader backend.

The implementation lives in four modules, because this file was 1 361
lines of three unrelated jobs:

* ``reader_page``  sanitized chapter XHTML, the CSP and the style sheet
* ``reader_book``  OPF/navigation parsing, the lazy chapter loader, search
* ``reader_state`` the reading-position sidecar
* ``reader_anns``  the annotations sidecar

Read-aloud is the domains job now (``pytb.tts``) and is re-exported
below, so ``webui.reader`` keeps answering every name it used to.
"""

from webui.reader_page import (  # noqa: F401  (compatibility re-export)
    _BLOCK_TAGS,
    _SKIP_TAGS,
    _IMG_EXTS,
    _CACHE_LOCK,
    _CACHE_MAX,
    _CH_CACHE_MAX,
    _CJK_CHAR_RE,
    looks_untranslated,
    _PLAIN_MAX,
    _RES_URL,
    _DOC_URL,
    CHAPTER_CSP,
    _ALLOWED_TAGS,
    _ALLOWED_ATTRS,
    _URL_ATTRS,
    _DROPPED_ATTRS,
    _CSS_URL_RX,
    _CSS_IMPORT_RX,
    _MIME,
    _H_RX,
    _TITLE_RX,
    _TAG_RX,
    _NAV_OPEN_RX,
    _TYPE_RX,
    _SCHEME_RX,
    _SCRIPT_STYLE_RX,
    _collapse,
    _decode,
    _quick_scan,
    _plain_of,
    _normalize_ref,
    _sanitize,
    _INJECT_CSS,
    _SKELETON,
    TARGET_LANG,
    _content_lang,
    _build_page,
    _res_ref,
    _collect_images,
    _extract_items,
)
from webui.reader_book import (  # noqa: F401  (compatibility re-export)
    _container_opf,
    _html_soup,
    _walk_ol,
    _parse_nav_doc,
    _parse_ncx,
    _retitle,
    _count_nodes,
    BookDoc,
    parse_book,
    load_book,
    search_book,
    _find_entry,
    find_image,
    read_image,
    _rewrite_css_urls,
    _css_value,
    read_resource,
)
from webui.reader_state import (  # noqa: F401  (compatibility re-export)
    _STATE_MAX_BYTES,
    state_path_for,
    _STATE_LOCK,
    state_rev,
    update_state,
    merge_bookmarks,
    load_state,
    save_state,
    _atomic_write,
)
import os  # noqa: F401  (tests patch webui.reader.os.*)

from webui.reader_anns import (  # noqa: F401  (compatibility re-export)
    _ANN_COLORS,
    _ANN_MAX,
    _ANN_FILE_MAX,
    _QUOTE_MAX,
    _NOTE_MAX,
    _CTX_MAX,
    _ANN_LOCK,
    ann_path_for,
    load_anns,
    save_anns,
    ann_validate,
)

# ---------------------------------------------------------------------------
# Read-aloud lives in the domain package now (src/pytb/tts); re-exported here
# because routes and older tests reach for ``reader.ENGINE`` / ``reader.TTSEngine``.
# ---------------------------------------------------------------------------
from pytb.checkpoint import checkpoint_info  # noqa: E402,F401  (re-export)
from pytb.tts import (  # noqa: E402,F401  (re-export)
    _AUTO_CHARS_FOR_THREE,
    _AUTO_WORKERS_CAP,
    _CHUNK_CHARS,
    _ends_abruptly,
    _PARALLEL_MIN_CHARS,
    _SILENCE_MIN,
    _SILENCE_SEC_PER_CHAR,
    _retry_frame_cap,
    _spoken_units,
    _suspects_extra_copy,
    _suspiciously_short,
    _take_is_whole,
    _to_wav,
    _CACHE_VER,
    ENGINE,
    MAX_TEXT,
    SynthSlot,
    TTSChapterCache,
    TTSCacheJob,
    TTSEngine,
    split_for_tts,
    split_for_tts_seg,
)

