"""The read-aloud engine: one warm model, a synthesis LRU, and the pre-render
job that fills the disk cache chapter by chapter."""
import concurrent.futures
import gc
import json
import logging
import os
import queue
import threading
import time
from collections import OrderedDict

from ..checkpoint import chapter_done, checkpoint_info
from .voices import PREFERRED_VOICE, CustomVoiceMixin
from .cache import (
    TTSChapterCache,
    _AUDIO_EXT,
    _BUNDLE_TTL,
    _CACHE_SUBDIR,
    _CACHE_VER,
    _DB_NAME,
    _DB_SCHEMA,
    _DB_TIMEOUT,
    _INDEX_EXT,
)
from .render import render_piece
from .split import (
    _collapse,
    MAX_TEXT,
    _AUTO_CHARS_FOR_THREE,
    _AUTO_WORKERS_CAP,
    _CACHE_MAX_BYTES,
    _CACHE_MAX_ENTRIES,
    _CHUNK_CHARS,
    _GAP_SECS,
    _PARALLEL_MIN_CHARS,
    _SAMPLE_RATE,
    _to_wav,
    split_for_tts,
    split_for_tts_seg,
)



class SynthSlot:
    """One engine instance plus the lock that serializes calls on it.

    ``TTSEngine`` owns one warm instance for playback; a pre-render job asks
    ``synth_slots()`` for several so it can render paragraphs concurrently.
    """

    __slots__ = ("tts", "sr", "lock")

    def __init__(self, tts, sr: float, lock=None):
        self.tts = tts
        self.sr = float(sr)
        self.lock = lock or threading.Lock()

class TTSEngine(CustomVoiceMixin):
    """Lazy VieNeu-TTS wrapper: warm-up in a thread, serialized synthesis."""

    def __init__(self, cache_dir=None):
        self._lock = threading.Lock()      # one synthesis at a time
        self._state_lock = threading.Lock()
        self._cache = OrderedDict()             # (voice, text) → (wav, segs, bytes)
        self._cache_lock = threading.Lock()
        self._cache_bytes = 0
        self._thread = None
        self._tts = None
        self.state = "idle"                # idle | loading | ready | error
        self.error = None
        self.voices = []                   # [{"id", "label", "gender", "region"}]
        self.default_voice = None
        self.load_seconds = None
        # Disk chapter cache — off unless a root is given (webui passes one
        # at startup; tests build engines with a tmp dir or none at all).
        self.disk = TTSChapterCache(cache_dir) if cache_dir else None
        self._book_ctx = None              # (book basename, ch); see note_chapter
        self._job_lock = threading.RLock()  # guards _job + clear/start races
        self._job = None                   # TTSCacheJob, current or last
        # Extra engine instances used only by the pre-render job. A single
        # ONNX session tops out at ~39 chars/s on an i5-12400 whether it gets
        # 3, 6 or 12 intra-op threads (the decode loop is latency-bound), so
        # throughput comes from running several instances: 2 → ~57 chars/s,
        # 3 → ~63. They are built lazily and never touched by playback.
        try:
            self.prefetch_workers = max(
                1, int(os.environ.get("PYTB_TTS_WORKERS", "2") or 2))
        except ValueError:
            self.prefetch_workers = 2
        self._synth_factory = None          # set once the real engine loads
        self._slots = []                    # [SynthSlot | None], built on demand
        self._slot_lock = threading.Lock()

    def enable_disk(self, root: str):
        """Attach the chapter disk cache (webui startup)."""
        cache = TTSChapterCache(root)
        cache.warm_async()      # a first run migrates behind the engine load
        self.disk = cache

    # -- lifecycle ---------------------------------------------------------
    def ensure_warm(self):
        """Start the background load once (never blocks the request)."""
        with self._state_lock:
            if self.state in ("loading", "ready"):
                return
            self.state = "loading"
            self._thread = threading.Thread(
                target=self._load, name="tts-warmup", daemon=True
            )
            self._thread.start()

    def wait_until_ready(self, timeout: float = 25.0) -> str:
        """Warm the engine and wait for it, up to ``timeout`` seconds.

        ``ensure_warm`` loads in a thread and returns at once, so the first
        request after a server restart used to answer 503 "tts not ready" even
        though the model was seconds away — on a phone that is a press that
        does nothing. The stream endpoint waits here instead; a slow cold start
        answers later rather than failing.
        """
        self.ensure_warm()
        deadline = time.monotonic() + max(0.0, timeout)
        while self.state == "loading" and time.monotonic() < deadline:
            time.sleep(0.2)
        return self.state

    @staticmethod
    def _build_tts():
        """One VieNeu instance (a pre-render worker gets its own)."""
        from .model import build_tts

        return build_tts()

    def _preset_voice_entries(self, tts) -> list:
        """The built-in voices, shaped for the API and the voice picker."""
        voices = []
        for desc, vid in tts.list_preset_voices():
            info = tts._preset_voices.get(vid) or {}
            voices.append(
                {
                    "id": vid,
                    # preset key = short name ("Hải Đăng"); the first element
                    # is the marketing line ("⭐ Hải Đăng — Nam · Bắc · …")
                    "label": vid or desc,
                    "desc": desc,
                    "gender": info.get("gender"),
                    "region": info.get("region"),
                    "style": info.get("style"),
                    "custom": False,
                }
            )
        return voices

    def _load(self):
        started = time.time()
        try:
            tts = self._build_tts()
            voices = self._preset_voice_entries(tts) + self._custom_voice_entries(tts)
            with self._state_lock:
                self._tts = tts
                self._synth_factory = self._build_tts
                self.voices = voices
                available_ids = {item["id"] for item in voices}
                self.default_voice = (
                    PREFERRED_VOICE
                    if PREFERRED_VOICE in available_ids
                    else tts._default_voice or (voices[0]["id"] if voices else None)
                )
                self.load_seconds = round(time.time() - started, 1)
                self.state = "ready"
                self.error = None
        except Exception as e:  # noqa: BLE001
            with self._state_lock:
                self.state = "error"
                self.error = f"{type(e).__name__}: {e}"

    def status(self) -> dict:
        with self._state_lock:
            return {
                "state": self.state,
                "error": self.error,
                "load_seconds": self.load_seconds,
                "voices": list(self.voices),
                "default": self.default_voice,
            }

    # -- synthesis ---------------------------------------------------------
    def _cache_get(self, key):
        with self._cache_lock:
            hit = self._cache.get(key)
            if hit is not None:
                self._cache.move_to_end(key)
                return hit[0], hit[1]
            return None

    def _cache_put(self, key, wav, segs, size=None):
        if size is None:
            size = len(wav)
        if size > _CACHE_MAX_BYTES // 4:   # one giant item must not evict all
            return
        with self._cache_lock:
            replaced = self._cache.pop(key, None)
            if replaced is not None:     # two threads rendered the same piece
                self._cache_bytes -= replaced[2]
            self._cache[key] = (wav, segs, size)
            self._cache_bytes += size
            while self._cache and (
                len(self._cache) > _CACHE_MAX_ENTRIES
                or self._cache_bytes > _CACHE_MAX_BYTES
            ):
                _k, dropped = self._cache.popitem(last=False)
                self._cache_bytes -= dropped[2]

    def _session(self, voice):
        """Resolve ``(tts, sample_rate, voice)`` for a request; raises
        RuntimeError when the engine is not ready and falls back to the
        default voice for unknown presets."""
        with self._state_lock:
            tts = self._tts
            ready = self.state == "ready"
            default = self.default_voice
            known = {v["id"] for v in self.voices}
        if not ready or tts is None:
            raise RuntimeError(f"tts not ready (state={self.state})")

        if voice not in known:  # unknown/None preset → fall back to the default
            voice = default
        voice = voice or default
        sr = float(getattr(tts, "sample_rate", _SAMPLE_RATE))
        return tts, sr, voice

    def release_slots(self) -> int:
        """Give the pre-render engines back to the OS.

        Each extra slot is a whole copy of the model — measured on this box at
        **+1.9 GB resident / +2.2 GB commit per extra engine** (`docs/tts-memory.md`)
        — and the job that built them kept them for as long as the server ran: a
        3-worker pre-render left ~6.7 GB charged to an idle webui. The next job
        rebuilds them lazily, in the background, during chapter 1.

        Safe by construction: ``_extra_slot`` builds inside ``_slot_lock``, so
        taking the lock waits out any engine still loading; nothing outside a
        pre-render job ever holds a slot (playback uses the warm engine).
        """
        with self._slot_lock:
            count = sum(1 for slot in self._slots if slot is not None)
            self._slots = []          # the only strong refs; dropped here
        if count:
            gc.collect()
        return count

    def synth_slots(self, count: int, voice) -> list:
        """``count`` engines for a pre-render job (the warm one first).

        Extra instances are built on first use and kept for the job (see
        ``release_slots``); a failure to build one just yields fewer slots.
        Playback keeps using the warm instance alone.
        """
        with self._state_lock:
            tts = self._tts
            ready = self.state == "ready"
            factory = self._synth_factory
            default = self.default_voice
        if not ready or tts is None:
            raise RuntimeError(f"tts not ready (state={self.state})")
        voice = voice or default
        with self._state_lock:
            known = {v["id"] for v in self.voices}
        if voice not in known:
            voice = default
        slots = [SynthSlot(tts, getattr(tts, "sample_rate", _SAMPLE_RATE),
                           self._lock)]
        if factory is None:
            return slots
        for index in range(1, max(1, int(count))):
            slot = self._extra_slot(index, factory)
            if slot is not None:
                slots.append(slot)
        return slots

    def _extra_slot(self, index: int, factory):
        with self._slot_lock:
            while len(self._slots) < index:
                self._slots.append(None)
            slot = self._slots[index - 1]
            if slot is not None:
                return slot
            logging.info("TTS pre-render: loading engine #%d", index + 1)
            try:
                tts = factory()
            except Exception as e:  # noqa: BLE001 — fall back to fewer workers
                logging.warning("TTS pre-render: extra engine failed: %s", e)
                return None
            slot = SynthSlot(tts, getattr(tts, "sample_rate", _SAMPLE_RATE))
            # A fresh engine has the presets only: pre-render with a cloned voice
            # would otherwise fail on a worker that never heard of it.
            self._custom_voice_entries(tts)
            self._slots[index - 1] = slot
            return slot

    def _render_piece(self, part: str, voice, tts, sr: float, lock=None):
        """Synthesize one split piece → audio samples (see ``render_piece``).

        ``lock`` serializes calls on one engine instance: playback passes the
        shared ``self._lock``, a pre-render worker its own slot lock.
        """
        return render_piece(part, voice, tts, sr, lock or self._lock,
                            self._cache_get, self._cache_put)

    def note_chapter(self, path: str, ch) -> None:
        """Remember the chapter the reader just opened: paragraphs rendered
        while it is active are bundled into that chapter's cache files."""
        try:
            ch = int(ch)
        except (TypeError, ValueError):
            return
        book = os.path.basename(path or "")
        if book and ch > 0:
            self._book_ctx = (book, ch)

    def _save_item(self, voice, text: str, pieces, samples, sr: float,
                   book=None, ch=None) -> None:
        """Write-through one finished paragraph to the disk bundle.

        Uses the current chapter noted by the reader unless the caller
        (the batch job) names one. Silent-only items are skipped — their
        zeros rebuild in ~0 ms and an unreadable 6000-char span would
        otherwise park a silent MP3 on disk. Never raises."""
        import numpy as np

        d = self.disk
        if d is None or not any(np.asarray(x).any() for x in samples):
            return
        if not book or not ch:
            ctx = self._book_ctx
            if ctx is None:
                return                    # nothing open → nothing to file
            book, ch = ctx
        try:
            d.put_item(voice, book, ch, text, pieces, samples, sr)
        except Exception:  # noqa: BLE001 — the cache never breaks playback
            pass

    def synthesize(self, text: str, voice=None):
        """Return ``(wav_bytes, segs)`` — segs maps audio time onto the
        collapsed text as ``[[start_c, end_c, t_seconds], …]`` for
        sentence-level highlighting. Raises RuntimeError when not ready."""
        text = _collapse(text)[:MAX_TEXT]
        if not text:
            raise ValueError("empty text")

        tts, sr, voice = self._session(voice)

        hit = self._cache_get((voice, text))
        if hit is not None:
            return hit

        import numpy as np

        pieces = split_for_tts_seg(text)
        wavs = None
        if self.disk is not None:
            wavs = self.disk.get_item(voice, text, len(pieces))
        if wavs is None:
            wavs = [self._render_piece(part, voice, tts, sr)
                    for part, _s, _e in pieces]
            self._save_item(voice, text, pieces, wavs, sr)
        wav = _to_wav(wavs, int(sr))

        segs, t = [], 0.0
        for (_p, s, e), chunk in zip(pieces, wavs):
            segs.append([s, e, round(t, 3)])
            t += float(np.asarray(chunk).size) / sr + _GAP_SECS

        self._cache_put((voice, text), wav, segs)
        return wav, segs

    def synthesize_stream(self, text: str, voice=None):
        """Yield ``(header, wav_bytes)`` per split piece as soon as it is
        rendered — the streaming playback path.

        header = ``{i, s, e, d, sr, final}`` where ``s``/``e`` are char
        offsets in the collapsed text (for sentence highlighting) and
        ``final`` marks the last piece of the paragraph. Raises
        RuntimeError/ValueError before the first yield. A paragraph that is
        already in the disk bundle is served from it (no model call); a
        freshly rendered one is written through to the bundle once its last
        frame has been sent.
        """
        text = _collapse(text)[:MAX_TEXT]
        if not text:
            raise ValueError("empty text")

        tts, sr, voice = self._session(voice)
        pieces = split_for_tts_seg(text)
        n = len(pieces)

        cached = None
        if self.disk is not None:
            cached = self.disk.get_item(voice, text, n)
        if cached is not None:
            for idx, (_part, s, e) in enumerate(pieces):
                chunk = cached[idx]
                header = {
                    "i": idx, "s": s, "e": e,
                    "d": round(len(chunk) / sr, 3),
                    "sr": int(sr),
                    "final": idx == n - 1,
                }
                yield header, _to_wav([chunk], int(sr))
            return

        import numpy as np

        wavs = []
        for idx, (part, s, e) in enumerate(pieces):
            chunk = self._render_piece(part, voice, tts, sr)
            wavs.append(chunk)
            header = {
                "i": idx, "s": s, "e": e,
                "d": round(len(chunk) / sr, 3),
                "sr": int(sr),
                "final": idx == n - 1,
            }
            yield header, _to_wav([chunk], int(sr))

        # After the final frame the server resumes this generator to finish
        # the response — the moment to write the paragraph through to disk.
        # (A client that disconnects early raises GeneratorExit at a yield,
        # so half-heard paragraphs are never bundled.)
        self._save_item(voice, text, pieces, wavs, sr)

    # -- disk cache management (pre-render whole chapters) -----------------
    @staticmethod
    def piece_plan(text: str):
        """The pieces the streaming path will synthesize for one item text —
        exactly what playback asks for, so cache keys line up."""
        return split_for_tts_seg(_collapse(text)[:MAX_TEXT])

    def resolve_voice(self, voice):
        """``None``/unknown preset → default, mirroring ``_session``; usable
        while the model is still loading (cache keys are voice-bound)."""
        with self._state_lock:
            default = self.default_voice
            known = {v["id"] for v in self.voices}
        if not voice:
            return default
        if known and voice not in known:
            return default
        return voice

    def cache_status(self) -> dict:
        with self._job_lock:
            job = self._job
        return {
            "job": job.status() if job is not None else None,
            "disk": self.disk.stats() if self.disk is not None else None,
        }

    def start_cache(self, doc, voice, ch_from: int, chapters: int,
                    book: str = "", workers: int | None = None,
                    follow: bool = False, is_finished=None,
                    loader=None) -> dict:
        """Start the background pre-render job; returns its first status.

        The range is accepted as asked — nothing is validated up front. While
        the job runs it checks each chapter just before rendering it and, when
        that chapter has no translation yet, waits for the running translation
        job to reach it (see ``TTSCacheJob``).

        ``follow=True`` is the live pre-render started by a translation job:
        ``chapters=0`` means "to the end of the book", the engine count is
        fixed, and chapters are queued as the translator finishes them.

        ``loader(path)`` re-opens the book (``webui.reader.load_book``; this
        package must not import the web layer). A job that waits for chapters
        needs it: ``doc`` keeps the text it had when it was parsed.

        Raises RuntimeError while the model is not ready, ValueError when the
        disk cache is disabled or another job is already running.
        """
        if self.disk is None:
            raise ValueError("disk cache disabled")
        if follow and loader is None:
            raise ValueError("a follow job needs a loader to see new chapters")
        with self._job_lock:
            job = self._job
            if job is not None and job.state == "running":
                raise ValueError("a cache job is already running")
            voice = self.resolve_voice(voice)
            self._session(voice)          # RuntimeError while not ready
            job = TTSCacheJob(self, doc, voice, ch_from, chapters,
                              book=book, workers=workers, follow=follow,
                              is_finished=is_finished, loader=loader)
            self._job = job
        threading.Thread(target=job.run, name="tts-cache", daemon=True).start()
        return job.status()

    def stop_cache(self) -> dict:
        with self._job_lock:
            job = self._job
        if job is not None and job.state == "running":
            job.stop()
        return self.cache_status()

    def chapter_audio(self, doc, ch: int, voice=None, fill: int = 0):
        """One playable file for a whole cached chapter, with paragraph timing.

        The reader plays a chapter from one continuous source so the audio
        survives the screen going off; see ``pytb.tts.chapter_audio`` for the
        details and for ``fill``.
        """
        from .chapter_audio import chapter_audio as build

        return build(self, doc, ch, voice=voice, fill=fill)

    def inspect_cache(self, doc, ch: int, voice=None) -> dict:
        """Fill state of one chapter: planned pieces vs. bundled paragraphs."""
        voice = self.resolve_voice(voice)
        items = doc.chapter(ch)["items"]
        pieces = cached = chars = cached_chars = 0
        for it in items:
            if not isinstance(it, dict) or it.get("type") != "p":
                continue
            text = _collapse(it.get("text") or "")[:MAX_TEXT]
            plan = self.piece_plan(text)
            if not plan:
                continue
            size = sum(len(part) for part, _s, _e in plan)
            pieces += len(plan)
            chars += size
            if self.disk is not None and self.disk.has_item(
                    voice, text, len(plan)):
                cached += len(plan)
                cached_chars += size
        return {"ch": ch, "voice": voice, "pieces": pieces, "cached": cached,
                "chars": chars, "cached_chars": cached_chars}

    def delete_cached_chapter(self, doc, ch: int, voice=None) -> dict:
        """Remove one chapter from the disk cache (see
        ``TTSChapterCache.delete_chapter``)."""
        if self.disk is None:
            raise ValueError("disk cache disabled")
        voice = self.resolve_voice(voice)
        book = os.path.basename(getattr(doc, "path", "") or "")
        if not 1 <= int(ch) <= len(doc.chapters):
            raise ValueError(f"chapter {ch} out of range (1..{len(doc.chapters)})")
        result = self.disk.delete_chapter(book, voice, int(ch))
        result["voice"] = voice
        # Deliberately no `chapters` here: rebuilding that listing walks every
        # index file in the store (~4 s on a large cache). The panel drops the
        # row locally and refetches the list when it really needs it.
        return result

    def delete_cached_chapters(self, doc, ch_from: int, ch_to: int,
                               voice=None) -> dict:
        """Remove a chapter range from the disk cache (bulk repair).

        See :meth:`TTSChapterCache.delete_range`. Bounds are checked against
        the document so a typo cannot delete the neighbouring book's range —
        the manifest is keyed by file name, and a wrong range there would be
        silently valid.
        """
        if self.disk is None:
            raise ValueError("disk cache disabled")
        voice = self.resolve_voice(voice)
        book = os.path.basename(getattr(doc, "path", "") or "")
        total = len(doc.chapters)
        lo, hi = sorted((int(ch_from), int(ch_to)))
        if lo < 1 or hi > total:
            raise ValueError(
                f"chapter range out of bounds (1..{total})")
        result = self.disk.delete_range(book, voice, lo, hi)
        result["voice"] = voice
        return result

    def inspect_chapters(self, doc, voice=None) -> dict:
        """Return cache coverage for every chapter in a book."""
        voice = self.resolve_voice(voice)
        chapters = []
        for ch, meta in enumerate(doc.chapters, 1):
            data = self.inspect_cache(doc, ch, voice)
            chapters.append({
                "n": ch,
                "title": meta.get("title") or f"Chương {ch}",
                "pieces": data["pieces"],
                "cached": data["cached"],
                "chars": data["chars"],
                "cached_chars": data["cached_chars"],
            })
        return {"voice": voice, "chapters": chapters}

    def cached_chapters(self, doc, voice=None) -> dict:
        voice = self.resolve_voice(voice)
        book = os.path.basename(getattr(doc, "path", "") or "")
        chapters = self.disk.cached_chapters(book, voice) if self.disk else []
        return {"voice": voice, "chapters": chapters}

    def clear_cache(self) -> dict:
        if self.disk is None:
            raise ValueError("disk cache disabled")
        with self._job_lock:
            job = self._job
            if job is not None and job.state == "running":
                raise ValueError("a cache job is running")
            self.disk.clear()
            self._job = None
        return self.cache_status()

class TTSCacheJob:
    """Pre-render a chapter range into the disk cache (one MP3 + one index
    file per chapter).

    Runs on its own thread; the single instance lives on ``TTSEngine``
    (``start_cache``/``stop_cache``/``cache_status``). Synthesis goes through
    ``TTSEngine._render_piece`` — the same serialized lock as live playback —
    so a job and read-aloud coexist: playback waits at most one piece, and
    every finished paragraph lands in the bundle the moment it completes.
    Paragraphs already bundled are counted without rendering, so re-running
    a chapter is instant.
    """

    def __init__(self, engine, doc, voice, ch_from: int, chapters: int,
                 book: str = "", workers: int | None = None,
                 follow: bool = False, is_finished=None, loader=None):
        """*workers*: ``None`` = the engine default, ``0`` = auto-scale,
        ``n`` = exactly ``n`` engine instances.

        *follow* turns the job into the live pre-render of a translation job
        (see ``_run_follow``): chapters enter the work queue as the translator
        finishes them, and every engine instance pulls from one shared queue, so
        a finished chapter is never left waiting behind another engine's
        chapter. ``chapters=0`` then means "to the end of the book" and
        *is_finished* is polled to know that no chapter can arrive any more."""
        self.engine = engine
        self.doc = doc
        self.voice = voice
        # basename, for bundle naming + the panel hint
        self.book = book or os.path.basename(getattr(doc, "path", "") or "")
        self.follow = bool(follow)
        self.is_finished = is_finished
        self.loader = loader
        self.ch_from = ch_from
        if self.follow and not chapters:
            chapters = max(1, len(getattr(doc, "chapters", []) or []) - ch_from + 1)
        self.chapters = chapters
        self.state = "running"            # running | done | stopped | error
        self.error = None
        self.started = time.time()
        self.finished = None
        self._plock = threading.Lock()    # progress fields, read by requests
        self.ch_now = ch_from             # chapter being rendered now
        self._active = {}                 # slot number -> what it renders now
        self.ch_done = 0
        self.pieces_done = 0              # pieces completed in ch_now
        self.pieces_total = 0             # pieces of ch_now (exact once built)
        self.chars_done = 0
        self.chars_total = self._estimate(ch_from, ch_from + chapters)
        self.rate = 0.0                   # chars/second of real synthesis
        self._synth_t = 0.0
        self._synth_c = 0
        self._synth_wall0 = None          # first synthesis start (rate base)
        self.auto = workers == 0          # scale with the size of each chapter
        default_workers = max(1, int(getattr(engine, "prefetch_workers", 1) or 1))
        # A follow job keeps a *fixed* number of engines: it is fed chapters as
        # they are translated, so scaling per chapter would load and unload
        # instances all the time. Unset means the engine default (3 with the
        # translation job, which asks for it explicitly).
        if self.follow and not workers:
            workers = max(1, int(default_workers))
        self.max_workers = default_workers if not workers else int(workers)
        # Engine instances used in parallel. A fixed count is known up front;
        # auto starts at one and grows per chapter (see _target_workers).
        self.workers = 1 if self.auto else self.max_workers
        self._stop = threading.Event()
        # A chapter with no translation yet is waited for, not refused: the
        # translation job writes its output chapter by chapter, so it usually
        # catches up long before the pre-render arrives. Everything below is
        # tuned by tests (poll_interval) and by PYTB_TTS_WAIT otherwise.
        try:
            self.wait_timeout = max(
                30.0, float(os.environ.get("PYTB_TTS_WAIT", "900") or 900))
        except ValueError:
            self.wait_timeout = 900.0
        self.poll_interval = 5.0          # seconds between "translated yet?"
        self.waiting_chapter = None       # chapter the job is waiting on
        self.skipped_chapters = []        # untranslated chapters given up on
        self._next_ch = ch_from           # follow mode: first chapter not yet taken
        self._batch_chs = []              # follow mode: chapters in the batch
        self._frontier_hint = None        # follow mode: last seen checkpoint hint
        self._frontier_moved = time.time()

    def _estimate(self, n_from: int, n_to: int) -> int:
        """Spine char counts for ``[n_from, n_to)`` — refined with exact
        per-chapter totals as the job builds them."""
        total = 0
        for n in range(n_from, n_to):
            try:
                total += int(self.doc.chapters[n - 1].get("chars") or 0)
            except (IndexError, AttributeError, TypeError, ValueError):
                pass
        return total

    def stop(self):
        self._stop.set()

    def run(self):
        eng = self.engine
        try:
            self._prebuild_workers(eng)
            if self.follow:
                self._run_follow(eng)
                return
            for i in range(self.chapters):
                if self._stop.is_set():
                    self.state = "stopped"
                    return
                ch = self.ch_from + i
                if not self._chapter_is_ready(ch):
                    with self._plock:
                        self.waiting_chapter = ch
                    ready = self._wait_for_translation(ch)
                    with self._plock:
                        self.waiting_chapter = None
                    if not ready:
                        with self._plock:
                            self.skipped_chapters.append(ch)
                            self.ch_done += 1
                            # the bar must still reach 100% without this chapter
                            self.chars_total = max(
                                self.chars_done,
                                self.chars_total - int(
                                    self.doc.chapters[ch - 1].get("chars") or 0))
                        logging.info(
                            "TTS pre-render: chapter %d has no translation yet "
                            "— skipped", ch)
                        continue
                items = self._chapter_items(eng, ch)
                exact = sum(len(part) for _text, plan in items
                            for part, _s, _e in plan)
                rest = self._estimate(ch + 1, self.ch_from + self.chapters)
                with self._plock:
                    self.ch_now = ch
                    self.pieces_total = sum(len(plan) for _t, plan in items)
                    self.pieces_done = 0
                    self.chars_total = self.chars_done + exact + rest
                    # Auto-scaling is decided per chapter, from the work that
                    # chapter actually has left.
                    self.workers = self._target_workers(exact)
                if items and not self._render_chapter(eng, ch, items):
                    self.state = "stopped"
                    return
                with self._plock:
                    self.ch_done += 1
            self.state = "done"
        except Exception as e:  # noqa: BLE001 — the outcome must reach the UI
            self.state = "error"
            self.error = f"{type(e).__name__}: {e}"
        finally:
            self.finished = time.time()
            # A finished job must not keep the engines it built: at 1.45 GB each
            # an idle server would sit on gigabytes until it is restarted.
            released = eng.release_slots()
            if released:
                logging.info("TTS pre-render: released %d worker engine(s), "
                             "~%.1f GB returned", released, released * 2.2)

    # -- follow mode: pre-render alongside a running translation job --------
    def _run_follow(self, eng) -> None:
        """Render every chapter the translator has finished, as it finishes.

        One shared list of paragraph tasks serves all engine instances, so no
        engine waits for "its" chapter while another finished chapter is
        already available. Chapters are taken strictly in order and the scan
        stops at the first untranslated one, which is what keeps the
        pre-render behind the translation.
        """
        while not self._stop.is_set():
            tasks = self._next_batch(eng)
            batch = list(self._batch_chs)
            if batch:
                self._next_ch = batch[-1] + 1
                with self._plock:
                    self.waiting_chapter = None
                if tasks and not self._render_tasks(eng, tasks):
                    self.state = "stopped"
                    return
                with self._plock:
                    self.ch_done += len(batch)
                    self.ch_now = batch[-1]
                    self.pieces_done = self.pieces_total
                continue
            if self._next_ch > self.ch_from + self.chapters - 1:
                self.state = "done"
                return
            with self._plock:
                self.waiting_chapter = self._next_ch
            if self._frontier_gave_up(self._next_ch):
                self._skip_chapter(self._next_ch)
                self._next_ch += 1
                continue
            self._stop.wait(self.poll_interval)
        self.state = "stopped"

    def _next_batch(self, eng) -> list:
        """Paragraph tasks of the next already-translated chapters.

        Whole chapters are taken in order; an empty result means the next
        chapter is not translated yet (or the range is exhausted). Chapters
        whose paragraphs are all bundled cost nothing and are reported in
        ``_batch_chs`` so the caller can count them as done.
        """
        voice = self.voice
        ch_to = self.ch_from + self.chapters - 1
        tasks, cover, chars = [], [], 0
        ch = self._next_ch
        while ch <= ch_to and chars < _AUTO_CHARS_FOR_THREE:
            if not self._chapter_known(ch):
                break
            if not self._chapter_is_ready(ch):
                break
            pending = []
            for text, plan in self._chapter_items(eng, ch):
                size = sum(len(part) for part, _s, _e in plan)
                # refresh=False: as in the range job, a pre-render misses on
                # every new paragraph and a full index walk per paragraph
                # would dominate its runtime.
                if (eng.disk is not None
                        and eng.disk.has_item(voice, text, len(plan),
                                              refresh=False)):
                    with self._plock:
                        self.chars_done += size
                    continue
                pending.append((text, plan))
                chars += size
            cover.append(ch)
            tasks.extend((ch, text, plan) for text, plan in pending)
            ch += 1
        self._batch_chs = cover
        if tasks:
            with self._plock:
                self.pieces_total = sum(len(plan) for _c, _t, plan in tasks)
                self.pieces_done = 0
                self.ch_now = cover[0]
                self.chars_total = max(self.chars_total,
                                       self.chars_done + chars)
        return tasks

    def _chapter_known(self, ch) -> bool:
        """True when the spine has chapter ``ch`` (re-reads a regrown book)."""
        try:
            if ch <= len(self.doc.chapters):
                return True
        except (AttributeError, TypeError):
            return False
        self._reload_doc()
        try:
            return ch <= len(self.doc.chapters)
        except (AttributeError, TypeError):
            return False

    def _chapter_items(self, eng, ch) -> list:
        """``(text, piece plan)`` of every renderable paragraph of a chapter."""
        items = []
        try:
            raw = self.doc.chapter(ch)["items"]
        except (KeyError, IndexError, TypeError, ValueError):
            return items
        for it in raw:
            if not isinstance(it, dict) or it.get("type") != "p":
                continue
            text = _collapse(it.get("text") or "")[:MAX_TEXT]
            plan = eng.piece_plan(text)
            if plan:
                items.append((text, plan))
        return items

    def _frontier_gave_up(self, ch) -> bool:
        """True when chapter ``ch`` can never be translated any more.

        In follow mode the translation job is this process's own run, so its
        "finished" flag is authoritative; without one the checkpoint decides (no
        job ever wrote the book, or the finished job left this chapter out). A
        chapter for which nothing moves for ``wait_timeout`` s is given up too.
        """
        # Read the flag first: the last chapter may land right before it is set.
        over = self.is_finished is not None and self.is_finished()
        self._reload_doc()
        if self._chapter_is_ready(ch):
            return False
        info = checkpoint_info(getattr(self.doc, "path", ""))
        now = time.time()
        hint = None if info is None else info["done_ranges"]
        if hint != self._frontier_hint:
            self._frontier_hint, self._frontier_moved = hint, now
        if over or (self.is_finished is None and self._no_checkpoint()):
            return True
        if info and info["completed"] and not chapter_done(info, ch):
            return True
        return now - self._frontier_moved > self.wait_timeout

    def _no_checkpoint(self) -> bool:
        # The file, not a failed read: Windows refuses one during a swap.
        return not os.path.exists(f"{getattr(self.doc, 'path', '')}.checkpoint.json")

    def _skip_chapter(self, ch) -> None:
        """Count an unreachable chapter as done and shrink the estimate."""
        size = 0
        try:
            size = int(self.doc.chapters[ch - 1].get("chars") or 0)
        except (IndexError, AttributeError, TypeError, ValueError):
            pass
        with self._plock:
            self.skipped_chapters.append(ch)
            self.ch_done += 1
            self.chars_total = max(self.chars_done, self.chars_total - size)
        logging.info("TTS pre-render: chapter %d has no translation yet "
                     "— skipped", ch)

    def _chapter_is_ready(self, ch) -> bool:
        """True when ``ch`` is translated and ``self.doc`` holds that text.

        Follow mode trusts the checkpoint alone: judging by the text calls every
        chapter of an English source "translated". The re-open comes after the
        check, because the book is written before the checkpoint; a parse from
        before that would voice the source text.
        """
        if self.follow and not chapter_done(
                checkpoint_info(getattr(self.doc, "path", "")), ch):
            return False
        ready = getattr(self.doc, "chapter_ready", None)
        try:                                  # test doubles have no check
            done = ready is None or bool(ready(ch))
        except Exception:  # noqa: BLE001 — an unreadable chapter is not ready
            return False
        return done and self._reload_doc()

    def _reload_doc(self) -> bool:
        """Re-open the book (cheap: ``load_book`` caches by path + mtime).

        False when it cannot be read right now, e.g. in the middle of a swap.
        Without a loader the caller's ``doc`` is all there is.
        """
        path = getattr(self.doc, "path", "")
        if self.loader is None or not path:
            return True
        try:
            self.doc = self.loader(path) or self.doc
        except Exception:  # noqa: BLE001 — a bad file is retried on the next poll
            return False
        return True

    def _wait_for_translation(self, ch) -> bool:
        """Poll until chapter ``ch`` has a translation; False when it won't.

        Watches the checkpoint rather than a wall-clock deadline: as long as
        the chapter count keeps moving the job keeps waiting (a translation of
        a big chapter takes minutes). It gives up when the chapter cannot
        arrive any more — no checkpoint at all, the finished job never covered
        this chapter, or nothing has changed for ``wait_timeout`` seconds.
        """
        if self.loader is None:
            logging.warning("TTS pre-render: no loader, so chapter %d can only be "
                            "seen if the open book object changes", ch)
        last_hint, last_change = None, time.time()
        while not self._stop.is_set():
            self._reload_doc()
            if self._chapter_is_ready(ch):
                return True
            info = checkpoint_info(getattr(self.doc, "path", ""))
            now = time.time()
            if self._no_checkpoint():
                return False                  # no job ever wrote this book
            hint = info and info["done_ranges"]
            if hint != last_hint:
                last_hint, last_change = hint, now
            elif now - last_change > self.wait_timeout:
                logging.info(
                    "TTS pre-render: chapter %d still untranslated after %d s "
                    "without progress — skipped", ch, int(self.wait_timeout))
                return False
            if info and info["completed"] and not chapter_done(info, ch):
                return False                  # the job ended and never got here
            time.sleep(self.poll_interval)
        return False

    def _prebuild_workers(self, eng) -> None:
        """Load the extra engine instances while chapter 1 renders.

        Otherwise the first chapter that qualifies would stall for the ~9 s
        load with nothing running.
        """
        if self.max_workers <= 1:
            return
        span = self._estimate(self.ch_from, self.ch_from + self.chapters)
        if span < _PARALLEL_MIN_CHARS:
            return

        def build():
            try:
                eng.synth_slots(self.max_workers, self.voice)
            except Exception:  # noqa: BLE001 — the job falls back to one engine
                pass

        threading.Thread(target=build, name="tts-preload", daemon=True).start()

    def _target_workers(self, chapter_chars: int) -> int:
        """How many engines this chapter is worth.

        A fixed ``workers`` value is honoured as asked. Auto picks from the
        measured curve (i5-12400: 1 engine 39 chars/s, 2 → 57, 3 → 63):
        a short chapter stays on one engine rather than pay the ~9 s load, a
        medium one uses two, and only a long chapter gets the third.
        """
        if self.max_workers <= 1:
            return 1
        if not self.auto:
            return self.max_workers
        if chapter_chars < _PARALLEL_MIN_CHARS:
            return 1
        by_cpu = max(1, (os.cpu_count() or 4) // 4 + 1)
        target = 2
        if chapter_chars >= _AUTO_CHARS_FOR_THREE:
            target = 3
        return max(1, min(self.max_workers, _AUTO_WORKERS_CAP, by_cpu, target))

    def _render_chapter(self, eng, ch, items) -> bool:
        """Render one chapter's paragraphs; False when a stop was requested.

        Everything already bundled is counted and skipped. When the chapter has
        enough pending work, paragraphs are spread over several engine
        instances (see ``TTSEngine.synth_slots``) — a single ONNX session leaves
        half the cores idle no matter how many threads it gets.
        """
        voice = self.voice
        todo = []
        for text, plan in items:
            # refresh=False: a pre-render misses on every new paragraph, and
            # re-scanning the whole 18 GB index for each one stalled the job
            # for seconds per paragraph (the panel waited on the same lock).
            if (eng.disk is not None
                    and eng.disk.has_item(voice, text, len(plan), refresh=False)):
                with self._plock:
                    self.pieces_done += len(plan)
                    self.chars_done += sum(len(part)
                                           for part, _s, _e in plan)
                continue
            todo.append((text, plan))
        if not todo:
            return True
        return self._render_tasks(eng, [(ch, text, plan) for text, plan in todo])

    def _render_tasks(self, eng, tasks) -> bool:
        """Render ``(chapter, text, plan)`` tasks over the engine instances.

        The tasks come from one chapter in the range job and from several in
        follow mode; either way a fixed pool of slots pulls from one queue, so
        a slow paragraph never leaves another engine idle.
        """
        voice = self.voice
        if not tasks:
            return True
        pending_chars = sum(len(part) for _ch, _text, plan in tasks
                            for part, _s, _e in plan)
        slots = None
        if pending_chars >= _PARALLEL_MIN_CHARS:
            try:
                slots = eng.synth_slots(self.workers, voice)
            except RuntimeError:
                slots = None
            if slots is not None and len(slots) < 2:
                slots = None
        if slots is None:
            slot = eng.synth_slots(1, voice)[0]
            for piece_no, (ch, text, plan) in enumerate(tasks, 1):
                if not self._render_paragraph(eng, slot, voice, text, plan, ch,
                                              slot_no=1, piece=piece_no,
                                              pieces=len(tasks)):
                    return False
            return True

        slot_no = {id(slot): index + 1 for index, slot in enumerate(slots)}
        free = queue.Queue()
        for slot in slots:
            free.put(slot)

        def render(piece_no, ch, text, plan):
            slot = free.get()
            try:
                return self._render_paragraph(
                    eng, slot, voice, text, plan, ch,
                    slot_no=slot_no[id(slot)], piece=piece_no,
                    pieces=len(tasks),
                )
            finally:
                free.put(slot)

        with concurrent.futures.ThreadPoolExecutor(
                max_workers=len(slots), thread_name_prefix="tts-render") as pool:
            futures = [pool.submit(render, piece_no, ch, text, plan)
                       for piece_no, (ch, text, plan) in enumerate(tasks, 1)]
            for future in futures:
                if not future.result():
                    return False
        return True

    def _set_active(self, slot_no: int, ch, piece=None, pieces=None,
                    chars: int = 0) -> None:
        """Publish what one engine instance is rendering right now.

        The panel names the chapter *and* the paragraph per engine, so two
        engines rendering the same chapter are distinguishable.
        """
        with self._plock:
            if piece is None:
                self._active.pop(slot_no, None)
                return
            self._active[slot_no] = {
                "slot": slot_no,
                "ch": ch,
                "piece": piece,
                "pieces": pieces or 0,
                "chars": chars,
            }

    def _render_paragraph(self, eng, slot, voice, text, plan, ch,
                          slot_no: int = 1, piece: int = 0,
                          pieces: int = 0) -> bool:
        """Synthesize + bundle one paragraph; False when a stop was requested."""
        if self._stop.is_set():
            return False
        chars = sum(len(part) for part, _s, _e in plan)
        self._set_active(slot_no, ch, piece, pieces, chars)
        try:
            return self._render_paragraph_body(eng, slot, voice, text, plan, ch)
        finally:
            self._set_active(slot_no, ch)

    def _render_paragraph_body(self, eng, slot, voice, text, plan, ch) -> bool:
        """Synthesize, bundle and account for one paragraph."""
        started = time.time()
        wavs = []
        for part, _s, _e in plan:
            if self._stop.is_set():
                return False
            wavs.append(eng._render_piece(part, voice, slot.tts, slot.sr,
                                          lock=slot.lock))
            with self._plock:
                self.pieces_done += 1
                self.chars_done += len(part)
        eng._save_item(voice, text, plan, wavs, slot.sr,
                       book=self.book, ch=ch)
        self._note_synth(sum(len(part) for part, _s, _e in plan),
                         time.time() - started)
        return True

    def _note_synth(self, chars: int, seconds: float) -> None:
        """Track throughput in chars per wall-clock second.

        With several engines the sum of per-piece timings would double-count
        overlapping work, so the rate is measured against the wall clock since
        the first synthesis started.
        """
        with self._plock:
            now = time.time()
            if self._synth_wall0 is None:
                self._synth_wall0 = now - max(seconds, 0.0)
            self._synth_c += chars
            self._synth_t = max(now - self._synth_wall0, 1e-6)
            self.rate = self._synth_c / self._synth_t

    def status(self) -> dict:
        with self._plock:
            eta = None
            if self.state == "running" and self.rate > 0:
                eta = int(max(0, self.chars_total - self.chars_done) / self.rate)
            return {
                "state": self.state,
                "error": self.error,
                "book": self.book,
                "ch_from": self.ch_from,
                "chapters": self.chapters,
                "ch_now": self.ch_now,
                "ch_done": self.ch_done,
                "pieces_done": self.pieces_done,
                "pieces_total": self.pieces_total,
                "chars_done": self.chars_done,
                "chars_total": self.chars_total,
                "workers": self.workers,
                "auto_workers": self.auto,
                "max_workers": self.max_workers,
                "active": [self._active[key] for key in sorted(self._active)],
                "waiting_chapter": self.waiting_chapter,
                "skipped_chapters": list(self.skipped_chapters),
                "eta": eta,
                "elapsed": int((self.finished or time.time()) - self.started),
            }

ENGINE = TTSEngine()
