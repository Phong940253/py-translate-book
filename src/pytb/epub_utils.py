import ebooklib
from ebooklib import epub
from bs4 import BeautifulSoup
import errno
import re
import os
import posixpath
import shutil
import time
import zipfile
from itertools import count

#: ``os.replace`` retry budget (see ``replace_with_retry``). ~15 s in total:
#: long enough for a scanner or a chapter request to let go of the file, short
#: enough that a real lock still fails the job instead of hanging it.
_REPLACE_TRIES = 12
_REPLACE_FIRST_DELAY = 0.05
_REPLACE_MAX_DELAY = 2.0


_EXT_MEDIA_TYPE = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".css": "text/css",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
}


def _infer_media_type(file_name: str) -> str:
    ext = os.path.splitext(file_name or "")[1].lower()
    return _EXT_MEDIA_TYPE.get(ext, "application/octet-stream")


def _inject_manifest_entries(opf_text: str, additions: dict) -> str:
    """Insert <item> manifest entries for newly added files (e.g. illustrations)
    so they are declared in content.opf and render in EPUB readers."""
    manifest_close = re.search(r"</manifest\s*>", opf_text, re.IGNORECASE)
    if not manifest_close:
        return opf_text

    # Skip files that are already declared in the manifest.
    existing = set(
        m.group(1)
        for m in re.finditer(r'<item\b[^>]*\bhref="([^"]*)"', opf_text, re.IGNORECASE)
    )

    items = []
    for file_name in additions:
        if file_name in existing:
            continue
        item_id = "added-" + re.sub(r"[^A-Za-z0-9_.-]", "-", str(file_name))
        media = _infer_media_type(file_name)
        items.append(
            f'    <item id="{item_id}" href="{file_name}" media-type="{media}"/>\n'
        )

    if not items:
        return opf_text

    pos = manifest_close.start()
    return opf_text[:pos] + "".join(items) + opf_text[pos:]


def iter_chapters(book):
    for item in book.get_items():
        if item.get_type() == ebooklib.ITEM_DOCUMENT:
            yield item


def load_soup(item):
    return BeautifulSoup(item.content, "html.parser")


def _normalize_uid(value, fallback_prefix, uid_counter):
    if value is not None and str(value).strip():
        cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(value)).strip("-")
        if cleaned:
            return cleaned
    return f"{fallback_prefix}-{next(uid_counter)}"


def _normalize_toc_entry(entry, uid_counter):
    if isinstance(entry, tuple):
        section, children = entry
        if getattr(section, "uid", None) is None:
            section.uid = _normalize_uid(
                getattr(section, "href", None) or getattr(section, "title", None),
                "section",
                uid_counter,
            )
        return (
            section,
            [_normalize_toc_entry(child, uid_counter) for child in children],
        )

    if getattr(entry, "uid", None) is None:
        entry.uid = _normalize_uid(
            getattr(entry, "id", None)
            or getattr(entry, "href", None)
            or getattr(entry, "title", None),
            "toc",
            uid_counter,
        )
    return entry


def normalize_book_toc(book):
    toc = getattr(book, "toc", None)
    if not toc:
        return

    uid_counter = count(1)
    book.toc = [_normalize_toc_entry(entry, uid_counter) for entry in toc]


def _to_bytes(content):
    if isinstance(content, bytes):
        return content
    if isinstance(content, bytearray):
        return bytes(content)
    if isinstance(content, str):
        return content.encode("utf-8")
    return bytes(content)


def _opf_name(source_zip) -> str | None:
    """Archive name of the package file, as ``container.xml`` declares it."""
    names = source_zip.namelist()
    if "META-INF/container.xml" in names:
        container = source_zip.read("META-INF/container.xml").decode("utf-8", "ignore")
        match = re.search(r"""\bfull-path\s*=\s*["']([^"']+)["']""", container)
        if match and match.group(1) in names:
            return match.group(1)
    return next((name for name in names if name.lower().endswith(".opf")), None)


def _archive_name(opf_dir: str, file_name: str) -> str:
    """Where a manifest href lives in the zip: hrefs are relative to the OPF."""
    return posixpath.normpath(posixpath.join(opf_dir, file_name))


def _resolve_archive_name(archive_names, file_name, opf_dir=""):
    exact = _archive_name(opf_dir, file_name)
    if exact in archive_names:
        return exact
    if file_name in archive_names:
        return file_name

    # Sorted: the names come from a set, and "whichever is first" picked a
    # different file from one process to the next.
    suffix = f"/{file_name}"
    matches = [name for name in archive_names if name.endswith(suffix)]
    return min(matches, key=lambda name: (len(name), name), default=None)


_SVG_RE = re.compile(r"<svg\b.*?</svg\s*>", re.IGNORECASE | re.DOTALL)
_CAMEL_NAME_RE = re.compile(r"(?:</?|\s)([a-z]+[A-Z][A-Za-z]*)(?=[\s=/>])")


def _restore_svg_case(soup, original_content) -> None:
    """Undo ``html.parser`` lower-casing names inside inline SVG.

    SVG is case-sensitive: with ``viewbox`` a cover page loses its scaling.
    """
    original = _to_bytes(original_content).decode("utf-8", errors="ignore")
    names = {
        name.lower(): name
        for svg in _SVG_RE.findall(original)
        for name in _CAMEL_NAME_RE.findall(svg)
    }
    if not names:
        return
    for svg in soup.find_all("svg"):
        for tag in [svg, *svg.find_all(True)]:
            tag.name = names.get(tag.name, tag.name)
            tag.attrs = {names.get(key, key): val for key, val in tag.attrs.items()}


def _merge_translated_document(original_content, translated_content):
    original_soup = BeautifulSoup(_to_bytes(original_content), "html.parser")
    translated_soup = BeautifulSoup(_to_bytes(translated_content), "html.parser")

    original_container = original_soup.find("body") or original_soup.find("div")
    translated_container = translated_soup.find("body") or translated_soup.find("div")

    if original_container is None or translated_container is None:
        return _to_bytes(translated_content)

    original_container.clear()
    for child in list(translated_container.contents):
        original_container.append(child)

    _restore_svg_case(original_soup, original_content)
    return original_soup.encode("utf-8")


def replace_with_retry(part_path, path, tries=_REPLACE_TRIES):
    """``os.replace`` that survives Windows' transient file locks.

    Windows refuses the swap with ``[WinError 5] Access is denied`` (or a
    sharing violation, WinError 32) while anything holds the destination open:
    the reader serving a chapter from the very file being written, Defender
    scanning the freshly written ``.part``, the search indexer, a sync client,
    or the user reading the translated EPUB in another app. Jobs used to stop
    dead on that and wait for a manual resume, although the holder is usually
    gone a few hundred milliseconds later — so retry first and only give up
    when the lock is really permanent.

    The part file is left untouched on failure so the text that was written is
    not lost with the error.
    """
    delay = _REPLACE_FIRST_DELAY
    last = None
    for attempt in range(1, tries + 1):
        try:
            os.replace(part_path, path)
            return
        except OSError as e:
            # EXDEV/ENOENT will not fix themselves; a lock will.
            if getattr(e, "errno", None) in (errno.EXDEV, errno.ENOENT):
                raise
            last = e
            if attempt < tries:
                time.sleep(delay)
                delay = min(_REPLACE_MAX_DELAY, delay * 2)
    raise OSError(
        f"cannot write {path}: it is still locked after {tries} tries "
        f"({last}). Close the app that has it open (reader, sync client, "
        f"antivirus) and resume the job — the finished text is in "
        f"{part_path}")


def _atomic_write_epub(path, book):
    """Write an EPUB atomically (temp file + os.replace) so a writer that is
    killed mid-write (e.g. a job terminated via multiprocessing terminate())
    never leaves a half-written / corrupt output file behind."""
    part_path = path + ".part"
    complete = False
    try:
        epub.write_epub(part_path, book, {})
        complete = True
    finally:
        if not complete:
            _discard(part_path)      # half-written archive: worthless
    # A failed replace keeps the part file on purpose: the error points at it,
    # and the text of that chapter would otherwise be thrown away with the
    # exception. The next save overwrites it anyway.
    replace_with_retry(part_path, path)


def _discard(path):
    """Remove a scratch file, ignoring a lock (it is disposable either way)."""
    try:
        os.remove(path)
    except OSError:
        pass


def _copy_then_replace(source_path, path):
    """Copy an EPUB next to its target, then swap it in.

    ``shutil.copyfile`` straight onto ``path`` is not safe here: a reader can
    hold the destination (Windows: ``Access is denied``), and an interrupted
    copy leaves a truncated book. The copy is disposable, so it is discarded
    on any failure — the previous output stays whole.
    """
    part_path = path + ".part"
    complete = False
    try:
        shutil.copyfile(source_path, part_path)
        complete = True
    finally:
        if not complete:
            _discard(part_path)
    replace_with_retry(part_path, path)


def _rewrite_archive(source_zip, archive_names, path, replacements, additions):
    """Write the translated copy: known entries replaced, new ones appended.

    Kept apart from ``save_epub`` so the decision (what changed) stays readable;
    the write itself is two loops and one atomic swap.
    """
    part_path = path + ".part"
    complete = False
    try:
        with zipfile.ZipFile(part_path, "w") as output_zip:
            for info in source_zip.infolist():
                data = replacements.get(info.filename)
                if data is None:
                    data = source_zip.read(info.filename)
                output_zip.writestr(info, data)
            for file_name, content in additions.items():
                if file_name in archive_names:
                    continue
                output_zip.writestr(file_name, content)
        complete = True
    finally:
        if not complete:
            _discard(part_path)
    replace_with_retry(part_path, path)


_NAME_SURFACE_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")


# Latin letters incl. Vietnamese: a CJK string carrying any of these is
# mixed-script garble the engine left in translated text ("Thẩm梨初"),
# never source text.
_LATIN_RE = re.compile(r"[A-Za-zÀ-ỹ]")


def _surface_re(surface: str) -> re.Pattern:
    """Literal *surface* that refuses to sit inside a longer Latin word.

    The anchors only guard the edges a surface shares with real words
    (``An`` never bites inside ``Anh``); whole-word collisions such as
    ``Hai`` in ``Hai người`` are prevented one level up, where the mapping
    decides which surfaces may be rewritten at all."""
    head = r"(?<![A-Za-zÀ-ỹ])" if _LATIN_RE.match(surface[0]) else ""
    tail = r"(?![A-Za-zÀ-ỹ])" if _LATIN_RE.match(surface[-1]) else ""
    return re.compile(head + re.escape(surface) + tail)


def normalize_names_in_html(html: str, mapping: dict[str, str]) -> tuple[str, int]:
    """Rewrite variant/pinyin spellings to the canonical name.

    Longest surface first (``Long Lệ Đông`` before any shorter overlap).
    Pure-Chinese surfaces and Chinese canonicals are skipped so the source
    text and the kept ``第N章`` headings stay untouched; a mixed-script
    surface (``Thẩm梨初``) only occurs in translated text and is rewritten
    to its Vietnamese canonical.  A Latin surface only matches on word
    boundaries, never inside a longer word.  Returns
    ``(text, replacement_count)``."""
    if not html or not mapping:
        return html, 0
    text = html
    total = 0
    for surface in sorted(mapping, key=len, reverse=True):
        canonical = mapping.get(surface)
        if not surface or not canonical or surface == canonical:
            continue
        if _NAME_SURFACE_RE.search(canonical):
            continue
        if _NAME_SURFACE_RE.search(surface) and not _LATIN_RE.search(surface):
            continue
        if surface not in text:
            continue
        pattern = _surface_re(surface)
        if not pattern.search(text):
            continue
        count = len(pattern.findall(text))
        text = pattern.sub(lambda _m: canonical, text)
        total += count
    return text, total


def normalize_names_in_book(book, mapping: dict[str, str]) -> int:
    """Apply :func:`normalize_names_in_html` to every text document of an
    already-loaded book (binary assets and CSS are never touched).

    Returns the total number of replacements."""
    if not mapping:
        return 0
    total = 0
    for item in book.get_items():
        media_type = (getattr(item, "media_type", "") or "").lower()
        if "html" not in media_type and "xml" not in media_type:
            continue
        content = getattr(item, "content", None)
        if not content:
            continue
        text = (
            content.decode("utf-8", errors="ignore")
            if isinstance(content, (bytes, bytearray))
            else str(content)
        )
        new_text, count = normalize_names_in_html(text, mapping)
        if count:
            item.content = new_text.encode("utf-8")
            total += count
    return total


def save_epub(book, path, source_path=None):
    if source_path is None:
        normalize_book_toc(book)
        _atomic_write_epub(path, book)
        return

    with zipfile.ZipFile(source_path, "r") as source_zip:
        archive_names = set(source_zip.namelist())
        opf_name = _opf_name(source_zip)
        opf_dir = posixpath.dirname(opf_name or "")
        replacements = {}
        additions = {}

        for item in book.get_items():
            file_name = getattr(item, "file_name", None)
            content = getattr(item, "content", None)
            if not file_name or content is None:
                continue

            archive_name = _resolve_archive_name(archive_names, file_name, opf_dir)
            if archive_name is None:
                additions[file_name] = _to_bytes(content)
                continue

            original_content = source_zip.read(archive_name)
            new_content = _to_bytes(content)
            if new_content == original_content:
                continue

            replacements[archive_name] = _merge_translated_document(
                original_content,
                new_content,
            )

        if not replacements and not additions:
            _copy_then_replace(source_path, path)
            return

        # New items (e.g. generated illustrations) are added to the zip but the
        # original OPF manifest does not know about them. Inject manifest entries
        # so readers render them and the EPUB stays valid.
        if additions and opf_name:
            opf_bytes = source_zip.read(opf_name)
            updated_opf = _inject_manifest_entries(
                opf_bytes.decode("utf-8", errors="ignore"),
                additions,
            )
            replacements[opf_name] = updated_opf.encode("utf-8")
        additions = {
            _archive_name(opf_dir, name): data for name, data in additions.items()
        }

        _rewrite_archive(source_zip, archive_names, path, replacements, additions)
        return

    normalize_book_toc(book)
    _atomic_write_epub(path, book)
