"""Drop reading-statistics devices that only ever held noise.

The server keeps one aggregate per browser (`cache/reading_stats.json`). Every
end-to-end test run and smoke check registers a fresh device and posts a few
seconds, so the file fills with entries that belong to nobody: after 73 devices,
62 of them held under a minute in total. They do not add much time, but they add
a book entry per card, which is what the account view merges.

Only provable noise is removed: a device with less than one minute in total, at
most one day and at most one book. Anything a person could have read survives.
Per-chapter repair (chapters inflated by the idle bug) belongs to the device,
because that is the only place the chapter detail still exists — see
`sanitizeStats` in `frontend/src/lib/readingStatsCore.mjs`.

Usage:
    python tools/stats/clean_reading_stats.py            # report only
    python tools/stats/clean_reading_stats.py --apply    # rewrite the file
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time

SUSPECT_SECONDS = 60.0


def _root() -> str:
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def stats_path() -> str:
    sys.path.insert(0, os.path.join(_root(), "src"))
    from pytb import paths  # noqa: PLC0415 - path of the runtime file lives there

    return paths.READING_STATS_PATH


def _total(device: dict) -> float:
    books = device.get("books") or {}
    return float(sum(float(book.get("seconds") or 0) for book in books.values()))


def is_noise(device: dict) -> bool:
    books = device.get("books") or {}
    days = device.get("days") or {}
    return _total(device) < SUSPECT_SECONDS and len(books) <= 1 and len(days) <= 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="rewrite the file")
    parser.add_argument("--path", default="", help="override the stats file")
    args = parser.parse_args(argv)

    path = args.path or stats_path()
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    devices = data.get("devices")
    if not isinstance(devices, dict):
        print("not a stats file:", path)
        return 1

    keep = {name: dev for name, dev in devices.items() if not is_noise(dev)}
    dropped = sorted(set(devices) - set(keep), key=lambda name: _total(devices[name]))
    seconds_dropped = sum(_total(devices[name]) for name in dropped)

    print(f"{len(devices)} device(s) -> keep {len(keep)}, drop {len(dropped)}")
    print(f"time removed: {seconds_dropped:.0f}s ({seconds_dropped / 60:.1f} min)")
    for name in sorted(keep, key=lambda n: -_total(keep[n]))[:5]:
        dev = keep[name]
        print(f"  keep {name[:12]} {_total(dev):9.0f}s books={len(dev.get('books') or {})}")
    if not dropped:
        print("nothing to do")
        return 0
    if not args.apply:
        print("dry run - pass --apply to rewrite")
        return 0

    backup = path + ".bak-" + time.strftime("%Y%m%d-%H%M%S")
    shutil.copy2(path, backup)
    data["devices"] = keep
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False)
    os.replace(tmp, path)
    print("backup:", backup)
    print("rewritten:", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
