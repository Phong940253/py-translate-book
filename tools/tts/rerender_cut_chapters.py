"""Delete and re-render the chapters `scan_cut_pieces.py` flagged.

Deleting a bundle is what makes it re-render: the cache is keyed by
(voice, book, chapter, version), and the audio was rendered from a piece the old
guard truncated. Re-rendering goes through the fixed guard with N engine
instances (`--workers`), one chapter at a time so progress is visible.

  python tools/tts/rerender_cut_chapters.py --workers 3 [--dry-run]

Needs enough commit memory for (workers + 1) model instances; without it the ONNX
runtime raises MemoryError before the first chapter.
"""
import argparse
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path[:0] = [os.path.join(ROOT, "src"), ROOT]

from pytb.paths import BOOKS_DIR, TTS_CACHE_DIR  # noqa: E402
from pytb.tts.cache import TTSChapterCache  # noqa: E402


def resolve(book):
    """Path handed to ``parse_book``; the manifest key itself may be a bare name.

    The key is whatever the chapter was cached under. Only the file lookup has
    to move: the library lives in ``paths.BOOKS_DIR`` now, while manifests
    written earlier hold a name relative to the repo root.
    """
    if os.path.isabs(book) and os.path.exists(book):
        return book
    for folder in (os.getcwd(), str(BOOKS_DIR)):
        path = os.path.join(folder, book)
        if os.path.exists(path):
            return path
    return book


def load_targets(path):
    """``[(book, voice, chapters)]`` from the scan's ``book\\0voice`` keys."""
    with open(path, encoding="utf-8") as handle:
        listed = json.load(handle)
    return [(*key.split("\x00"), sorted(chs)) for key, chs in listed.items()]


def already_rendered(cache, book, voice, ch, scanned_at):
    """Whether this chapter was rendered again after the scan flagged it.

    Being cached proves nothing: every flagged chapter is, that is where the
    scan found it. Only audio newer than the list has been repaired.
    """
    if not any(int(have["n"]) == int(ch) for have in cache.cached_chapters(book, voice)):
        return False
    try:
        made = os.path.getmtime(cache._base(voice, book, ch) + ".mp3")  # noqa: SLF001
    except OSError:
        return False
    return made > scanned_at


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--list", default=".tmp/tts_cut_chapters.json")
    ap.add_argument("--workers", type=int, default=int(os.environ.get("W", "3")))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    scanned_at = os.path.getmtime(args.list)
    cache = TTSChapterCache(str(TTS_CACHE_DIR))
    work = []
    try:
        for book, voice, chs in load_targets(args.list):
            todo = [ch for ch in chs if not already_rendered(cache, book, voice, ch, scanned_at)]
            print(f"{book} [{voice}]: {len(todo)} to render, "
                  f"{len(chs) - len(todo)} already rendered", flush=True)
            if todo:
                work.append((book, voice, todo))
        if args.dry_run:
            for book, voice, chs in work:
                print("would delete", book, voice, chs, flush=True)
            return 0
        if not work:
            return 0
        return render(cache, work, args.workers)
    finally:
        cache.close()


def render(cache, work, workers):
    """Delete and re-render each chapter, once the model is known to load."""
    # The engine is heavy and needs the model, so a dry run never touches it.
    from pytb.tts.engine import TTSEngine
    from webui.reader_book import parse_book

    docs = {book: parse_book(resolve(book)) for book, _voice, _chs in work}
    eng = TTSEngine(str(TTS_CACHE_DIR))
    eng.ensure_warm()
    for _ in range(600):                  # the model loads on a background thread
        if eng.state in ("ready", "error"):
            break
        time.sleep(2)
    print("engine:", eng.status(), flush=True)
    if eng.state != "ready":
        raise SystemExit(f"engine failed: {eng.status()}")
    for book, voice, chs in work:
        for ch in chs:
            res = cache.delete_chapter(book, voice, ch)
            print("deleted", book, ch, res.get("deleted"), flush=True)
            st = eng.start_cache(docs[book], voice, ch, 1, book=book, workers=workers)
            print("render", book, ch, {k: st.get(k) for k in ("state", "workers")}, flush=True)
            while True:
                time.sleep(5)
                job = eng.cache_status().get("job") or {}
                if job.get("state") not in ("running", "warming"):
                    print("  done", ch, {k: job.get(k) for k in
                                         ("chapters_done", "chapters_total", "errors")}, flush=True)
                    break
    print("ALL DONE", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
