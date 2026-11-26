"""HTTP layer: one blueprint per area, registered by ``webui.app.create_app``."""

from webui.api import app_update, books, config, jobs, library, misc, reader, tts_offline

BLUEPRINTS = (jobs.bp, library.bp, reader.bp, books.bp, config.bp, misc.bp,
              tts_offline.bp, app_update.bp)


def register_all(app) -> None:
    for bp in BLUEPRINTS:
        app.register_blueprint(bp)
