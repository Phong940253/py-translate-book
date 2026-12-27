"""Shared translation orchestration used by both the CLI (main.py) and the
web UI (webui/). It owns the per-chapter loop, checkpoint/resume handling,
illustration injection, Discord notification and statistics collection.

Keeping this logic in one place means the CLI and the web interface behave
identically (same resume semantics, same output) and we avoid duplicating the
tricky checkpoint/restore code.
"""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime
from typing import Callable, Optional

from ebooklib import epub

from .checkpoint import done_ranges, merge_ranges
from .translator import Translator, _TranslationStopped
from .html_utils import detect_split_tag
from .segmenter import (
    DEFAULT_SEGMENT_MAX_CHARS,
    DEFAULT_SEGMENT_MAX_SEGMENTS,
)
from .epub_utils import (
    iter_chapters,
    load_soup,
    normalize_names_in_book,
    normalize_names_in_html,
    replace_with_retry,
    save_epub,
)
from .discord_notifier import DiscordNotifier
from .illustration import IllustrationManager

#: Attempts at opening the existing output (a scanner or reader lets go fast).
OUTPUT_READ_TRIES = 4

# ---------------------------------------------------------------------------
# Config / checkpoint helpers
# ---------------------------------------------------------------------------


def read_config(path: str) -> dict:
    import yaml

    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _default_checkpoint_file(output_path: str) -> str:
    return f"{output_path}.checkpoint.json"


def _load_checkpoint(checkpoint_path: str) -> dict:
    if not os.path.exists(checkpoint_path):
        return {}

    try:
        with open(checkpoint_path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception as exc:  # noqa: BLE001
        logging.warning("Failed to read checkpoint file %s: %s", checkpoint_path, exc)
        return {}


def _save_checkpoint(checkpoint_path: str, checkpoint_data: dict) -> None:
    temp_path = f"{checkpoint_path}.tmp"
    with open(temp_path, "w", encoding="utf-8") as f:
        json.dump(checkpoint_data, f, ensure_ascii=True, indent=2)
    # Same Windows lock as the EPUB swap: the file is small and rewritten every
    # chapter, and a scanner or a UI read holding it for 200 ms used to stop the
    # job. A permanent lock still raises, naming the file.
    try:
        replace_with_retry(temp_path, checkpoint_path)
    except OSError:
        try:
            os.remove(temp_path)
        except OSError:
            pass
        raise


def _read_output_book(output_path: str):
    """The existing output EPUB, or an error that stops the job.

    Continuing without it would save the source text over chapters that are
    already translated, so a lock is waited out and anything else is reported.
    """
    delay = 0.2
    for attempt in range(1, OUTPUT_READ_TRIES + 1):
        try:
            return epub.read_epub(output_path)
        except Exception as exc:  # noqa: BLE001
            if attempt == OUTPUT_READ_TRIES:
                raise RuntimeError(
                    f"cannot read the existing output EPUB {output_path}: {exc}. "
                    "It may hold translated chapters, so it was not overwritten. "
                    "Close the app that has it open, or move the file away, and "
                    "run the job again."
                ) from exc
            time.sleep(delay)
            delay *= 2


def _same_book(input_book, output_book) -> bool:
    """Was this output made from this input?

    Asked when no checkpoint vouches for the pair: copying chapters out of an
    unrelated EPUB would mix two books. ``save_epub`` keeps the source's
    metadata and file names, so both must agree.
    """

    def _meta(book, field):
        entries = book.metadata.get(epub.NAMESPACES["DC"], {}).get(field, [])
        return [value for value, _ in entries]

    names = [
        [getattr(item, "file_name", None) for item in iter_chapters(book)]
        for book in (input_book, output_book)
    ]
    common = min(len(names[0]), len(names[1]))
    if not common or names[0][:common] != names[1][:common]:
        return False
    return any(
        _meta(input_book, field) and _meta(input_book, field) == _meta(output_book, field)
        for field in ("identifier", "title")
    )


def _restore_existing_output_content(
    input_book,
    output_path: str,
    translate_from: Optional[int] = None,
    translate_to: Optional[int] = None,
    pending: Optional[list[int]] = None,
    output_book=None,
) -> None:
    """Copy chapter documents from the existing output EPUB into ``input_book``.

    ``pending`` (1-based numbers), or ``translate_from``/``translate_to``
    (1-based, inclusive), mark the chapters this run is about to translate:
    those keep the ORIGINAL text of the input epub, every other chapter
    (already finished, or outside the selected range) is taken from the output
    file so a later ``save_epub`` does not wipe it.

    The output copy of a chapter that still has to be done can be interrupted,
    over-limit or simply bad — translating from it would feed the model an
    already-translated text, so the diff pane shows the book compared with
    itself and the untranslated/echo guard retries forever.
    """
    if output_book is None:
        if not os.path.exists(output_path):
            return
        output_book = _read_output_book(output_path)

    input_chapters = list(iter_chapters(input_book))
    output_chapters = list(iter_chapters(output_book))

    if pending is None:
        # No bounds given at all → nothing is pending, so restore everything.
        if translate_from is None and translate_to is None:
            pending = []
        else:
            pending = range(
                translate_from or 1, (translate_to or len(input_chapters)) + 1
            )
    keep = set(pending)

    restored = 0
    for number, (input_item, output_item) in enumerate(
        zip(input_chapters, output_chapters), start=1
    ):
        if number in keep:
            continue  # still to translate → keep the source text
        input_item.content = output_item.content
        restored += 1

    logging.info(
        "Restored %s chapter documents from existing output EPUB "
        "(%s chapters left to translate)",
        restored,
        len(keep),
    )


def _checkpoint_ranges(data: dict) -> list[list[int]]:
    """Finished chapters of a raw checkpoint, as ``[first, last]`` pairs.

    ``last_completed_chapter`` is the field people lower by hand to have the
    end of a book translated again, so ranges beyond it no longer count.
    """
    try:
        last = int(data.get("last_completed_chapter") or 0)
    except (TypeError, ValueError):
        return []
    return merge_ranges([[a, min(b, last)] for a, b in done_ranges(data)])


def _without_range(ranges: list[list[int]], start: int, end: int) -> list[list[int]]:
    """``ranges`` minus the chapters ``start``-``end``."""
    kept = []
    for first, last in ranges:
        kept.append([first, min(last, start - 1)])
        kept.append([max(first, end + 1), last])
    return merge_ranges(kept)


class _Progress:
    """The finished chapters of a run and the checkpoint file they go to."""

    def __init__(self, path: str, base: dict, done: list[list[int]]):
        self.path = path
        self.base = base
        self.done = done

    def save(self, **extra) -> None:
        """Write the checkpoint. The high-water mark stays for old readers."""
        _save_checkpoint(
            self.path,
            {
                **self.base,
                "last_completed_chapter": self.done[-1][1] if self.done else 0,
                "done_ranges": self.done,
                **extra,
                "updated_at": datetime.now().isoformat(timespec="seconds"),
            },
        )

    def mark(self, chapter: int) -> None:
        """Record one more finished chapter."""
        self.done = merge_ranges([*self.done, [chapter, chapter]])
        self.save()

    def forget_redone(self) -> None:
        """Before redoing chapters on request: stop calling them finished, so
        an interrupted run resumes with them instead of skipping them."""
        if self.done:
            self.save()
        elif os.path.exists(self.path):
            os.remove(self.path)


def _plan_chapters(
    book,
    output: str,
    checkpoint_data: dict,
    signature: dict,
    start: int,
    end: int,
    redo: bool,
) -> tuple[list[int], list[list[int]]]:
    """``(chapters to translate, ranges already finished)`` for this run.

    Every chapter that is not going to be translated is loaded from the
    existing output into ``book``: the save writes the whole book, so whatever
    is not loaded here comes back in the source language. ``redo`` translates
    the whole requested range again; chapters outside it are kept either way.
    """
    done = _checkpoint_ranges(checkpoint_data)
    # Name the field that differs: "signature mismatch" alone is not actionable.
    changed = [
        f"{key}: {checkpoint_data.get(key)!r} -> {value!r}"
        for key, value in signature.items()
        if checkpoint_data.get(key) != value
    ]
    if checkpoint_data and changed and not redo:
        logging.warning(
            "Checkpoint signature mismatch (%s): chapters %s-%s will be "
            "translated again, the other chapters in the output EPUB are kept.",
            ", ".join(changed), start, end,
        )
    if redo or changed:
        inside, done = [], _without_range(done, start, end)
    else:
        inside = done

    if not os.path.exists(output):
        if done:
            logging.warning(
                "The checkpoint lists finished chapters but %s is gone: "
                "translating chapters %s-%s from the source.", output, start, end,
            )
        return list(range(start, end + 1)), []

    pending = [
        number
        for number in range(start, end + 1)
        if not any(first <= number <= last for first, last in inside)
    ]
    if len(pending) == len(list(iter_chapters(book))):
        return pending, []                  # the whole book: nothing to keep
    output_book = _read_output_book(output)
    vouched = all(checkpoint_data.get(k) == signature[k] for k in ("input", "output"))
    if not vouched and not _same_book(book, output_book):
        logging.warning(
            "%s holds a different book: its content will be replaced", output
        )
        return pending, []
    _restore_existing_output_content(
        book, output, pending=pending, output_book=output_book
    )
    return pending, done


# ---------------------------------------------------------------------------
# Engine factory
# ---------------------------------------------------------------------------


def build_engine(
    engine_name: str,
    config: dict,
    *,
    from_lang: str = "EN",
    to_lang: str = "VI",
    description: Optional[str] = None,
    custom_prompt: Optional[str] = None,
    model: Optional[str] = None,
):
    """Construct a TranslationEngine from config (mirrors the CLI factory)."""
    from .engines.openai_engine import OpenAIEngine
    from .engines.gemini_engine import GeminiEngine
    from .engines.webai_engine import WebAIEngine

    translation_cfg = config.get("translation", {}) if isinstance(config, dict) else {}
    common_custom_prompt = translation_cfg.get("custom_prompt")
    engine_key_cfg = config.get(engine_name, {}) if isinstance(config, dict) else {}
    engine_custom_prompt = engine_key_cfg.get("custom_prompt") if isinstance(engine_key_cfg, dict) else None
    effective_prompt = custom_prompt or engine_custom_prompt or common_custom_prompt

    if engine_name == "openai":
        api_key = engine_key_cfg.get("api_key") if isinstance(engine_key_cfg, dict) else None
        if not api_key:
            raise ValueError(
                "openai.api_key is required — nhập key tại web UI → API Keys"
            )
        return OpenAIEngine(
            api_key=api_key,
            model=model or engine_key_cfg.get("model"),
            from_lang=from_lang,
            to_lang=to_lang,
            description=description,
            custom_prompt=effective_prompt,
        )
    if engine_name == "gemini":
        api_key = engine_key_cfg.get("api_key") if isinstance(engine_key_cfg, dict) else None
        if not api_key:
            raise ValueError(
                "gemini.api_key is required — nhập key tại web UI → API Keys"
            )
        return GeminiEngine(
            api_key=api_key,
            model=model or engine_key_cfg.get("model"),
            analysis_model=engine_key_cfg.get("analysis_model"),
            from_lang=from_lang,
            to_lang=to_lang,
            description=description,
            custom_prompt=effective_prompt,
        )
    if engine_name == "webai":
        if not isinstance(engine_key_cfg, dict) or not engine_key_cfg.get("base_url"):
            # A config saved without the `webai:` block still "works" (the
            # defaults below), which is why a clobbered config looked like a
            # dead endpoint: say it out loud in the job log.
            logging.getLogger(__name__).warning(
                "webai: no `webai:` section in the config — using "
                "http://localhost:6969 with chat_mode off. Add the section "
                "(see config.example.yaml) if this is not what you want."
            )
        return WebAIEngine(
            base_url=engine_key_cfg.get("base_url", "http://localhost:6969"),
            endpoint=engine_key_cfg.get("endpoint", "/v1/chat/completions"),
            model=model or engine_key_cfg.get("model", "gemini-flash"),
            api_key=engine_key_cfg.get("api_key"),
            timeout_seconds=engine_key_cfg.get("timeout_seconds", 240),
            chat_mode=engine_key_cfg.get("chat_mode", False),
            chat_start_endpoint=engine_key_cfg.get("chat_start_endpoint", "/gemini"),
            chat_continue_endpoint=engine_key_cfg.get("chat_continue_endpoint", "/gemini-chat"),
            chat_reset_every_chunks=engine_key_cfg.get("chat_reset_every_chunks", 30),
            from_lang=from_lang,
            to_lang=to_lang,
            description=description,
            custom_prompt=effective_prompt,
        )

    # Dynamic OpenAI-compatible providers (Groq, DeepSeek, OpenRouter, Ollama, ...)
    # defined purely by a `type: openai_compatible` section in config.yaml.
    if isinstance(engine_key_cfg, dict) and engine_key_cfg.get("type") == "openai_compatible":
        from .engines.compatible import OpenAICompatibleEngine

        base_url = engine_key_cfg.get("base_url")
        if not base_url:
            raise ValueError(
                f"{engine_name}.base_url is required (type: openai_compatible) — "
                "nhập tại web UI → API Keys"
            )
        return OpenAICompatibleEngine(
            base_url=base_url,
            model=model or engine_key_cfg.get("model"),
            api_key=engine_key_cfg.get("api_key"),
            timeout_seconds=engine_key_cfg.get("timeout_seconds", 180),
            from_lang=from_lang,
            to_lang=to_lang,
            description=description,
            custom_prompt=effective_prompt,
        )

    raise ValueError(
        f"Unsupported engine: {engine_name}. Supported: openai, gemini, webai "
        "+ mọi provider 'type: openai_compatible' trong config.yaml — "
        "nhập key tại web UI → API Keys."
    )


def list_supported_engines(config: dict) -> list[str]:
    """All usable engine names: built-ins plus every OpenAI-compatible provider
    declared in config (section with ``type: openai_compatible``)."""
    names = ["openai", "gemini", "webai"]
    if isinstance(config, dict):
        for key, value in config.items():
            if isinstance(value, dict) and value.get("type") == "openai_compatible":
                if key not in names:
                    names.append(key)
    return names


def list_engine_models(config: dict, engine_name: str) -> list[str]:
    """Model suggestions for a provider (dedup), for the web UI dropdown.

    Priority: ``models:`` list from config → single ``model:`` → built-in
    defaults for openai/gemini so the dropdown is never empty.
    """
    cfg = config.get(engine_name) if isinstance(config, dict) else None
    models = cfg.get("models") if isinstance(cfg, dict) else None
    if isinstance(models, list) and models:
        seen: set[str] = set()
        out: list[str] = []
        for m in models:
            if m and str(m) not in seen:
                seen.add(str(m))
                out.append(str(m))
        return out
    if isinstance(cfg, dict) and cfg.get("model"):
        return [str(cfg["model"])]
    if engine_name == "openai":
        from .engines.openai_engine import DEFAULT_MODEL

        return [DEFAULT_MODEL]
    if engine_name == "gemini":
        return ["gemini-flash-lite"]
    return []


# ---------------------------------------------------------------------------
# Progress callback contract
# ---------------------------------------------------------------------------
#
# progress_cb(event_type: str, data: dict) -> None
#   event types: "job_started", "chapter_start", "chapter_done",
#                "job_done", "error", "log"
# Default: None (no callbacks).


def _noop_cb(event_type: str, data: dict) -> None:  # pragma: no cover - placeholder
    return None


# ---------------------------------------------------------------------------
# Core run
# ---------------------------------------------------------------------------


def run_translation(
    config: dict,
    *,
    input: str,
    output: str,
    engine: str,
    engine_obj: Optional[object] = None,
    from_chapter: Optional[int] = None,
    to_chapter: Optional[int] = None,
    from_lang: str = "EN",
    to_lang: str = "VI",
    description: Optional[str] = None,
    custom_prompt: Optional[str] = None,
    model: Optional[str] = None,
    openai_batch: bool = False,
    reset_checkpoint: bool = False,
    disable_resume: bool = False,
    checkpoint_file: Optional[str] = None,
    progress_cb: Optional[Callable[[str, dict], None]] = None,
    should_stop: Optional[Callable[[], bool]] = None,
    sleep_pc_after_done: bool = False,
    global_rules_path: Optional[str] = None,
    segment_max_chars: Optional[int] = None,
    segment_max_segments: Optional[int] = None,
) -> dict:
    """Run a full translation job. Returns the Translator stats dict.

    Behavior mirrors the original CLI loop (checkpoint/resume, illustration,
    Discord). ``progress_cb`` receives live events for UIs.
    """
    import platform
    import subprocess

    cb = progress_cb or _noop_cb
    started_at = datetime.now()

    consistency_config = (
        config.get("translation", {}).get("consistency", {})
        if isinstance(config, dict)
        else {}
    )
    fallback_max_chunk_size = (
        config.get("translation", {}).get("fallback_max_chunk_size", 3500)
        if isinstance(config, dict)
        else 3500
    )
    paragraph_completeness_ratio = (
        config.get("translation", {}).get("paragraph_completeness_ratio", 0.90)
        if isinstance(config, dict)
        else 0.90
    )
    # Share of a translated segment that may still be Chinese before the
    # segment is rejected and retried.
    max_cjk_ratio = (
        config.get("translation", {}).get("max_cjk_ratio", 0.20)
        if isinstance(config, dict)
        else 0.20
    )
    max_tries = (
        config.get("translation", {}).get("max_tries", 0)
        if isinstance(config, dict)
        else 0
    )
    # Segment mode: the model translates numbered text segments (JSON) and the
    # chapter HTML is rebuilt by substitution — it never sees raw markup.
    segment_config = (
        config.get("translation", {}).get("segment_translation", {})
        if isinstance(config, dict)
        else {}
    )
    if not isinstance(segment_config, dict):
        segment_config = {}
    segment_enabled = bool(segment_config.get("enabled", True))
    # Per-job overrides from the web UI job form win over config.yaml.
    segment_max_chars = (
        segment_max_chars
        or segment_config.get("max_chars")
        or DEFAULT_SEGMENT_MAX_CHARS
    )
    segment_max_segments = int(
        segment_max_segments
        or segment_config.get("max_segments")
        or DEFAULT_SEGMENT_MAX_SEGMENTS
    )
    illustration_config = (
        config.get("translation", {}).get("illustration", {})
        if isinstance(config, dict)
        else {}
    )
    if isinstance(config, dict) and isinstance(illustration_config, dict):
        webai_cfg = config.get("webai", {}) or {}
        if "webai_base_url" not in illustration_config:
            illustration_config["webai_base_url"] = webai_cfg.get("base_url", "")
        if "webai_api_key" not in illustration_config:
            illustration_config["webai_api_key"] = webai_cfg.get("api_key", "")
        if "webai_image_endpoint" not in illustration_config:
            illustration_config["webai_image_endpoint"] = webai_cfg.get(
                "image_endpoint", "/v1/images/generations"
            )
    discord_config = config.get("discord", {}) if isinstance(config, dict) else {}

    book = epub.read_epub(input)
    chapters = list(iter_chapters(book))
    total_chapters = len(chapters)

    start = from_chapter if from_chapter is not None else 1
    end = to_chapter if to_chapter is not None else total_chapters

    if start < 1:
        raise ValueError("--from-chapter must be >= 1")
    if end < 1:
        raise ValueError("--to-chapter must be >= 1")
    if start > end:
        raise ValueError("--from-chapter must be <= --to-chapter")
    if end > total_chapters:
        raise ValueError(f"--to-chapter exceeds total chapters ({total_chapters})")

    logging.info("Translating chapters %s-%s of %s total chapters", start, end, total_chapters)

    _checkpoint_file = checkpoint_file or _default_checkpoint_file(output)
    # Both options mean "translate this range again even if it is done".
    redo = reset_checkpoint or disable_resume
    checkpoint_data = _load_checkpoint(_checkpoint_file)
    # What makes a checkpoint usable *for this job*. The model is deliberately
    # not in here: switching model is a decision about the rest of the book, not
    # a different job, and treating it as one threw away a checkpoint of 345
    # finished chapters. The model is still recorded so the log and the
    # checkpoint say which one wrote which part.
    checkpoint_signature = {
        "input": os.path.abspath(input),
        "output": os.path.abspath(output),
        "engine": engine,
        "from_lang": from_lang,
        "to_lang": to_lang,
    }
    pending, finished = _plan_chapters(
        book, output, checkpoint_data, checkpoint_signature, start, end, redo
    )
    effective_start = pending[0] if pending else end + 1
    progress = _Progress(
        _checkpoint_file,
        {
            **checkpoint_signature,
            "model": model or checkpoint_data.get("model"),
            "from_chapter": start,
            "to_chapter": end,
        },
        finished,
    )

    if pending and model is not None and checkpoint_data.get("model") not in (None, model):
        logging.info(
            "Continuing at chapter %s with a different model (%s -> %s): the chapters "
            "already translated keep the model that wrote them.",
            effective_start,
            checkpoint_data.get("model"),
            model,
        )
    if not pending:
        # The checkpoint is left alone: there is nothing to add to it.
        logging.info(
            "Nothing to translate: chapters %s-%s are already done. "
            "Pass reset_checkpoint to redo them.",
            start,
            end,
        )
    elif len(pending) < end - start + 1:
        logging.info(
            "Resuming from chapter %s, %s chapters to go (checkpoint file: %s)",
            effective_start,
            len(pending),
            _checkpoint_file,
        )
        print(f"Resume enabled: skip to chapter {effective_start}/{total_chapters}")

    selected_chapters = [chapters[number - 1] for number in pending]

    preview_soup = load_soup(selected_chapters[0]) if selected_chapters else None
    split_tag = detect_split_tag(preview_soup) if preview_soup is not None else "<br>"
    logging.info("Auto-detected split_tag: %s", split_tag)

    engine_obj = engine_obj or build_engine(
        engine,
        config,
        from_lang=from_lang,
        to_lang=to_lang,
        description=description,
        custom_prompt=custom_prompt,
        model=model,
    )

    # Determine global rules path: store next to the output EPUB
    if not global_rules_path:
        global_rules_path = os.path.splitext(output)[0] + ".rules.json"

    translator = Translator(
        engine_obj,
        split_tag=split_tag,
        illustration_manager=IllustrationManager(book=book, config=illustration_config),
        consistency_config=consistency_config,
        fallback_max_chunk_size=fallback_max_chunk_size,
        max_tries=max_tries,
        paragraph_completeness_ratio=paragraph_completeness_ratio,
        max_cjk_ratio=max_cjk_ratio,
        global_rules_path=global_rules_path,
        segment_mode=segment_enabled,
        segment_max_chars=segment_max_chars,
        segment_max_segments=segment_max_segments,
    )

    _base_cb = cb

    def cb_with_stats(event, data):
        snap = translator.get_stats()
        _base_cb(event, {**data, "stats": snap})

    cb = cb_with_stats

    def _name_map() -> dict:
        """Current surface -> canonical spelling map.  Rebuilt per chapter so
        glossary entries learned from a chapter's analysis apply from the
        next chapter onwards."""
        manager = getattr(translator, "global_rules", None)
        return manager.mapping() if manager else {}

    def _store(chapter_number: int, item, translated: str) -> None:
        """Write one finished chapter to the book, then to the checkpoint."""
        translated, fixed_names = normalize_names_in_html(translated, _name_map())
        if fixed_names:
            logging.info(
                "Chapter %s: normalized %d name occurrences",
                chapter_number, fixed_names,
            )
        item.content = translated.encode("utf-8")
        save_epub(book, output, source_path=input)
        progress.mark(chapter_number)
        cb("chapter_done", {"chapter_number": chapter_number})

    # Segment requests cannot go through the batch endpoint; taking that path
    # anyway would hold the whole book in memory with nothing saved.
    use_batch = engine == "openai" and openai_batch and not segment_enabled
    if openai_batch and segment_enabled:
        logging.info("openai_batch has no effect in segment mode")

    cb(
        "job_started",
        {
            "total_chapters": total_chapters,
            "start": start,
            "end": end,
            "effective_start": effective_start,
            "engine": engine,
            "split_tag": split_tag,
        },
    )

    try:
        if redo and pending:
            progress.forget_redone()
        if not selected_chapters:
            logging.info("No chapters to translate in selected range after resume filtering")
            save_epub(book, output, source_path=input)
        elif use_batch:
            soups = [preview_soup] if preview_soup is not None else []
            soups.extend(load_soup(item) for item in selected_chapters[1:])

            batch_file_names = [
                getattr(item, "file_name", None) for item in selected_chapters
            ]
            batch_titles = [
                (getattr(item, "title", None) or getattr(item, "id", None))
                for item in selected_chapters
            ]
            translated_chapters = translator.translate_book_html_batch(
                soups,
                chapter_numbers=pending,
                chapter_file_names=batch_file_names,
                chapter_titles=batch_titles,
                should_stop=should_stop,
            )

            for number, item, translated in zip(
                pending, selected_chapters, translated_chapters
            ):
                _store(number, item, translated)
        else:
            total = len(selected_chapters)
            for offset, (chapter_number, item) in enumerate(
                zip(pending, selected_chapters)
            ):
                title = getattr(item, "title", None) or getattr(item, "id", None)
                file_name = getattr(item, "file_name", None)
                cb(
                    "chapter_start",
                    {
                        "chapter_number": chapter_number,
                        "title": title,
                        "file_name": file_name,
                        "index": offset,
                        "total": total,
                    },
                )
                soup = load_soup(item)
                translated = translator.translate_html(
                    soup,
                    chapter_number=chapter_number,
                    chapter_file_name=file_name,
                    chapter_title=title,
                    should_stop=should_stop,
                    progress_callback=lambda i, n, ch: cb_with_stats(
                        "chunk_progress",
                        {"index": i, "total": n, "chapter": ch},
                    ),
                )
                _store(chapter_number, item, translated)

        # Self-heal pass: chapters restored from a previous run (or written
        # before the glossary existed) get the canonical spellings too.
        fixed_total = normalize_names_in_book(book, _name_map())
        if fixed_total:
            logging.info("Normalized %d name occurrences across the book", fixed_total)
        save_epub(book, output, source_path=input)
        logging.info("Saved translated EPUB to %s", output)

        if pending:
            progress.save(completed=True)

        finished_at = datetime.now()
        elapsed = finished_at - started_at
        elapsed_seconds = int(elapsed.total_seconds())
        elapsed_label = (
            f"{elapsed_seconds // 3600:02d}:{(elapsed_seconds % 3600) // 60:02d}"
            f":{elapsed_seconds % 60:02d}"
        )

        translator_stats = translator.get_stats()
        input_size = os.path.getsize(input) if os.path.exists(input) else 0
        output_size = os.path.getsize(output) if os.path.exists(output) else 0

        chunk_stats = (
            f"total={translator_stats.get('chunks_total', 0)} | "
            f"translated={translator_stats.get('chunks_translated', 0)} | "
            f"cache_hits={translator_stats.get('cache_hits', 0)} | "
            f"failed={translator_stats.get('failed_chunks', 0)} | "
            f"manual_skips={translator_stats.get('manual_review_skips', 0)} | "
            f"fallback_splits={translator_stats.get('fallback_split_events', 0)}"
        )

        file_stats = (
            f"input={input_size / (1024 * 1024):.2f} MB | "
            f"output={output_size / (1024 * 1024):.2f} MB | "
            f"src_chars={translator_stats.get('source_chars', 0)} | "
            f"out_chars={translator_stats.get('translated_chars', 0)}"
        )

        if discord_config.get("enabled", True):
            DiscordNotifier.send_translation_completed(
                webhook_url=discord_config.get("webhook_url", ""),
                mention_user_id=str(discord_config.get("mention_user_id", "")).strip() or None,
                stats={
                    "summary": "Bản dịch đã xong. Có thể tiếp tục với chương tiếp theo.",
                    "input_name": os.path.basename(input),
                    "output_name": os.path.basename(output),
                    "engine": engine,
                    "chapters_label": f"{start}-{end} ({len(selected_chapters)} chapters)",
                    "elapsed_label": elapsed_label,
                    "started_at": started_at,
                    "finished_at": finished_at,
                    "chunk_stats": chunk_stats,
                    "file_stats": file_stats,
                },
            )

        if sleep_pc_after_done:
            system = platform.system().lower()
            if system == "windows":
                subprocess.run(
                    ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"], check=False
                )
            elif system == "linux":
                subprocess.run(["systemctl", "suspend"], check=False)
            elif system == "darwin":
                subprocess.run(["pmset", "sleepnow"], check=False)
            else:
                logging.warning("Sleep is not supported on this OS: %s", system)

        cb(
            "job_done",
            {
                "stats": translator_stats,
                "elapsed_label": elapsed_label,
                "output": output,
            },
        )
        return translator_stats
    except _TranslationStopped:
        raise
    except Exception as exc:  # noqa: BLE001
        cb("error", {"message": str(exc)})
        raise
