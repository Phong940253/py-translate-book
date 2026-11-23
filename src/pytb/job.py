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
from datetime import datetime
from typing import Callable, Optional

from ebooklib import epub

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


def _restore_existing_output_content(
    input_book,
    output_path: str,
    translate_from: Optional[int] = None,
    translate_to: Optional[int] = None,
) -> None:
    """Copy chapter documents from the existing output EPUB into ``input_book``.

    ``translate_from``/``translate_to`` (1-based, inclusive) mark the chapters
    this run is about to translate: those keep the ORIGINAL text of the input
    epub, every other chapter (already finished, or outside the selected range)
    is taken from the output file so a later ``save_epub`` does not wipe it.

    The output copy of a chapter that still has to be done can be interrupted,
    over-limit or simply bad — translating from it would feed the model an
    already-translated text, so the diff pane shows the book compared with
    itself and the untranslated/echo guard retries forever.
    """
    if not os.path.exists(output_path):
        return

    try:
        output_book = epub.read_epub(output_path)
    except Exception as exc:  # noqa: BLE001
        logging.warning(
            "Cannot read existing output EPUB for resume (%s): %s", output_path, exc
        )
        return

    input_chapters = list(iter_chapters(input_book))
    output_chapters = list(iter_chapters(output_book))

    # 0-based [first, last) of the chapters to be translated — never restored.
    # No bounds given at all → nothing is pending, so restore everything.
    if translate_from is None and translate_to is None:
        first, last = 0, 0
    else:
        first = 0 if translate_from is None else max(0, int(translate_from) - 1)
        last = (
            len(input_chapters)
            if translate_to is None
            else max(0, int(translate_to))
        )

    restored = 0
    for index, (input_item, output_item) in enumerate(
        zip(input_chapters, output_chapters)
    ):
        if first <= index < last:
            continue  # still to translate → keep the source text
        input_item.content = output_item.content
        restored += 1

    logging.info(
        "Restored %s chapter documents from existing output EPUB "
        "(left chapters %s-%s untouched)",
        restored,
        translate_from,
        translate_to,
    )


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
    # ``translator`` is created later (below); ``cb_with_stats`` is (re)bound to
    # ``cb`` once it exists so every emitted event carries a live stats snapshot
    # (API timing, current chunk, etc.) for UIs/monitors.
    cb_with_stats = cb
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

    selected_chapters = chapters[start - 1:end]
    logging.info("Translating chapters %s-%s of %s total chapters", start, end, total_chapters)

    _checkpoint_file = checkpoint_file or _default_checkpoint_file(output)
    resume_enabled = not disable_resume

    if reset_checkpoint and os.path.exists(_checkpoint_file):
        os.remove(_checkpoint_file)
        logging.info("Deleted checkpoint file: %s", _checkpoint_file)

    checkpoint_data = _load_checkpoint(_checkpoint_file) if resume_enabled else {}
    # What makes a checkpoint usable *for this job*. The model is deliberately
    # not in here: switching model is a decision about the rest of the book, not
    # a different job, and treating it as one threw away a checkpoint of 345
    # finished chapters (and, because the resume then looked like a fresh start,
    # the chapter copy-out from the existing output EPUB as well). The model is
    # still recorded so the log and the checkpoint say which one wrote which part.
    checkpoint_signature = {
        "input": os.path.abspath(input),
        "output": os.path.abspath(output),
        "engine": engine,
        "from_lang": from_lang,
        "to_lang": to_lang,
    }

    if checkpoint_data and model is not None and checkpoint_data.get("model") not in (None, model):
        logging.info(
            "Continuing at chapter %s with a different model (%s -> %s): the chapters "
            "already translated keep the model that wrote them.",
            int(checkpoint_data.get("last_completed_chapter", 0) or 0) + 1,
            checkpoint_data.get("model"),
            model,
        )

    if checkpoint_data:
        # Name the field that differs: "signature mismatch" alone is not
        # actionable on its own.
        changed = [
            f"{key}: {checkpoint_data.get(key)!r} -> {value!r}"
            for key, value in checkpoint_signature.items()
            if checkpoint_data.get(key) != value
        ]
        if changed:
            logging.warning(
                "Checkpoint signature mismatch (%s). Ignoring previous checkpoint at %s "
                "- the job will start at chapter %s and the chapters already in the "
                "output EPUB will be translated again.",
                ", ".join(changed),
                _checkpoint_file,
                start,
            )
            checkpoint_data = {}

    last_completed_chapter = int(checkpoint_data.get("last_completed_chapter", 0) or 0)

    effective_start = (
        max(start, last_completed_chapter + 1) if resume_enabled else start
    )

    if resume_enabled and effective_start > end:
        # Nothing left in the requested range: never touch the checkpoint again
        # (writing it would move last_completed_chapter backwards and make the
        # next run re-translate chapters that are already done).
        logging.info(
            "Nothing to translate: chapters %s-%s are already done "
            "(checkpoint at chapter %s). Pass reset_checkpoint to redo them.",
            start,
            end,
            last_completed_chapter,
        )

    # Reuse what the output file already holds — but only for chapters this
    # run does NOT translate. The chapters from effective_start on must be
    # read from the original input epub: their copy in the output can be
    # truncated/half-written (interrupted job, limit hit) or an older, worse
    # translation, and translating from that copy would diff the translation
    # against itself and loop the echo guard forever.
    if resume_enabled and last_completed_chapter >= start and os.path.exists(output):
        _restore_existing_output_content(
            book,
            output,
            translate_from=effective_start,
            translate_to=end,
        )

    selected_chapters = chapters[effective_start - 1:end]

    if resume_enabled and effective_start > start:
        logging.info(
            "Resuming from chapter %s (checkpoint file: %s)",
            effective_start,
            _checkpoint_file,
        )
        print(f"Resume enabled: skip to chapter {effective_start}/{total_chapters}")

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
        if not selected_chapters:
            logging.info("No chapters to translate in selected range after resume filtering")
            save_epub(book, output, source_path=input)
        elif engine == "openai" and openai_batch:
            soups = [preview_soup] if preview_soup is not None else []
            soups.extend(load_soup(item) for item in selected_chapters[1:])

            batch_chapter_numbers = list(
                range(effective_start, effective_start + len(selected_chapters))
            )
            batch_file_names = [
                getattr(item, "file_name", None) for item in selected_chapters
            ]
            batch_titles = [
                (getattr(item, "title", None) or getattr(item, "id", None))
                for item in selected_chapters
            ]
            translated_chapters = translator.translate_book_html_batch(
                soups,
                chapter_numbers=batch_chapter_numbers,
                chapter_file_names=batch_file_names,
                chapter_titles=batch_titles,
                should_stop=should_stop,
            )

            for offset, (item, translated) in enumerate(
                zip(selected_chapters, translated_chapters), start=0
            ):
                chapter_number = effective_start + offset
                translated, fixed_names = normalize_names_in_html(
                    translated, _name_map()
                )
                if fixed_names:
                    logging.info(
                        "Chapter %s: normalized %d name occurrences",
                        chapter_number, fixed_names,
                    )
                item.content = translated.encode("utf-8")
                save_epub(book, output, source_path=input)

                if resume_enabled:
                    _save_checkpoint(
                        _checkpoint_file,
                        {
                            **checkpoint_signature,
                            "model": model or checkpoint_data.get("model"),
                            "from_chapter": start,
                            "to_chapter": end,
                            # never move the marker backwards (a run that resumes
                            # inside a finished range must not lose progress)
                            "last_completed_chapter": max(
                                chapter_number, last_completed_chapter
                            ),
                            "updated_at": datetime.now().isoformat(timespec="seconds"),
                        },
                    )
                cb("chapter_done", {"chapter_number": chapter_number})
        else:
            total = len(selected_chapters)
            for offset, item in enumerate(selected_chapters, start=0):
                chapter_number = effective_start + offset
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
                translated, fixed_names = normalize_names_in_html(
                    translated, _name_map()
                )
                if fixed_names:
                    logging.info(
                        "Chapter %s: normalized %d name occurrences",
                        chapter_number, fixed_names,
                    )
                item.content = translated.encode("utf-8")
                save_epub(book, output, source_path=input)

                if resume_enabled:
                    _save_checkpoint(
                        _checkpoint_file,
                        {
                            **checkpoint_signature,
                            "model": model or checkpoint_data.get("model"),
                            "from_chapter": start,
                            "to_chapter": end,
                            "last_completed_chapter": max(
                                chapter_number, last_completed_chapter
                            ),
                            "updated_at": datetime.now().isoformat(timespec="seconds"),
                        },
                    )
                cb("chapter_done", {"chapter_number": chapter_number})

        # Self-heal pass: chapters restored from a previous run (or written
        # before the glossary existed) get the canonical spellings too.
        fixed_total = normalize_names_in_book(book, _name_map())
        if fixed_total:
            logging.info("Normalized %d name occurrences across the book", fixed_total)
        save_epub(book, output, source_path=input)
        logging.info("Saved translated EPUB to %s", output)

        if resume_enabled and effective_start <= end:
            _save_checkpoint(
                _checkpoint_file,
                {
                    **checkpoint_signature,
                    "model": model or checkpoint_data.get("model"),
                    "from_chapter": start,
                    "to_chapter": end,
                    "last_completed_chapter": max(end, last_completed_chapter),
                    "completed": True,
                    "updated_at": datetime.now().isoformat(timespec="seconds"),
                },
            )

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
