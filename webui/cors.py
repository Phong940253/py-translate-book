"""CORS for the Android app's own origin, and nothing else.

The Capacitor build serves the React bundle from ``https://localhost`` (bundled
assets, so the app opens with no network) while Flask runs on the LAN computer.
Every API call is therefore cross-origin, which a browser refuses without a
header — and the app cannot fall back to same-origin requests the way the web
build does.

Only the two origins the app itself uses are answered:

* ``https://localhost``    — Capacitor's default scheme on Android
* ``capacitor://localhost`` — the iOS/legacy scheme

A web page on the internet cannot forge an ``Origin`` header, and the LAN guard
in ``guards.py`` still decides who may talk to the server at all, so widening
this list would buy nothing. No credentials are allowed: the app uses the same
LAN role the browser does, and cookies stay out of it.

Preflight is answered here (204) *before* the guards: an OPTIONS request carries
no session and would otherwise be refused with the 403 meant for a stranger.
"""
from __future__ import annotations

import os

from flask import Response, request

APP_ORIGINS = frozenset(os.environ.get("PYTB_CORS_ORIGINS", "").split(",")) - {""} or frozenset({
    "https://localhost",
    "capacitor://localhost",
})

_METHODS = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
_HEADERS = "Content-Type, X-Requested-With"


def install(app) -> None:
    @app.before_request
    def _preflight():
        if request.method != "OPTIONS":
            return None
        origin = request.headers.get("Origin", "")
        if origin not in APP_ORIGINS:
            return None
        response = Response(status=204)
        _tag(response, origin)
        response.headers["Access-Control-Max-Age"] = "600"
        return response

    @app.after_request
    def _cors_headers(response):
        origin = request.headers.get("Origin", "")
        if origin in APP_ORIGINS:
            _tag(response, origin)
        return response


def _tag(response, origin: str) -> None:
    response.headers["Access-Control-Allow-Origin"] = origin
    response.headers["Access-Control-Allow-Methods"] = _METHODS
    response.headers["Access-Control-Allow-Headers"] = _HEADERS
    # One answer per origin, so a cache cannot hand it to another site.
    response.headers.add("Vary", "Origin")
