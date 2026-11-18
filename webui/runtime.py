"""Lazy accessors for the process-wide state created by ``webui.app``.

Route modules used to read module globals of ``webui.app``; that made every
route depend on the whole 2 400-line module and forced tests to patch attributes
on it. These accessors keep that behaviour (a patched ``webui.app.registry`` is
still what routes see) without the import cycle: ``webui.app`` imports the API,
the API imports this module, and the lookup happens at call time.
"""

from __future__ import annotations


def _app():
    from webui import app as module

    return module


def registry():
    return _app().registry


def library():
    return _app().LIBRARY


def project_root() -> str:
    return _app().PROJECT_ROOT


def dist() -> str:
    return _app().DIST


def illustration_dir() -> str:
    return _app().ILLUSTRATION_DIR


def illustration_exts() -> tuple:
    return _app().ILLUSTRATION_EXTS


def reading_stats_path() -> str:
    return _app().READING_STATS_PATH


def default_config_path() -> str:
    return _app().DEFAULT_CONFIG_PATH


def build_library(*args, **kwargs):
    """Library build, resolved late so patching ``webui.app.build_library`` works."""
    return _app().build_library(*args, **kwargs)


def get(name: str):
    """Resolve a shared service from ``webui.app`` at call time.

    Tests patch ``webui.app.core_runner`` / ``load_config`` / ``build_library``
    to keep the suite offline, so route modules must not bind those objects at
    import time.
    """
    return getattr(_app(), name)
