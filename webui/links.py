"""The table that ties the React app's paths to the Flask routes that answer them.

The frontend and the backend only meet at URLs, so a renamed route is invisible
until someone opens the page. This module keeps the contract in one place:
``API_PATHS`` lists the paths the app calls, ``resolve`` says which endpoint
serves one, and ``tests/test_links.py`` fails when the two sides drift apart —
either a path the frontend calls that no route serves, or a route nobody calls.

A path is written the way Flask writes it (``<job_id>``), not the way the
frontend builds it (``${encodeURIComponent(id)}``); ``tests/test_links.py``
normalises the frontend's template literals before comparing.
"""

from __future__ import annotations

from typing import Iterable

#: Paths the React app calls, grouped by the module that owns them.
API_PATHS: dict[str, tuple[str, ...]] = {
    "auth": (
        "/api/auth/login",
        "/api/auth/logout",
        "/api/auth/me",
        "/api/auth/password",
        "/api/admin/users",
        "/api/admin/users/<user_id>",
    ),
    "shell": ("/api/bootstrap",),
    # The updater: the app asks which build is published here and downloads it
    # from the same server, so a sideloaded APK can update itself.
    "app": (
        "/api/app/apk/<name>",
        "/api/app/version",
    ),
    "jobs": (
        "/api/jobs",
        "/api/jobs/<job_id>",
        "/api/jobs/<job_id>/chapters",
        "/api/jobs/<job_id>/chapters/<int:n>/log",
        "/api/jobs/<job_id>/resume",
        "/api/jobs/<job_id>/rules",
        "/api/jobs/<job_id>/state",
        "/api/jobs/<job_id>/stop",
        "/api/jobs/<job_id>/stream",
    ),
    "library": (
        "/api/library",
        "/api/library/books/<book_id>",
        "/api/library/collections",
        "/api/library/collections/<int:collection_id>",
        "/api/library/collections/<int:collection_id>/books",
        "/api/library/continue",
        "/api/library/items",
        "/api/library/scan",
        "/api/library/search",
        "/api/library/status",
    ),
    "books": (
        "/api/books/cover",
        "/api/books/preview",
    ),
    "reader": (
        "/api/reader/annotations",
        "/api/reader/chapter",
        "/api/reader/doc",
        "/api/reader/lookup",
        "/api/reader/meta",
        "/api/reader/search",
        "/api/reader/state",
        "/api/reader/toc",
        "/api/reading/stats",
        "/api/reading/sync",
    ),
    "tts": (
        "/api/tts",
        "/api/tts/cache/chapters",
        "/api/tts/chapter-audio",
        "/api/tts/cache/clear",
        "/api/tts/cache/delete",
        "/api/tts/cache/delete-range",
        "/api/tts/cache/inspect",
        "/api/tts/cache/start",
        "/api/tts/cache/status",
        "/api/tts/cache/stop",
        "/api/tts/offline/build",
        "/api/tts/offline/build/stop",
        "/api/tts/offline/chapter",
        "/api/tts/offline/clear",
        "/api/tts/offline/manifest",
        "/api/tts/offline/packs",
        "/api/tts/offline/status",
        "/api/tts/stream",
        "/api/tts/voices",
        "/api/tts/voices/custom",
        "/api/tts/voices/custom/<voice_id>",
    ),
    "config": (
        "/api/config",
        "/api/config/keys",
        "/api/config/keys/providers",
        "/api/config/keys/providers/<name>",
        "/api/config/models",
        "/api/config/settings",
        "/api/config/test-discord",
    ),
    "media": (
        "/api/illustrations",
        "/api/music",
        "/api/music/<track_id>",
        "/api/music/bulk-delete",
        "/api/music/import",
        "/api/music/import/<job_id>",
        "/api/music/upload",
    ),
}


def all_paths() -> list[str]:
    """Every path in the table, in a stable order."""
    return [path for group in API_PATHS.values() for path in group]


def resolve(path: str, url_map: Iterable) -> str | None:
    """Return the endpoint that serves ``path``, or ``None`` when nothing does.

    ``url_map`` is ``flask.Flask.url_map``; its ``iter_rules()`` yields the
    routes, and the static file route is skipped.
    """
    rules = url_map.iter_rules() if hasattr(url_map, "iter_rules") else url_map
    for rule in rules:
        if getattr(rule, "endpoint", None) == "static":
            continue
        if rule.rule == path:
            return rule.endpoint
    return None
