"""The hygiene ratchet: today's numbers are the floor, never the target.

``tools/qa/hygiene.py`` measures a handful of quality counts (broad excepts,
print calls, undocumented modules, long functions, big modules). This test fails
when a change makes any of them worse, and tells you to re-run ``--write`` when
one gets better, so the improvement is locked in for the next change.
"""

from __future__ import annotations

import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools", "qa"))

import hygiene  # noqa: E402  (path inserted above)


class TestHygieneRatchet(unittest.TestCase):
    def test_no_metric_grew_since_the_baseline(self):
        self.assertTrue(os.path.exists(hygiene.BASELINE), "run tools/qa/hygiene.py --write")
        with open(hygiene.BASELINE, encoding="utf-8") as handle:
            baseline = json.load(handle)

        today = hygiene.measure()
        grew = {
            key: (baseline.get(key, 0), value)
            for key, value in today.items()
            if value > baseline.get(key, 0)
        }
        self.assertEqual(
            grew,
            {},
            f"these counts went up (baseline, now): {grew} — "
            "fix the code, not the baseline",
        )

    def test_the_baseline_covers_every_metric(self):
        with open(hygiene.BASELINE, encoding="utf-8") as handle:
            baseline = json.load(handle)
        today = hygiene.measure()
        self.assertEqual(sorted(baseline), sorted(today), "metrics changed; re-run --write")


if __name__ == "__main__":
    unittest.main()
