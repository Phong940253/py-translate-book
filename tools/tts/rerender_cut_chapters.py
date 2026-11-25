"""Delete and re-render the chapters `scan_cut_pieces.py` flagged.

Deleting a bundle is what makes it re-render: the cache is keyed by
(voice, book, chapter, version), and the audio was rendered from a piece the old
guard truncated. Re-rendering goes through the fixed guard with N engine
instances (`--workers`), one chapter at a time so progress is visible.

  python tools/tts/rerender_cut_chapters.py --workers 3 [--dry-run]

Needs enough commit memory for (workers + 1) model instances; without it the ONNX
runtime raises MemoryError before the first chapter.
"""
import argparse, sys, os, json, time
sys.path.insert(0, "src"); sys.path.insert(0, ".")
from pytb.paths import BOOKS_DIR, TTS_CACHE_DIR
from pytb.tts.cache import TTSChapterCache
from pytb.tts.engine import TTSEngine
from webui.reader_book import parse_book

VOICE = "Ngọc Huyền"
ap = argparse.ArgumentParser()
ap.add_argument("--list", default=".tmp/tts_cut_chapters.json")
ap.add_argument("--workers", type=int, default=int(os.environ.get("W", "3")))
ap.add_argument("--dry-run", action="store_true")
args = ap.parse_args()
targets = json.load(open(args.list, encoding="utf-8"))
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


paths = {}
work = {}
for key, chs in targets.items():
    book, voice = key.split("\x00")
    work.setdefault(book, []).extend(chs)
    paths[book] = resolve(book)

cache = TTSChapterCache(str(TTS_CACHE_DIR))
for book, chs in work.items():
    for ch in chs:
        try:
            have = cache.cached_chapters(book, VOICE)
            if any(int(h.get("ch", 0)) == int(ch) for h in have):
                print("already rendered", book, ch, flush=True)
                continue
            if args.dry_run:
                print("would delete", book, ch, flush=True)
                continue
            res = cache.delete_chapter(book, VOICE, ch)
            print("deleted", book, ch, res.get("deleted"), flush=True)
        except Exception as e:                      # noqa: BLE001
            print("delete failed", book, ch, e, flush=True)

if args.dry_run:
    raise SystemExit("dry run: nothing rendered")
eng = TTSEngine(str(TTS_CACHE_DIR))
eng.ensure_warm()
for _ in range(600):                  # the model loads on a background thread
    if eng.state in ("ready", "error"):
        break
    time.sleep(2)
print("engine:", eng.status(), flush=True)
if eng.state != "ready":
    raise SystemExit(f"engine failed: {eng.status()}")
for book, chs in work.items():
    doc = parse_book(paths[book])
    for ch in sorted(chs):
        st = eng.start_cache(doc, VOICE, ch, 1, book=book, workers=args.workers)
        print("render", book, ch, {k: st.get(k) for k in ("state", "workers")}, flush=True)
        while True:
            time.sleep(5)
            s = eng.cache_status()
            job = s.get("job") or {}
            if job.get("state") not in ("running", "warming"):
                print("  done", ch, {k: job.get(k) for k in ("chapters_done", "chapters_total", "errors")}, flush=True)
                break
print("ALL DONE", flush=True)
