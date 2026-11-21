
import logging


LABEL_MAX_LEN_OVERRIDES = {
    "INPUT_CHUNK": 500,
    "AI_RESPONSE": 9999999,
}

#: Receives the *untruncated* text of every model request and answer.
#:
#: The job log is the wrong place for it: INFO never reaches the web worker's
#: log (its root handler sits at WARNING), the preview below is cut at 1000
#: chars, and a 670-chapter book would bury every warning under megabytes of
#: prompts. Judging "did the model translate chapter 371 well?" needs the whole
#: input and the whole answer side by side, per chapter — so the worker installs
#: a sink that files them under ``<job_id>.ch/<nnnn>.io.log`` and nothing is
#: added to the shared log. ``None`` (CLI, tests) means "log as before".
_TEXT_SINK = None


def set_text_sink(sink):
    """Install (or clear, with ``None``) the full-text sink for model I/O."""
    global _TEXT_SINK
    _TEXT_SINK = sink


def _emit_full_text(label: str, text: str) -> None:
    sink = _TEXT_SINK
    if sink is None:
        return
    try:
        sink(label, text)
    except (OSError, ValueError, TypeError):
        # Diagnostics must never break a translation.
        return


def log_text(label: str, text: str, max_len: int = 1000):
    """
    Log text safely without flooding log file.
    """
    _emit_full_text(label, text if isinstance(text, str) else str(text))
    if not text:
        logging.info(f"{label}: <EMPTY>")
        return

    max_len = LABEL_MAX_LEN_OVERRIDES.get(label, max_len)

    if len(text) <= max_len:
        preview = text
    else:
        marker = " ...[TRUNCATED MIDDLE]... "
        available = max_len - len(marker)

        # If max_len is too small, keep a compact marker-only preview.
        if available <= 0:
            preview = marker.strip()
        else:
            head_len = max(1, available // 2)
            tail_len = max(1, available - head_len)
            preview = f"{text[:head_len]}{marker}{text[-tail_len:]}"

    logging.info(f"{label} ({len(text)} chars):\n{preview}")


def log_consistency_event(event: str, details: str | None = None):
    if details:
        logging.info(f"CONSISTENCY::{event}: {details}")
        return

    logging.info(f"CONSISTENCY::{event}")