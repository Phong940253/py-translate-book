"""Find cached pieces the read-aloud repeat guard could have cut in the middle.

The guard re-renders a piece with a frame cap when the audio looks longer than
the text. If the estimate is wrong (numbers: "208" is three characters but four
syllables) the cap lands *inside* the sentence and the reader loses the tail.

The manifest stores no text, so this walks each bundle's JSON index, rebuilds the
pieces for the chapter's paragraphs and compares every piece that a cap could
have applied to (a digit run and at most six words under the old rule) against
the book's own median seconds-per-syllable. Everything below `RATE` (default
0.12 s/syllable, ~8 syllables/s) cannot be a full reading.

  python tools/tts/scan_cut_pieces.py            # report
  python tools/tts/scan_cut_pieces.py --out x.json
"""
import sys, os, json, hashlib, sqlite3, re
sys.path.insert(0, "src")
from pytb.paths import TTS_CACHE_DIR
from pytb.tts.split import split_for_tts_seg, _spoken_chars, _spoken_units

sys.path.insert(0, ".")
from webui.reader_book import parse_book

import os as _os
THRESH = float(_os.environ.get("RATE", "0.14"))
WORD = re.compile(r"[^\W\d_]+", re.UNICODE)
DIGITS = re.compile(r"\d+")

def old_cap_word_count(piece):          # the buggy cap used spaces/in-word letters
    return len(WORD.findall(piece))

def key(text):                           # cache.py: sha1 of the paragraph text
    return hashlib.sha1(text.encode("utf-8")).hexdigest()

con = sqlite3.connect(os.path.join(str(TTS_CACHE_DIR), "cache.sqlite3"))
rows = list(con.execute("select book, voice, ch, audio, sr from chapter"))

books, report = {}, []
STATS = {"items":0,"matched":0,"pieces":0,"digits":0,"capped":0}
RATES, candidates = {}, []
for book, voice, ch, audio, sr in rows:
    if book not in books:
        path = book if os.path.isabs(book) else os.path.join(os.getcwd(), book)
        try:
            books[book] = parse_book(path)
        except Exception as e:
            books[book] = None
            print("cannot open", book, e)
    doc = books[book]
    if doc is None:
        continue
    base = (audio or "").replace("\\", "/")
    if base.endswith(".mp3"):
        base = base[:-4]
    jf = os.path.join(str(TTS_CACHE_DIR), base + ".json")
    try:
        index = json.load(open(jf, encoding="utf-8"))
    except (OSError, ValueError):
        continue
    items = doc.chapter(ch)["items"]
    for it in items:
        text = it.get("text") or ""
        if not text.strip():
            continue
        STATS["items"] += 1
        entry = index["items"].get(key(text))
        if not entry:
            continue
        STATS["matched"] += 1
        parts = entry.get("parts") or []
        STATS["pieces"] += len(parts)
        for (piece, _s, _e), part in zip(split_for_tts_seg(text), parts):
            if not DIGITS.search(piece):
                continue
            STATS["digits"] += 1
            if old_cap_word_count(piece) > 6:      # old code returned None → no cap
                continue
            STATS["capped"] += 1
            secs = part[2] / float(sr or 48000)
            units = _spoken_units(piece)
            if units >= 2:
                RATES.setdefault((book, voice), []).append(secs / units)
            candidates.append((book, ch, voice, secs, units, piece))

import statistics
for (b,v), rs in RATES.items():
    RATES[(b,v)] = statistics.median(rs)
for book, ch, voice, secs, units, piece in candidates:
    rate = secs / units
    if rate < THRESH:
        report.append((book, ch, voice, round(secs, 2), round(units * RATES[(book, voice)], 2), round(rate, 3), piece[:50]))
import os as _os
THRESH = float(_os.environ.get("RATE", "0.14"))
print("median s/syllable:", {k: round(v, 3) for k, v in RATES.items()})
print(f"cached chapters: {len(rows)}  items={STATS['items']} matched={STATS['matched']} pieces={STATS['pieces']} with_digits={STATS['digits']} capped={STATS['capped']} suspicious={len(report)}")
seen = {}
for book, ch, voice, secs, need, units, piece in report:
    seen.setdefault((book, voice), set()).add(ch)
for (book, voice), chs in seen.items():
    print(f"{len(chs):4d} chapters  {voice}  {book}")
for row in report[:14]:
    print("  ch%-4d %5.2fs vs %5.2fs  %.3f s/syl  %r" % (row[1], row[3], row[4], row[5], row[6]))
json.dump({f"{b}\x00{v}": sorted(c) for (b, v), c in seen.items()},
          open(".tmp/tts_cut_chapters.json", "w"), ensure_ascii=False)
