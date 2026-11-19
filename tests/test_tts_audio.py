"""The cached-chapter virtual file: byte order, size and Range handling.

The reader plays a whole pre-rendered chapter from one URL. That URL is not a
file on disk — paragraph audio is appended to bundles as the pre-render finishes
it, so offsets are in completion order and a paragraph can live in another
chapter's bundle. Getting the walk wrong speaks the chapter out of order, and
getting the size wrong makes the browser stop early (which looks exactly like
"the audio cuts out"), so both are pinned here.
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from webui import tts_audio  # noqa: E402


class VirtualFileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.a = self._write("a.mp3", b"AAAAAAAA")      # paragraphs 1 and 3
        self.b = self._write("b.mp3", b"bbbb")          # paragraph 2
        self.info = {
            "paths": {"a": self.a, "b": self.b},
            "sr": 1000.0,
            # Reading order is 1, 2, 3 — and 3 is stored before 2 inside `a`,
            # which is what the append order actually looks like.
            "items": [
                {"i": 1, "file": "a", "off": 0, "len": 4, "parts": [[0, 4, 500]]},
                {"i": 2, "file": "b", "off": 0, "len": 4, "parts": [[0, 4, 500]]},
                {"i": 3, "file": "a", "off": 4, "len": 4, "parts": [[0, 4, 1000]]},
            ],
        }

    def _write(self, name, data):
        path = os.path.join(self.tmp.name, name)
        with open(path, "wb") as fh:
            fh.write(data)
        return path

    def read(self, start, end):
        return b"".join(tts_audio.iter_bytes(self.info, start, end))

    def test_size_is_the_sum_of_reading_order_slices(self):
        self.assertEqual(tts_audio.total_bytes(self.info), 12)

    def test_bytes_come_out_in_reading_order_across_files(self):
        self.assertEqual(self.read(0, 11), b"AAAAbbbbAAAA")

    def test_a_window_is_cut_exactly(self):
        self.assertEqual(self.read(0, 0), b"A")
        self.assertEqual(self.read(3, 5), b"Abb")
        self.assertEqual(self.read(5, 11), b"bbbAAAA")
        self.assertEqual(self.read(11, 11), b"A")
        # A window that only touches one of the two files still works.
        self.assertEqual(self.read(4, 7), b"bbbb")

    def test_from_starts_the_file_at_that_item(self):
        # "Read from here" is a different virtual file, not a seek: the bytes
        # begin at item 2 and the timing is rebased so that item starts at 0.
        self.assertEqual(tts_audio.total_bytes(self.info, 2), 8)
        self.assertEqual(b"".join(tts_audio.iter_bytes(self.info, 0, 7, 2)), b"bbbbAAAA")
        meta = tts_audio.meta_payload(self.info, 2)
        self.assertEqual([item["i"] for item in meta["items"]], [2, 3])
        self.assertEqual(meta["items"][0]["start"], 0.0)
        self.assertEqual(meta["items"][1]["start"], 0.5)
        self.assertEqual(meta["total"], 1.5)
        self.assertEqual(meta["bytes"], 8)

    def test_meta_carries_byte_boundaries_for_the_same_file(self):
        # The card is placed by byte fraction, so every item needs its offset in
        # the *served* file — the same slice the audio response walks.
        meta = tts_audio.meta_payload(self.info)
        self.assertEqual([item["bstart"] for item in meta["items"]], [0, 4, 8])
        self.assertEqual([item["blen"] for item in meta["items"]], [4, 4, 4])
        self.assertEqual(meta["bytes"], 12)
        tail = tts_audio.meta_payload(self.info, 2)
        self.assertEqual([item["bstart"] for item in tail["items"]], [0, 4])
        self.assertEqual(tail["bytes"], 8)

    def test_from_past_the_end_keeps_the_last_paragraph(self):
        # An older bundle may stop short of the clicked paragraph; a tail is a
        # better answer than an empty file the browser refuses to play.
        meta = tts_audio.meta_payload(self.info, 99)
        self.assertEqual([item["i"] for item in meta["items"]], [3])
        self.assertEqual(tts_audio.total_bytes(self.info, 99), 4)

    def test_from_zero_is_the_whole_chapter(self):
        self.assertEqual(tts_audio.total_bytes(self.info, 0), 12)
        self.assertEqual([item["i"] for item in tts_audio.meta_payload(self.info, 0)["items"]],
                         [1, 2, 3])

    def test_an_exact_duration_wins_over_the_sample_estimate(self):
        # The manifest's samples are what the synthesiser wrote, and they can be
        # well away from the file that is served (measured on one chapter: 494 s
        # claimed, 499 s of frames). `exact` is what lets the reader use the
        # timeline directly instead of trusting `audio.duration`.
        info = dict(self.info)
        info["exact"] = True
        info["items"] = [
            {"i": 1, "file": "a", "off": 0, "len": 4, "dur": 4.944, "parts": [[0, 4, 500]]},
            {"i": 2, "file": "b", "off": 0, "len": 4, "dur": 5.904, "parts": [[0, 4, 500]]},
        ]
        meta = tts_audio.meta_payload(info)
        self.assertTrue(meta["exact"])
        self.assertEqual(meta["items"][0]["dur"], 4.944)
        self.assertEqual(meta["items"][1]["start"], 4.944)
        self.assertEqual(meta["total"], 10.848)

    def test_without_an_exact_measure_the_samples_still_answer(self):
        meta = tts_audio.meta_payload(self.info)
        self.assertFalse(meta["exact"])
        self.assertEqual(meta["items"][0]["dur"], 0.5)
        self.assertEqual(meta["total"], 2.0)

    def test_zero_length_slices_are_skipped(self):
        info = {
            "paths": {"a": self.a},
            "sr": 1000.0,
            "items": [
                {"i": 0, "file": "a", "off": 0, "len": 0, "parts": []},
                {"i": 1, "file": "a", "off": 0, "len": 8, "parts": [[0, 8, 500]]},
            ],
        }
        self.assertEqual(tts_audio.total_bytes(info), 8)
        self.assertEqual(b"".join(tts_audio.iter_bytes(info, 0, 7)), b"AAAAAAAA")

    def test_parse_range(self):
        self.assertIsNone(tts_audio.parse_range(None, 100))
        self.assertIsNone(tts_audio.parse_range("", 100))
        self.assertEqual(tts_audio.parse_range("bytes=0-", 100), (0, 99))
        self.assertEqual(tts_audio.parse_range("bytes=10-20", 100), (10, 20))
        self.assertEqual(tts_audio.parse_range("bytes=-5", 100), (95, 99))
        self.assertEqual(tts_audio.parse_range("bytes=90-200", 100), (90, 99))
        self.assertIs(tts_audio.parse_range("bytes=100-", 100), False)
        self.assertIs(tts_audio.parse_range("bytes=20-10", 100), False)
        self.assertIs(tts_audio.parse_range("bytes=-", 100), False)
        self.assertIs(tts_audio.parse_range("items=0-1", 100), False)
        self.assertIs(tts_audio.parse_range("bytes=0-1", 0), False)

    def test_meta_carries_reading_order_timing(self):
        payload = tts_audio.meta_payload(self.info)
        self.assertTrue(payload["available"])
        self.assertEqual(payload["bytes"], 12)
        self.assertEqual([item["i"] for item in payload["items"]], [1, 2, 3])
        self.assertEqual([item["start"] for item in payload["items"]], [0.0, 0.5, 1.0])
        self.assertAlmostEqual(payload["total"], 2.0)
        self.assertEqual(payload["items"][2]["parts"], [[0, 4, 1000]])

    def test_a_range_response_declares_the_true_size(self):
        app = _flask_app()
        with app.test_request_context("/x", headers={"Range": "bytes=4-"}):
            response = tts_audio.media_response(self.info)
            body = b"".join(response.response)
        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.headers["Content-Range"], "bytes 4-11/12")
        self.assertEqual(response.headers["Content-Length"], "8")
        self.assertEqual(body, b"bbbbAAAA")

    def test_an_impossible_range_is_416_with_the_size(self):
        app = _flask_app()
        with app.test_request_context("/x", headers={"Range": "bytes=99-"}):
            response = tts_audio.media_response(self.info)
        self.assertEqual(response.status_code, 416)
        self.assertEqual(response.headers["Content-Range"], "bytes */12")

    def test_head_has_headers_and_no_body(self):
        app = _flask_app()
        with app.test_request_context("/x", method="HEAD"):
            response = tts_audio.media_response(self.info)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Content-Length"], "12")
        self.assertEqual(response.headers["Accept-Ranges"], "bytes")


def _flask_app():
    from flask import Flask

    app = Flask(__name__)
    return app


if __name__ == "__main__":
    unittest.main()
