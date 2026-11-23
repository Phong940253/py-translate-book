"""Text splitting and timing guards for read-aloud.

A chapter is sliced into sentences small enough for the model, and every
piece is checked for the failure modes seen in practice: audio shorter than the
text can be, and an answer that quietly repeats the previous copy."""
import io
import re
import struct
import wave


_CHUNK_CHARS = 180

MAX_TEXT = 6000

_SAMPLE_RATE = 48_000

_GAP_SECS = 0.12           # silence between synthesized pieces: _to_wav bakes it

_PARALLEL_MIN_CHARS = 1200

_AUTO_CHARS_FOR_THREE = 4000

_AUTO_WORKERS_CAP = 3

_CACHE_MAX_ENTRIES = 64

_CACHE_MAX_BYTES = 64 * 1024 * 1024   # cap the synthesis LRU at 64 MB

_SPLIT_RX = re.compile(r"(?<=[.!?…:])\s+|(?<=[。！？；])|(?<=[,;])\s+")

def split_for_tts_seg(text: str, limit: int = _CHUNK_CHARS):
    """[(piece, start, end)] — synthesis pieces with offsets into the
    collapsed text (trim-adjusted), same cut algorithm as split_for_tts.

    Positions come from finditer spans: re.split would discard the matched
    separators and shift every later offset."""
    text = _collapse(text)
    if not text:
        return []
    spans, pos = [], 0
    for m in _SPLIT_RX.finditer(text):
        spans.append((pos, m.start()))
        pos = m.end()
    spans.append((pos, len(text)))

    out = []
    for s0, s1 in spans:
        raw = text[s0:s1]
        work = raw.strip()
        if work:
            base = s0 + (len(raw) - len(raw.lstrip()))
            w, W = 0, len(work)
            while True:
                if W - w <= limit:
                    sub = work[w:]
                    lead = len(sub) - len(sub.lstrip())
                    sub = sub.strip()
                    if sub:
                        out.append((sub, base + w + lead, base + w + lead + len(sub)))
                    break
                cut = work.rfind(" ", w, w + limit)
                if cut < w + limit // 2:
                    cut = w + limit
                sub = work[w:cut]
                lead = len(sub) - len(sub.lstrip())
                sub = sub.strip()
                if sub:
                    out.append((sub, base + w + lead, base + w + lead + len(sub)))
                w = cut
    return out

def split_for_tts(text: str, limit: int = _CHUNK_CHARS):
    """Split into synthesis-sized pieces, breaking on sentence/punctuation."""
    return [p for p, _, _ in split_for_tts_seg(text, limit)]

_GUARD_SEC_PER_CHAR = 0.065

_GUARD_OVERHEAD = 0.3

_GUARD_FLOOR = 0.75

# Lower bound for a complete reading (see _suspiciously_short): measured
# truncated takes are 0.06-0.11 s/syllable, healthy ones 0.16 and up. 0.10
# rather than 0.12 because a number-heavy short line reads fast by nature
# ("Năm 2007," is 7 syllables in 0.80 s = 0.114) and must not be re-rendered.
_GUARD_MIN_SEC_PER_UNIT = 0.10

_GUARD_MIN_FLOOR = 0.35

# A complete reading ends on a silence tail. Measured over one cached chapter
# (91 pieces): 89 end with 0.23-0.50 s of silence, the two the model cut short
# end with 0.042 s and 0.047 s. The rate floor above cannot see those, because
# 1.68 s for ten syllables is fast rather than impossible.
_CLIP_TAIL_SEC = 0.10

_CLIP_PEAK = 0.02              # "still talking" amplitude, float32 -1..1

_MIN_AUDIO_SEC = 0.05          # model output below this is effectively empty

_SILENCE_SEC_PER_CHAR = 0.05   # reading pace for unreadable text

_SILENCE_MIN = 0.4             # even a single "？" holds the line briefly

_DIGIT_RUN = re.compile(r"\d+")

def _digits_spoken(run: str) -> int:
    """Syllables a digit run takes when read out loud.

    "208" is not three characters of speech: a chapter about the class 208 says
    "hai trăm lẻ tám" (four syllables), and "2024" is read as a year."""
    n = len(run)
    if n == 1:
        return 1
    if n == 2:
        return 2
    if n == 3:
        return 4
    return n + 2

def _spoken_units(part: str) -> int:
    """Syllables the model has to pronounce (Vietnamese is ~1 per word)."""
    units, pos = 0, 0
    part = part or ""
    for m in _DIGIT_RUN.finditer(part):
        units += len(re.findall(r"[^\W\d_]+", part[pos:m.start()], re.UNICODE))
        units += _digits_spoken(m.group())
        pos = m.end()
    units += len(re.findall(r"[^\W\d_]+", part[pos:], re.UNICODE))
    return units

def _spoken_chars(part: str) -> int:
    """Character count with every digit run expanded to its spoken form.

    The guard below uses seconds-per-character, so a run of digits that reads
    as four syllables while occupying three characters makes a perfectly normal
    render look like a repeat. Chapter 116 of 都重生了谁谈恋爱啊 ("Mong 208 sẽ tồn
    tại mãi mãi") lost its last two words that way."""
    part = part or ""
    extra = 0
    for m in _DIGIT_RUN.finditer(part):
        spoken = {1: 3, 2: 8}.get(len(m.group()), 5 * len(m.group()))
        extra += spoken - len(m.group())
    return len(part) + extra

def _suspects_extra_copy(part: str, seconds: float) -> bool:
    """True when *seconds* of audio for *part* is long enough that the model
    very likely repeated a phrase the text does not repeat (extra copy ≈
    +0.9–1.3 s). Used to re-synthesize a suspect piece once."""
    if seconds <= 0:
        return False
    expected = max(_spoken_chars(part) * _GUARD_SEC_PER_CHAR + _GUARD_OVERHEAD,
                   _GUARD_FLOOR)
    return seconds > expected

def _suspiciously_short(part: str, seconds: float) -> bool:
    """True when *seconds* cannot be a full reading of *part*.

    The model sometimes stops after the first few syllables and returns a take
    that ends mid-sentence: "Bóng đèn ở 208 sửa xong chưa?" came back as 0,56 s
    of audio, so the reader heard "… hai trăm lẻ tám sửa xong" and lost the
    question. Such a take is never "too long", so the repeat guard above never
    looks at it and it is cached as if it were fine.

    The floor is measured, not guessed: healthy pieces of these books read at
    0,16 s/syllable median (0,23–0,34 for number-heavy lines) while truncated
    takes sit at 0,06–0,11, so anything under 0,10 s/syllable lost words.
    """
    if seconds <= 0:
        return False
    units = _spoken_units(part)
    if not units:
        return False
    return seconds < max(units * _GUARD_MIN_SEC_PER_UNIT, _GUARD_MIN_FLOOR)

def _ends_abruptly(audio, sr) -> bool:
    """True when a take stops without the silence tail a reading ends on.

    Chapter 151 of 都重生了谁谈恋爱啊 lost "chưa?" to a take that ran 1.68 s for
    ten syllables — fast enough to look plausible, but its last 100 ms are as
    loud as the middle of the sentence: the talker was cut off mid syllable.
    Silence-only pieces (unreadable text, test stubs) never count as clipped.
    """
    import numpy as np

    tail = int(_CLIP_TAIL_SEC * float(sr or 0))
    if tail <= 0:
        return False
    samples = np.asarray(audio, dtype=np.float32)
    if samples.size <= tail:
        return False
    return float(np.max(np.abs(samples[-tail:]))) > _CLIP_PEAK

def _take_is_whole(part: str, audio, sr) -> bool:
    """True when *audio* is a usable reading of *part*: long enough, not a
    repeat, and ending on a silence tail instead of mid syllable."""
    secs = float(len(audio)) / float(sr or 1)
    return (secs >= _MIN_AUDIO_SEC
            and not _suspiciously_short(part, secs)
            and not _ends_abruptly(audio, sr))

def _retry_frame_cap(part: str):
    """Frame cap for a short piece the model is repeating.

    VieNeu v3 Turbo often fills the whole generation budget on very short
    clauses: "Đi thôi." comes back as "Đi thôi. Đi thôi." even though the
    model's own babble guard cannot see it (two speech bursts = two
    syllables, so ``bursts > syllables`` never fires).  Its generic cap is
    also generous enough to fit both copies.  Re-rendering with a tight cap
    based on the word count stops after the first copy while leaving normal
    pieces alone.  ``None`` means "not short enough to cap" — longer text
    keeps the normal retry path.
    """
    units = _spoken_units(part)
    if not units or units > 6:
        return None
    return max(10, min(24, 3 * units + 3))

def _infer_with_cap(tts, part: str, voice, max_new_frames):
    """``tts.infer`` with an optional frame cap.

    Test stubs and older TTS wrappers may not accept the keyword; fall back
    to their normal signature rather than failing the paragraph.
    """
    if max_new_frames is not None:
        try:
            return tts.infer(part, voice=voice,
                             max_new_frames=max_new_frames)
        except TypeError:
            pass
    return tts.infer(part, voice=voice)

def _to_wav(chunks, sample_rate: int) -> bytes:
    """Concatenate float32 waveforms (+ short gaps) into 16-bit mono WAV bytes."""
    import numpy as np

    gap = np.zeros(int(_GAP_SECS * sample_rate), dtype=np.float32)
    joined = []
    for i, wav in enumerate(chunks):
        if i:
            joined.append(gap)
        joined.append(np.asarray(wav, dtype=np.float32).reshape(-1))
    audio = np.concatenate(joined) if joined else np.zeros(0, dtype=np.float32)
    pcm = np.clip(audio, -1.0, 1.0)
    pcm = (pcm * 32767.0).astype("<i2")

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def _collapse(text: str) -> str:
    """One line, one space between words — what the model should read."""
    return re.sub(r"\s+", " ", text or "").strip()
