"""A small sliding window for the endpoints worth protecting.

In memory on purpose: the app is a single process on one machine, and a rate
limit that survives a restart is not worth a file. The login endpoint is the one
that matters (password guessing); the rest keeps a runaway client from filling
the log or starting fifty jobs.
"""

from __future__ import annotations

import threading
import time

_LOCK = threading.Lock()
_HITS: dict[tuple[str, str], list[float]] = {}

#: Sweep forgotten addresses once this many are remembered.
_MAX_KEYS = 1000

#: (limit, window seconds) per rule name.
RULES: dict[str, tuple[int, int]] = {
    "login": (5, 300),
    "write": (120, 60),
    "tts": (180, 60),
}


def _key(rule: str, who: str) -> tuple[str, str]:
    return (rule, who or "?")


def hit(rule: str, who: str) -> tuple[bool, int]:
    """Record one attempt. Returns ``(allowed, retry_after_seconds)``.

    The attempt is recorded even when it is refused: a client that keeps hammering
    a locked endpoint must stay locked out, not be let in as soon as the window
    slides one millisecond.
    """
    limit, window = RULES.get(rule, RULES["write"])
    now = time.monotonic()
    key = _key(rule, who)
    with _LOCK:
        stamps = [t for t in _HITS.get(key, []) if now - t < window]
        stamps.append(now)
        # The newest limit+1 decide; a flood must not grow the list without end.
        stamps = stamps[-(limit + 1):]
        if len(_HITS) > _MAX_KEYS:
            _drop_stale(now)
        _HITS[key] = stamps
        if len(stamps) <= limit:
            return True, 0
        retry = max(1, int(window - (now - stamps[0])) + 1)
        return False, retry


def _drop_stale(now: float) -> None:
    """Forget addresses with nothing left in their window (holds ``_LOCK``)."""
    for key in list(_HITS):
        window = RULES.get(key[0], RULES["write"])[1]
        if now - _HITS[key][-1] >= window:
            del _HITS[key]


def reset(rule: str | None = None, who: str | None = None) -> None:
    """Forget the recorded attempts (tests, and a successful login)."""
    with _LOCK:
        if rule is None:
            _HITS.clear()
            return
        for key in list(_HITS):
            if key[0] == rule and (who is None or key[1] == who):
                del _HITS[key]
