"""The per-process half of ``tools/qa/mem_report.py`` (``--pid``).

A process can hold gigabytes of *commit* while its working set is tiny, and the
machine then fails allocations because commit is charged against RAM + pagefile
before any of it is ever written. SignalRgb.exe is the worked example on this
machine: 13.8 GB commit, 880 MB resident, pagefile 4 % used.

The walker needs Windows and a live process, so the tests pin the formatting
layer instead: which bucket a region falls into, and that the report separates
private/mapped/image commit and says out loud how much of the commit is
untouched (that line is the whole answer to "why is a small app eating my
commit limit").
"""

import importlib.util
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MB = 1024 * 1024

spec = importlib.util.spec_from_file_location(
    "mem_report", os.path.join(ROOT, "tools", "qa", "mem_report.py"))
mem_report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mem_report)


class TestRegionBuckets(unittest.TestCase):
    def test_each_region_lands_in_exactly_one_bucket(self):
        sizes = [4 * 1024, 100 * 1024, 2 * MB, 40 * MB, 500 * MB]
        buckets = mem_report.region_buckets(sizes)
        self.assertEqual(buckets["under 64 kB"], 4 * 1024)
        self.assertEqual(buckets["64 kB - 1 MB"], 100 * 1024)
        self.assertEqual(buckets["1 - 16 MB"], 2 * MB)
        self.assertEqual(buckets["16 - 256 MB"], 40 * MB)
        self.assertEqual(buckets["over 256 MB"], 500 * MB)
        self.assertEqual(sum(buckets.values()), sum(sizes))

    def test_empty_input_is_all_zero(self):
        self.assertEqual(sum(mem_report.region_buckets([]).values()), 0)


class TestRegionReport(unittest.TestCase):
    def rows(self):
        return [
            (8 * MB, "private", "rw", 0x1000),
            (8 * MB, "private", "rw", 0x1000),
            (32 * MB, "private", "rw", 0x2000),
            (4 * MB, "mapped", "r", 0x3000),
            (2 * MB, "image", "rx", 0x4000),
        ]

    def test_it_separates_private_mapped_and_image(self):
        text = mem_report.region_report(1234, "Big.exe", 48 * MB, 6 * MB, self.rows())
        self.assertIn("pid 1234 Big.exe", text)
        squashed = " ".join(text.replace(",", "").split())
        self.assertIn("private 48 MB over 3 regions", squashed)
        self.assertIn("mapped 4 MB over 1 regions", squashed)
        self.assertIn("image 2 MB over 1 regions", squashed)
        # two regions share one base, the 32 MB one is its own allocation
        self.assertIn("2 distinct", text)

    def test_it_says_how_much_commit_was_never_touched(self):
        rows = [(8 * 1024 * MB, "private", "rw", 0x1000)]
        text = " ".join(mem_report.region_report(
            1234, "Big.exe", 8192 * MB, 880 * MB, rows).split())
        self.assertIn("untouched: 7,312 MB", text)
        self.assertIn("commit limit", text)

    def test_a_fully_resident_process_gets_no_untouched_line(self):
        rows = [(8 * 1024 * MB, "private", "rw", 0x1000)]
        text = " ".join(mem_report.region_report(
            1234, "Big.exe", 8192 * MB, 8190 * MB, rows).split())
        self.assertNotIn("untouched:", text)

    def test_an_unreadable_process_is_reported_not_crashed(self):
        text = mem_report.region_report(4, "System", 10 * MB, 10 * MB, [])
        self.assertIn("no readable regions", text)


if __name__ == "__main__":
    unittest.main()
