"""The sqlite manifest behind the TTS chapter cache.

The store used to be an in-memory index rebuilt by walking every ``.json``
(5-12 s on 19 GB) plus a 30 s listing cache; a paragraph lookup, a chapter
listing, the size counters and a delete were all derived from that walk. The
manifest keeps the same files but answers each of those with an index seek.
"""

import hashlib
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from pytb import tts
from webui import reader


def _hash(text):
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def _write_legacy_bundle(root, voice, book, ch, texts, audio_bytes=2400):
    """Write a bundle the way the version before the manifest did."""
    disk = reader.TTSChapterCache(root)
    base = disk._base(voice, book, ch)
    os.makedirs(os.path.dirname(base), exist_ok=True)
    with open(base + tts.cache._AUDIO_EXT, "wb") as fh:
        fh.write(b"\xff" * audio_bytes)
    items = {}
    for index, text in enumerate(texts):
        items[_hash(text)] = {
            "off": index * 100,
            "len": 100,
            "ok": 1,
            "parts": [[index * 100, index * 100 + 100, 4800]],
        }
    doc = {"v": tts.cache._CACHE_VER, "voice": voice, "book": book,
           "ch": ch, "sr": 48000, "items": items}
    with open(base + tts.cache._INDEX_EXT, "w", encoding="utf-8") as fh:
        json.dump(doc, fh)
    return base


class _Walks:
    """Count ``os.walk`` calls made while the block runs."""

    def __init__(self):
        self.count = 0

    def __enter__(self):
        self._real = os.walk
        outer = self

        def counting(*args, **kwargs):
            outer.count += 1
            return outer._real(*args, **kwargs)

        self._patch = mock.patch.object(reader.os, "walk", counting)
        self._patch.start()
        return self

    def __exit__(self, *exc):
        self._patch.stop()
        return False


class TestManifestMigration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="tts_manifest_")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_a_store_written_before_the_manifest_is_migrated_once(self):
        text = "Đoạn đầu tiên của chương một."
        _write_legacy_bundle(self.tmp, "v1", "b.epub", 1, [text])
        _write_legacy_bundle(self.tmp, "v1", "b.epub", 2, ["Chương hai."])

        disk = reader.TTSChapterCache(self.tmp)
        with _Walks() as walks:
            self.assertTrue(disk.has_item("v1", text, 1))
        self.assertEqual(walks.count, 1, "the migration itself walks once")

        listing = disk.cached_chapters("b.epub", "v1")
        self.assertEqual([row["n"] for row in listing], [1, 2])
        stats = disk.stats()
        self.assertEqual(stats["files"], 4)      # 2 audio + 2 index files
        self.assertGreater(stats["bytes"], 0)

        # A later start reads the manifest: no walk at all.
        other = reader.TTSChapterCache(self.tmp)
        with _Walks() as walks:
            self.assertTrue(other.has_item("v1", text, 1))
            self.assertEqual(other.stats()["files"], 4)
            self.assertEqual(len(other.cached_chapters("b.epub", "v1")), 2)
        self.assertEqual(walks.count, 0)

    def test_a_broken_index_file_does_not_break_the_migration(self):
        text = "Đoạn tốt."
        base = _write_legacy_bundle(self.tmp, "v1", "b.epub", 1, [text])
        with open(base + tts.cache._INDEX_EXT, "w", encoding="utf-8") as fh:
            fh.write("{not json")
        good = _write_legacy_bundle(self.tmp, "v1", "b.epub", 2, ["Đoạn khác."])

        disk = reader.TTSChapterCache(self.tmp)
        self.assertFalse(disk.has_item("v1", text, 1))
        self.assertEqual([row["n"] for row in disk.cached_chapters("b.epub", "v1")],
                         [2])
        self.assertTrue(os.path.isfile(good + tts.cache._AUDIO_EXT))

    def test_an_older_cache_version_is_not_indexed(self):
        text = "Đoạn cũ."
        base = _write_legacy_bundle(self.tmp, "v1", "b.epub", 1, [text])
        with open(base + tts.cache._INDEX_EXT, encoding="utf-8") as fh:
            doc = json.load(fh)
        doc["v"] = "v1"
        with open(base + tts.cache._INDEX_EXT, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)

        disk = reader.TTSChapterCache(self.tmp)
        self.assertFalse(disk.has_item("v1", text, 1))
        self.assertEqual(disk.cached_chapters("b.epub", "v1"), [])


class TestChapterAudioCoverage(unittest.TestCase):
    """What counts as a paragraph the bundle must contain."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="tts_manifest_")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.disk = reader.TTSChapterCache(self.tmp)
        for text in ("Xin chào.", "Tạm biệt."):
            plan = [(text, 0, len(text))]
            self.disk.put_item("v1", "b.epub", 1, text, plan,
                               [[0.05] * 4800], 48000)

    def test_an_untranslated_line_does_not_make_the_chapter_partial(self):
        """One leftover Chinese line kept the whole chapter off the bundle.

        The voice renders nothing for "“攒劲的？”", so it is never bundled; the
        chapter then answered "partial", the reader fell back to the
        sentence-by-sentence stream, and at the same 2× setting that chapter
        sounded much slower than the one next door (a network gap between every
        sentence instead of one continuous file). Chapter 328 of
        都重生了谁谈恋爱啊 was exactly this: one line, item 57.
        """
        info = self.disk.chapter_audio(
            "b.epub", "v1", 1,
            [(0, "Xin chào."), (1, "“攒劲的？”"), (2, "Tạm biệt.")])
        self.assertNotIn("missing", info)
        self.assertEqual([item["i"] for item in info["items"]], [0, 2])

    def test_a_paragraph_with_no_audio_yet_is_still_missing(self):
        info = self.disk.chapter_audio(
            "b.epub", "v1", 1,
            [(0, "Xin chào."), (1, "Chưa kịp render.")])
        self.assertEqual(info, {"missing": [1]})

    def test_a_line_of_digits_is_speakable(self):
        """"208" is read out loud, so it belongs in the bundle."""
        text = "208"
        self.disk.put_item("v1", "b.epub", 1, text, [(text, 0, 3)],
                           [[0.05] * 4800], 48000)
        info = self.disk.chapter_audio("b.epub", "v1", 1, [(0, text)])
        self.assertNotIn("missing", info)


class TestManifestWrites(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="tts_manifest_")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def _put(self, disk, voice, book, ch, text, pieces=1):
        samples = [[0.05] * 4800] * pieces
        plan = [(text, 0, len(text))] * pieces
        return disk.put_item(voice, book, ch, text, plan, samples, 48000)

    def test_another_reader_sees_a_write_without_a_rescan(self):
        """Two server processes share the store: the manifest makes a write
        from one visible to the other on the next query."""
        writer = reader.TTSChapterCache(self.tmp)
        text = "Đoạn mới được ghi."
        self.assertTrue(self._put(writer, "v1", "b.epub", 3, text))

        reader_disk = reader.TTSChapterCache(self.tmp)
        with _Walks() as walks:
            self.assertTrue(reader_disk.has_item("v1", text, 1))
            self.assertEqual(
                [row["n"] for row in reader_disk.cached_chapters("b.epub", "v1")],
                [3])
        self.assertEqual(walks.count, 0)

    def test_the_paragraph_rows_are_packed_and_readable(self):
        disk = reader.TTSChapterCache(self.tmp)
        text = "Hai câu. Một đoạn."
        self.assertTrue(self._put(disk, "v1", "b.epub", 4, text, pieces=2))
        hit = disk._entry("v1", text)
        self.assertIsNotNone(hit)
        _base, entry, sr = hit
        self.assertEqual(sr, 48000)
        self.assertEqual(len(entry["parts"]), 2)
        self.assertEqual(entry["parts"][0], [0, len(text), 4800])
        self.assertEqual(entry["ok"], 1)

    def test_deleting_a_chapter_drops_only_its_rows(self):
        disk = reader.TTSChapterCache(self.tmp)
        keep, drop = "Giữ lại.", "Xoá đi."
        self.assertTrue(self._put(disk, "v1", "b.epub", 1, keep))
        self.assertTrue(self._put(disk, "v1", "b.epub", 2, drop))

        data = disk.delete_chapter("b.epub", "v1", 2)
        self.assertTrue(data["deleted"])
        self.assertFalse(disk.has_item("v1", drop, 1))
        self.assertTrue(disk.has_item("v1", keep, 1))
        self.assertEqual([row["n"] for row in disk.cached_chapters("b.epub", "v1")],
                         [1])

    def test_a_second_put_of_the_same_paragraph_is_a_no_op(self):
        disk = reader.TTSChapterCache(self.tmp)
        text = "Chỉ ghi một lần."
        self.assertTrue(self._put(disk, "v1", "b.epub", 1, text))
        self.assertFalse(self._put(disk, "v1", "b.epub", 1, text))
        self.assertEqual(disk.cached_chapters("b.epub", "v1")[0]["cached"], 1)

    def test_a_forgotten_paragraph_can_be_replaced(self):
        disk = reader.TTSChapterCache(self.tmp)
        text = "Đoạn bị lỗi."
        self.assertTrue(self._put(disk, "v1", "b.epub", 1, text))
        disk._forget("v1", text)
        self.assertFalse(disk.has_item("v1", text, 1))
        self.assertTrue(self._put(disk, "v1", "b.epub", 1, text))
        self.assertTrue(disk.has_item("v1", text, 1))

    def test_a_missing_audio_file_reads_as_a_miss(self):
        disk = reader.TTSChapterCache(self.tmp)
        text = "Âm thanh biến mất."
        self.assertTrue(self._put(disk, "v1", "b.epub", 1, text))
        base, _entry, _sr = disk._entry("v1", text)
        os.remove(base + tts.cache._AUDIO_EXT)
        # The existence answer is cached for a moment (it is a syscall per
        # lookup otherwise), so expire it here as a 10 s wait would.
        with mock.patch.object(tts.cache, "_BUNDLE_TTL", 0.0):
            self.assertFalse(disk.has_item("v1", text, 1))
        # The dangling row was dropped, so the paragraph can be written again.
        self.assertTrue(self._put(disk, "v1", "b.epub", 1, text))

    def test_a_chapter_range_can_be_deleted_in_one_call(self):
        """The repair case: a run of chapters was translated again, so all
        their audio is stale. One call must drop exactly that range."""
        disk = reader.TTSChapterCache(self.tmp)
        for ch in range(1, 7):
            self.assertTrue(self._put(disk, "v1", "b.epub", ch, f"Chương {ch}."))
        self.assertTrue(self._put(disk, "v1", "other.epub", 3, "Sách khác."))
        before = disk.stats()["bytes"]

        with _Walks() as walks:
            result = disk.delete_range("b.epub", "v1", 2, 5)
        self.assertEqual(walks.count, 0)          # index seek, never a walk
        self.assertEqual(result["chapters"], 4)
        self.assertEqual((result["from"], result["to"]), (2, 5))
        self.assertGreater(result["bytes"], 0)
        self.assertLess(disk.stats()["bytes"], before)

        left = [row["n"] for row in disk.cached_chapters("b.epub", "v1")]
        self.assertEqual(left, [1, 6])
        self.assertFalse(disk.has_item("v1", "Chương 3.", 1))
        self.assertTrue(disk.has_item("v1", "Chương 1.", 1))
        # Another book's chapter with the same number is untouched.
        self.assertTrue(disk.has_item("v1", "Sách khác.", 1))
        # Rows for the deleted chapters are gone, so a re-render can write them.
        self.assertTrue(self._put(disk, "v1", "b.epub", 3, "Chương 3."))

    def test_deleting_a_range_leaves_the_size_of_the_rest_alone(self):
        """A file the manifest never indexed must not be subtracted from the
        totals: that clamped a 2-file store to 0 bytes and the panel showed an
        empty cache that was still on disk."""
        disk = reader.TTSChapterCache(self.tmp)
        self.assertTrue(self._put(disk, "v1", "b.epub", 1, "Chương một."))
        self.assertTrue(self._put(disk, "v1", "b.epub", 10, "Chương mười."))
        _write_legacy_bundle(self.tmp, "v1", "b.epub", 2, ["Chương hai, viết ngoài manifest."])
        blind = reader.TTSChapterCache(self.tmp)      # sees the same manifest
        before = blind.stats()

        result = blind.delete_range("b.epub", "v1", 1, 2)
        self.assertEqual(result["chapters"], 2)       # indexed + orphan file
        after = blind.stats()
        self.assertEqual([r["n"] for r in blind.cached_chapters("b.epub", "v1")], [10])
        self.assertGreater(after["bytes"], 0)         # chapter 10 still counted
        self.assertLess(after["bytes"], before["bytes"])
        self.assertEqual(after["files"], 2)

    def test_a_reversed_range_deletes_the_same_chapters(self):
        disk = reader.TTSChapterCache(self.tmp)
        for ch in (1, 2, 3):
            self.assertTrue(self._put(disk, "v1", "b.epub", ch, f"Chương {ch}."))
        result = disk.delete_range("b.epub", "v1", 3, 2)
        self.assertEqual((result["from"], result["to"]), (2, 3))
        self.assertEqual([r["n"] for r in disk.cached_chapters("b.epub", "v1")], [1])

    def test_deleting_a_range_that_holds_nothing_is_a_no_op(self):
        disk = reader.TTSChapterCache(self.tmp)
        self.assertTrue(self._put(disk, "v1", "b.epub", 1, "Chương 1."))
        before = disk.stats()
        result = disk.delete_range("b.epub", "v1", 50, 60)
        self.assertEqual((result["chapters"], result["bytes"]), (0, 0))
        self.assertEqual(disk.stats()["bytes"], before["bytes"])
        self.assertEqual([r["n"] for r in disk.cached_chapters("b.epub", "v1")], [1])

    def test_playback_reads_a_deleted_bundle_as_a_miss(self):
        """Playback opens the file itself, so it heals without the check."""
        disk = reader.TTSChapterCache(self.tmp)
        text = "Đoạn có âm thanh bị xoá."
        self.assertTrue(self._put(disk, "v1", "b.epub", 1, text))
        base, _entry, _sr = disk._entry("v1", text)
        os.remove(base + tts.cache._AUDIO_EXT)
        self.assertIsNone(disk.get_item("v1", text, 1))
        self.assertIsNone(disk._entry("v1", text))     # row forgotten
        self.assertTrue(self._put(disk, "v1", "b.epub", 1, text))


if __name__ == "__main__":
    unittest.main()
