"""Frame-accurate MP3 duration (`pytb.tts.mp3`).

The reader's highlight is only as good as the duration it divides by, and both
numbers the runtime offers are wrong: `audio.duration` is a bitrate estimate
(measured 426 s, then 366 s for the same file) and the cache's sample count is
what the synthesiser wrote, not what the encoder produced (494 s vs 426 s). The
parser is therefore tested directly, on frames whose length the test computes
itself.
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from pytb.tts import mp3  # noqa: E402

# MPEG-1 Layer III, 128 kbps, 44.1 kHz, no padding: 417 bytes, 1152 samples.
V1_L3_128_44100 = bytes([0xFF, 0xFB, 0x90, 0x00])


def frame(header, payload=417):
    """A frame of ``payload`` bytes: the header followed by zeroes."""
    return header + bytes(payload - 4)


def layer_two_frame(header, payload):
    return header + bytes(payload - 4)


class FrameDurationTest(unittest.TestCase):
    def test_one_second_of_one_hundred_twenty_eight_kbps(self):
        # 44.1 kHz / 1152 samples per frame means 38.28 frames per second; 39
        # whole frames are 0.989 s of audio.
        data = frame(V1_L3_128_44100) * 39
        self.assertAlmostEqual(mp3.frame_duration(data), 39 * 1152 / 44100, places=6)

    def test_the_frame_length_follows_the_bitrate(self):
        # 320 kbps at 44.1 kHz is 1044 bytes per frame instead of 417.
        header = bytes([0xFF, 0xFB, 0xE0, 0x00])
        data = frame(header, 1044) * 10
        self.assertAlmostEqual(mp3.frame_duration(data), 10 * 1152 / 44100, places=6)

    def test_padding_adds_one_byte_and_not_a_sample(self):
        padded = bytes([0xFF, 0xFB, 0x92, 0x00])
        data = frame(padded, 418) * 4
        self.assertAlmostEqual(mp3.frame_duration(data), 4 * 1152 / 44100, places=6)

    def test_mpeg_two_uses_half_the_samples_per_frame(self):
        # Version 2, Layer III, 64 kbps, 22.05 kHz: 576 samples, 208 bytes.
        header = bytes([0xFF, 0xF3, 0x80, 0x00])
        data = frame(header, 208) * 20
        self.assertAlmostEqual(mp3.frame_duration(data), 20 * 576 / 22050, places=6)

    def test_layer_two_keeps_eleven_hundred_and_fifty_two_samples(self):
        # MPEG-1 Layer II, 128 kbps, 44.1 kHz: 1152 samples, 417 bytes.
        header = bytes([0xFF, 0xFD, 0x90, 0x00])
        data = layer_two_frame(header, 417) * 7
        self.assertAlmostEqual(mp3.frame_duration(data), 7 * 1152 / 44100, places=6)

    def test_junk_before_the_first_frame_is_skipped(self):
        data = b"ID3" + bytes([4, 0, 0, 0, 0, 0, 0]) + frame(V1_L3_128_44100) * 5
        self.assertAlmostEqual(mp3.frame_duration(data), 5 * 1152 / 44100, places=6)

    def test_a_truncated_frame_is_not_counted(self):
        whole = frame(V1_L3_128_44100) * 3
        data = whole + V1_L3_128_44100 + bytes(100)
        self.assertAlmostEqual(mp3.frame_duration(data), 3 * 1152 / 44100, places=6)

    def test_nothing_that_parses_is_zero(self):
        self.assertEqual(mp3.frame_duration(b""), 0.0)
        self.assertEqual(mp3.frame_duration(b"not an mp3 at all"), 0.0)


class DurationOfTest(unittest.TestCase):
    def setUp(self):
        handle, self.path = tempfile.mkstemp(suffix=".mp3")
        os.close(handle)
        self.addCleanup(os.unlink, self.path)

    def test_reads_only_the_requested_range(self):
        first = frame(V1_L3_128_44100) * 9
        second = frame(V1_L3_128_44100) * 4
        with open(self.path, "wb") as handle:
            handle.write(first + second)
        self.assertAlmostEqual(mp3.duration_of(self.path, 0, len(first)), 9 * 1152 / 44100, places=6)
        self.assertAlmostEqual(
            mp3.duration_of(self.path, len(first), len(second)), 4 * 1152 / 44100, places=6)

    def test_a_missing_file_answers_zero_instead_of_raising(self):
        self.assertEqual(mp3.duration_of(os.path.join(os.path.dirname(self.path), "gone.mp3")), 0.0)

    def test_the_same_range_is_parsed_once(self):
        with open(self.path, "wb") as handle:
            handle.write(frame(V1_L3_128_44100) * 3)
        size = os.path.getsize(self.path)
        calls = []
        original = mp3.frame_duration

        def counting(data):
            calls.append(len(data))
            return original(data)

        mp3.frame_duration = counting
        self.addCleanup(setattr, mp3, "frame_duration", original)
        first = mp3.duration_of(self.path, 0, size)
        second = mp3.duration_of(self.path, 0, size)
        # A seek asks for the same ranges again; re-reading hundreds of them is
        # what the memo is for.
        self.assertEqual(first, second)
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
