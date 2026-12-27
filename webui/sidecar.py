"""Reading the small JSON files that hold data nothing else can rebuild.

Highlights, bookmarks, reading time and the music list are all saved as
read-modify-write of one JSON file. Treating *any* read failure as "empty" made
the next save replace the file with only the new entry: an antivirus or a sync
client holding the file for a moment was enough to erase every note of a book.
Only a file that does not exist is empty.
"""

from __future__ import annotations

import json
import os
import shutil
import time

_READ_TRIES = 5


class SidecarUnreadable(OSError):
    """The file exists but cannot be read now; the caller must not overwrite it."""


def read_json(path: str, kind: type = dict, *, for_write: bool = False):
    """The parsed file, or ``None`` when there is nothing usable in it.

    ``kind`` is the expected top-level type (or a tuple of them). A file that is
    not that shape is corrupt; with ``for_write`` a copy is kept next to it
    first, because the caller is about to replace it.
    """
    last: OSError | None = None
    for attempt in range(_READ_TRIES):
        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
        except FileNotFoundError:
            return None
        except OSError as exc:  # locked for a moment (antivirus, sync client)
            last = exc
            time.sleep(0.05 * (attempt + 1))
            continue
        except (ValueError, RecursionError):
            break
        if isinstance(data, kind):
            return data
        break
    else:
        raise SidecarUnreadable(f"cannot read {os.path.basename(path)}: {last}") from last
    if for_write:
        _keep_copy(path)
    return None


def _keep_copy(path: str) -> None:
    """Keep a damaged file for manual recovery before it is replaced."""
    backup = f"{path}.corrupt-{time.time_ns()}"
    try:
        shutil.copy2(path, backup)
    except OSError as exc:
        raise SidecarUnreadable(
            f"cannot back up damaged {os.path.basename(path)}: {exc}") from exc
