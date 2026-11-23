"""Cloned voices on the warm engine: enrol on load, add one, remove one.

Split out of ``engine.py`` so the wrapper keeps its size (and because the clip
rules themselves already live in ``voicestore``): this file is the bridge, and
it is the only place that knows both the model object and the voice list.
"""

from __future__ import annotations

import logging

from . import voicestore

#: The preset a fresh install reads with. Removing the last clone while it was
#: the default must not leave the reader pointing at a voice that is gone.
PREFERRED_VOICE = "Ngọc Huyền"


class CustomVoiceMixin:
    """Part of ``TTSEngine`` — cloning needs a warm ``self._tts``."""

    def _custom_voice_entries(self, tts) -> list:
        """Enrol every stored clone; a clip the model rejects is skipped."""
        entries = []
        for item in voicestore.list_voices():
            try:
                tts.add_voice(item["id"], voicestore.voice_path(item["id"]),
                              denoise=False, description=item["label"])
            except (OSError, ValueError, RuntimeError) as exc:
                logging.warning("TTS: custom voice %s skipped: %s", item["id"], exc)
                continue
            entries.append(self._custom_entry(item))
        return entries

    @staticmethod
    def _custom_entry(item: dict) -> dict:
        """A stored clone, shaped like a preset so the picker needs no branch."""
        return {
            "id": item["id"],
            "label": item["label"],
            "desc": f"Giọng của bạn · {item['seconds']:.1f} s mẫu",
            "gender": None,
            "region": None,
            "style": None,
            "custom": True,
            "seconds": item["seconds"],
        }

    def add_custom_voice(self, label: str, payload: bytes) -> dict:
        """Clone a voice from an upload and make it selectable immediately.

        Enrollment runs on the warm engine under the synthesis lock: it is the
        same model, and a half-enrolled voice must not race a render.
        """
        with self._state_lock:
            tts, ready = self._tts, self.state == "ready"
        if not ready or tts is None:
            raise RuntimeError(f"tts not ready (state={self.state})")

        def enroll(voice_id, path):
            with self._lock:
                tts.add_voice(voice_id, path, denoise=False, description=label)

        item = voicestore.add_voice(
            label, payload, enroll,
            unenroll=lambda old: self._drop_voice(tts, old),
        )
        with self._state_lock:
            self.voices = [v for v in self.voices if v["id"] != item["id"]]
            self.voices.append(self._custom_entry(item))
        logging.info("TTS: cloned voice '%s' (%s)", item["label"], item["id"])
        return item

    def remove_custom_voice(self, voice_id: str) -> dict:
        """Delete a clone. Its rendered audio stays cached: deleting a voice must
        not be able to fail halfway through a 19 GB store."""
        with self._state_lock:
            tts = self._tts
        item = voicestore.remove_voice(
            voice_id,
            unenroll=(lambda vid: self._drop_voice(tts, vid)) if tts is not None else None,
        )
        with self._state_lock:
            self.voices = [v for v in self.voices if v["id"] != voice_id]
            if self.default_voice == voice_id:
                ids = [v["id"] for v in self.voices]
                self.default_voice = (
                    PREFERRED_VOICE if PREFERRED_VOICE in ids else (ids[0] if ids else None)
                )
        return item

    def _drop_voice(self, tts, voice_id: str) -> None:
        """Unenrol on the model; a voice it never loaded is not an error."""
        with self._lock:
            try:
                tts.remove_voice(voice_id)
            except (KeyError, ValueError, RuntimeError):
                pass
