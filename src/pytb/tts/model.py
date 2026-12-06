"""Where the read-aloud TTS graphs are loaded from.

ONNX Runtime 1.30 refuses external data that resolves *outside* the model
directory ("External data path escapes model directory"). HuggingFace's cache
layout does exactly that: ``snapshots/<rev>/vieneu_prefill.onnx`` and the
415 MB ``vieneu_backbone_shared.data`` it references are symlinks into two
different ``blobs/<xx>`` folders, so ``Vieneu()`` with no ``onnx_dir`` fails to
load — measured on a fresh process while the already-running WebUI (model in
memory) was still fine, i.e. **the next server restart would have lost
read-aloud**. The cure is ``paths.TTS_MODEL_DIR``: a dereferenced copy of the
snapshot, which loads in ~9 s.
"""

import logging
import os

from ..paths import TTS_MODEL_DIR


def onnx_dir(model_dir: str | None = None) -> str | None:
    """The local ONNX copy, or None when it is not there (env/tests override)."""
    directory = TTS_MODEL_DIR if model_dir is None else model_dir
    return directory if directory and os.path.isdir(directory) else None


def build_tts(model_dir: str | None = None):
    """One ``Vieneu`` instance; a pre-render worker gets its own."""
    from vieneu import Vieneu

    directory = onnx_dir(model_dir)
    if directory:
        return Vieneu(onnx_dir=directory)
    logging.warning(
        "TTS model not found at %s — loading it from the HuggingFace cache,"
        " which ONNX Runtime may refuse (see paths.TTS_MODEL_DIR)",
        TTS_MODEL_DIR,
    )
    return Vieneu()
