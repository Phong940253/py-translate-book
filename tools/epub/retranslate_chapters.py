"""Re-translate chosen chapters of an already translated EPUB, in place.

Why not a job: a job translates a *range* and copies everything before it from
the old output. A defective chapter is usually one of a scattered hundred (this
book: 150 chapters whose lines came back partly Chinese), so re-running the job
per chapter would pay the whole resume machinery 150 times. This tool builds one
engine and one Translator from the same config a job uses, translates only the
listed chapters from the **source** EPUB, and writes the new bodies into the
translated EPUB.

    python tools/epub/retranslate_chapters.py \\
        --input data/47/重燃青葱时代.epub \\
        --output var/books/重燃青葱时代.epub.translated.epub \\
        --chapters 18,72,85,153 --config config.yaml \\
        --engine webai --model gemini-auto \\
        --from-lang Chinese --to-lang Vietnamese \\
        --description "dịch thuần Việt, văn phong trau chuốt, tiểu thuyết"

Checks: every requested chapter is reported with its remaining Chinese count and
the run refuses to finish silently if a chapter still holds more Chinese than the
tolerance. ``--dry-run`` lists chapters without calling the model.

Afterwards the chapter bodies changed, so their TTS bundles are stale: delete and
re-render them (``--delete-audio`` does the delete; see ``docs/read-aloud`` for
re-rendering).
"""

from __future__ import annotations

import argparse
import logging
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))

import yaml  # noqa: E402

from ebooklib import epub  # noqa: E402

from pytb import job as job_mod  # noqa: E402
from pytb.epub_utils import (  # noqa: E402
    iter_chapters,
    load_soup,
    normalize_names_in_html,
    save_epub,
)
from pytb.segmenter import DEFAULT_SEGMENT_MAX_SEGMENTS  # noqa: E402
from pytb.translator import Translator  # noqa: E402

_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")


def _chapter_numbers(spec: str) -> list[int]:
    out: list[int] = []
    for part in (spec or "").split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            lo, hi = part.split("-", 1)
            out.extend(range(int(lo), int(hi) + 1))
        else:
            out.append(int(part))
    return sorted(set(out))


def _build_translator(args, config) -> Translator:
    engine = job_mod.build_engine(
        args.engine,
        config,
        from_lang=args.from_lang,
        to_lang=args.to_lang,
        description=args.description,
        model=args.model,
    )
    translation = config.get("translation", {}) or {}
    segment = translation.get("segment_translation", {}) or {}
    return Translator(
        engine,
        illustration_manager=None,
        consistency_config=translation.get("consistency", {}) or {},
        fallback_max_chunk_size=translation.get("fallback_max_chunk_size", 3500),
        max_tries=translation.get("max_tries", 0),
        paragraph_completeness_ratio=translation.get(
            "paragraph_completeness_ratio", 0.90
        ),
        max_cjk_ratio=translation.get("max_cjk_ratio", 0.20),
        global_rules_path=args.rules,
        segment_mode=bool(segment.get("enabled", True)),
        segment_max_chars=segment.get("max_chars") or None,
        segment_max_segments=(
            segment.get("max_segments") or DEFAULT_SEGMENT_MAX_SEGMENTS
        ),
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True, help="source (Chinese) EPUB")
    ap.add_argument("--output", required=True, help="translated EPUB, patched in place")
    ap.add_argument("--chapters", required=True, help="e.g. 18,72,85-90")
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--engine", default="webai")
    ap.add_argument("--model", default=None)
    ap.add_argument("--from-lang", default="Chinese", dest="from_lang")
    ap.add_argument("--to-lang", default="Vietnamese", dest="to_lang")
    ap.add_argument("--description", default=None)
    ap.add_argument("--rules", default=None, help="default: <output>.rules.json")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true",
                    help="re-translate even when the chapter has no leak left")
    ap.add_argument("--delete-audio", action="store_true",
                    help="drop the TTS bundle of each re-translated chapter")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    numbers = _chapter_numbers(args.chapters)
    rules = args.rules or os.path.splitext(args.output)[0] + ".rules.json"
    args.rules = rules if os.path.exists(rules) else None

    config = {}
    if os.path.exists(args.config):
        with open(args.config, encoding="utf-8") as f:
            config = yaml.safe_load(f) or {}

    if args.dry_run:
        print(f"{len(numbers)} chapters would be translated: {numbers[:20]}"
              f"{' …' if len(numbers) > 20 else ''}")
        return 0

    translator = _build_translator(args, config)
    name_map = (translator.global_rules.mapping()
                if getattr(translator, "global_rules", None) else {})

    src_book = epub.read_epub(args.input)
    out_book = epub.read_epub(args.output)
    src_chapters = list(iter_chapters(src_book))
    out_chapters = list(iter_chapters(out_book))
    if len(src_chapters) != len(out_chapters):
        raise SystemExit(
            f"chapter count differs: source {len(src_chapters)} vs "
            f"output {len(out_chapters)} — realign the translation first"
        )

    changed = 0
    report = []
    skipped = 0
    dropper = _AudioDropper(os.path.basename(args.output)) if args.delete_audio else None
    for n in numbers:
        if not 1 <= n <= len(src_chapters):
            raise SystemExit(f"chapter {n} out of range (1..{len(src_chapters)})")
        item = out_chapters[n - 1]
        if not args.force and _is_clean(translator, src_chapters[n - 1], item):
            skipped += 1
            continue
        soup = load_soup(src_chapters[n - 1])
        translated = translator.translate_html(
            soup,
            chapter_number=n,
            chapter_file_name=getattr(item, "file_name", None),
            chapter_title=getattr(item, "title", None) or getattr(item, "id", None),
        )
        translated, fixed = normalize_names_in_html(translated, name_map)
        item.content = translated.encode("utf-8")
        save_epub(out_book, args.output, source_path=args.input)
        changed += 1
        left = len(_CJK.findall(re.sub(r"<[^>]+>", "", translated)))
        if dropper is not None:
            dropper.drop(n)
        report.append((n, left, fixed))
        print(f"  chapter {n}: {len(translated)} bytes, {left} Han chars left, "
              f"{fixed} name fixups")

    print(f"re-translated {changed} chapters, skipped {skipped} clean ones"
          f" -> {args.output}")
    noisy = [(n, left) for n, left, _ in report if left]
    if noisy:
        print(f"WARNING: {len(noisy)} chapters still hold Han characters: "
              f"{noisy[:10]}")

    if dropper is not None:
        print(f"dropped {dropper.dropped} audio bundles of the re-translated chapters")
        dropper.close()
    return 0


_PARA_RE = re.compile(r"<p>(.*?)</p>", re.S)


def _is_clean(translator: Translator, src_item, out_item) -> bool:
    """True when no paragraph of the current translation is flagged as a leak.

    Lets a second run of this tool retry only what the model failed again — the
    alternative (rendering clean chapters once more) both costs the model's time
    and re-rolls prose that was already fine.
    """
    src_paras = _PARA_RE.findall(str(load_soup(src_item)))
    out_paras = _PARA_RE.findall(str(load_soup(out_item)))
    if len(src_paras) != len(out_paras):
        return False
    return not any(
        translator._has_untranslated_content(a, b)  # noqa: SLF001 - tools/ owns it
        for a, b in zip(src_paras, out_paras)
    )


class _AudioDropper:
    """Drops the (now stale) audio bundle of a chapter the moment it changes.

    Doing it up front, per chapter, keeps the store honest if the run is
    interrupted: a chapter is never left holding new text with old audio.
    """

    def __init__(self, book_key: str):
        from pytb.paths import TTS_CACHE_DIR
        from pytb.tts.cache import TTSChapterCache

        self.cache = TTSChapterCache(str(TTS_CACHE_DIR))
        self.book = book_key
        self.cache.cached_chapters(book_key, "")  # opens the store lazily
        rows = self.cache._db.execute(  # noqa: SLF001 - tools/ owns the store
            "SELECT DISTINCT voice FROM chapter WHERE book = ?", (book_key,)
        ).fetchall()
        self.voices = sorted({r[0] for r in rows if r[0]})
        if len(self.voices) > 1:
            print(f"WARNING: several voices cached ({self.voices}); dropping all")
        self.dropped = 0

    def drop(self, ch: int) -> None:
        for voice in self.voices:
            res = self.cache.delete_chapter(self.book, voice, ch)
            if res.get("deleted"):
                self.dropped += 1
                print(f"  dropped audio of chapter {ch}", flush=True)

    def close(self) -> None:
        self.cache.close()


if __name__ == "__main__":
    raise SystemExit(main())
