"""Whole-chapter audio for the reader: one file, one media element.

Read-aloud survives the screen going off only when a media element owns one
continuous source: chaining one blob per sentence means the element stops
between sentences, and Chrome freezes the page around that gap after a few
minutes hidden. The disk bundle is exactly that continuous source, and it is an
MP3 instead of the 48 kHz WAV that ``/api/tts/stream`` delivers.

This module is the engine-side half; ``webui.tts_audio`` serves the bytes and
``TTSChapterCache.chapter_audio`` resolves the manifest rows.
"""

from __future__ import annotations

import os


def chapter_audio(engine, doc, ch: int, voice=None, fill: int = 0):
    """Timing for a cached chapter, or the list of paragraphs it is missing.

    Returns ``None`` when the chapter has no bundle at all, else a dict with
    ``paths``/``sr``/``items`` (see ``TTSChapterCache.chapter_audio``), or
    ``{"missing": [indices]}`` when paragraphs are not in any bundle yet.

    ``fill`` renders up to that many missing paragraphs first: the cache always
    ends up a few paragraphs short of a chapter (a paragraph that was edited, a
    render that failed, a piece count that changed), and without filling, the
    continuous-source path would practically never apply. More missing than that
    means the chapter was never pre-rendered — the caller falls back to the
    sentence stream, which writes itself through as it plays, so the *next* play
    of that chapter gets a bundle.
    """
    from .engine import MAX_TEXT, _collapse

    if engine.disk is None:
        return None
    voice = engine.resolve_voice(voice)
    book = os.path.basename(getattr(doc, "path", "") or "")
    # The index the reader uses is the *document* item index (a heading item
    # counts), not the position among paragraphs. The reader seeks and
    # highlights by that index, so the timing has to speak the same numbers: a
    # mismatch makes a click on a late paragraph match nothing, and the reader
    # then starts the whole chapter from the top.
    texts = []
    for index, it in enumerate(doc.chapter(ch)["items"]):
        if not isinstance(it, dict) or it.get("type") != "p":
            continue
        texts.append((index, _collapse(it.get("text") or "")[:MAX_TEXT]))
    info = engine.disk.chapter_audio(book, voice, int(ch), texts)
    if not info or "missing" not in info:
        return info
    missing = [i for i, text in texts if i in set(info["missing"]) and text]
    if not fill or not missing or len(missing) > fill:
        return info
    if engine.state != "ready":
        return info
    engine._book_ctx = (book, int(ch))
    by_index = dict(texts)
    for index in missing:
        try:
            for _header, _wav in engine.synthesize_stream(by_index[index], voice):
                pass
        except (RuntimeError, OSError, ValueError):
            # A fill never breaks playback: whatever is missing stays missing
            # and the caller streams those paragraphs instead.
            return engine.disk.chapter_audio(book, voice, int(ch), texts)
    return engine.disk.chapter_audio(book, voice, int(ch), texts)
