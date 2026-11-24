# py-translate-book

A **local** EPUB translator (e.g. to Vietnamese, or any language pair) powered by
LLMs (OpenAI / Google Gemini / WebAI local proxy). Includes a **Flask management
web UI** (local-only) for realtime progress, a book library, resume/checkpoint,
editing `config.yaml`, and browsing illustrations.

> Everything runs **on your machine**. The web UI only binds `127.0.0.1:5000` and
> has **no login**. Do not expose it to the public internet unless you accept the
> security responsibility.

---

## Features

- **Translate EPUB** without ever sending HTML to the model: the chapter is cut
  into numbered text lines (`**1** first piece`, `**2** second piece`) and put
  back into the untouched markup by number. Missing/extra/duplicate ids are
  detected and retried, so a chapter can never be silently corrupted; set
  `translation.segment_translation.enabled: false` for the legacy raw-HTML
  chunk pipeline.
- **Multiple engines**: `openai`, `gemini`, `webai` (local proxy), plus any
  **OpenAI-compatible provider** (Groq, DeepSeek, OpenRouter, Ollama, …) added
  purely via config (`type: openai_compatible`).
- **Per-job model override**: optional `Model` field on the create-job form
  (blank = engine default). The dropdown **fetches the live model list from the
  provider** (with a "custom model" input and a refresh button); if the
  provider is offline it falls back to the static config `models:` list.
- **API Keys page** (`/config/keys`): paste/update each provider's key through
  a form, with base URL + model — no manual `config.yaml` editing. It also
  manages the `models:` suggestion list (textarea, one per line) with a
  **"Fetch from provider"** button, and lets you **add / remove**
  OpenAI-compatible providers from the UI.
- **Settings page** (`/config/settings`): form-based (GUI) editor for the
  translation / segment mode / illustration / consistency / Discord settings —
  API keys stay on the API Keys page.
- **Checkpoint / resume**: an interrupted job can continue from the last completed chapter.
- **Consistency**: extracts translation rules (forms of address, **character
  relationships** — parent/child, spouses, neighbours, close friends,
  childhood sweethearts, lovers, … — and proper names) to stay consistent
  across chapters. Stored in `*.rules.json` and hand-editable.
- **Illustration** (optional): generates illustrations into `images/generated`.
- **Discord notifications**: ping when a job finishes (+ chunk/file stats).
- **Web UI**: dashboard, job creation, realtime log (SSE), book library, chapter
  preview, resume, `config.yaml` editor (API keys masked), Discord test, image gallery.
- **Offline tests**: a `unittest` suite that costs no AI tokens.

---

## How a chapter is translated (segment mode)

The model never sees your HTML. A chapter is cut into **numbered text
segments** and sent as a numbered list:

```
**1** first piece of text
**2** second piece of text
```

The model must return the same numbered list, one line per number, same count.
JSON (`{"segments":[{"id":1,"text":"..."}]}`) is still accepted, but the
numbered list is what models reproduce most reliably — it is shorter, and a lost
line is obvious. Every answer is validated before anything is written:

- **missing number, or fewer lines than requested** → only those segments are
  re-requested
- **extra / duplicate / renumbered line** → reported in the log, never written
- **empty value or HTML inside a value** → that segment is re-requested
- pinyin names and word-by-word Hán-Việt calque are still rejected per segment
  (same guards as before), and the retry points at the offending names/markers
- a segment that is still **more than 20 % Chinese** (share of its own visible
  characters, `translation.max_cjk_ratio`) is rejected and re-requested — this is
  what catches a model that translates the first clause of a paragraph and
  leaves the rest in Chinese, a residue small enough to slip past the old
  source-relative budget. A handful of kept characters (a book title, `第250章`)
  is below the 4-character floor and is not retried

Then the translated text is substituted back into the stored markup, so tags,
attributes, `koboSpan` ids, illustrations and `<script>`/`<style>` blocks cannot
change. Requests are capped at **2000 source characters** and 80 segments by
default (`translation.segment_translation`, and per job on the create-job form,
field *Request size (characters)*). A segment that keeps failing (or a model
that keeps dropping the numbers) is handed to the old chunk pipeline, which
retries it as plain text — so a job always progresses, and the per-segment retry
count is bounded (no endless loop).

Illustration generation is skipped in segment mode (set
`translation.segment_translation.enabled: false` to use it).

---

## Requirements

- **Python >= 3.10**
- pip packages listed in `requirements.txt`

---

## Installation

```bat
# 1) (recommended) create an env
conda create -n translate-book python=3.11 -y
conda activate translate-book

# or venv:
python -m venv .venv
.venv\Scripts\activate

# 2) install dependencies
pip install -r requirements.txt
```

## Configuration

`config.yaml` is **git-ignored** (it holds your API keys). Copy the template:

```bat
cp config.example.yaml config.yaml
```

**Easiest way to fill in keys — the web UI form:**

```bat
python -m webui.app        # open http://127.0.0.1:5000 → tab "API Keys"
```

The **API Keys** page shows one card per provider (openai, gemini, webai,
groq, deepseek, openrouter, ollama, …). Paste a key and hit Save — a blank
field keeps the existing key, and `.bak` backups are made automatically. You
never have to edit YAML by hand.

### Provider schema

```yaml
openai:
  api_key: "sk-..."        # required
  model: gpt-5.4-mini      # optional default model for the openai engine
  models: [gpt-5.5, gpt-5.4-mini, ...]   # optional dropdown suggestions
gemini:
  api_key: "AIza..."
  model: gemini-3.5-flash-lite
  analysis_model: gemini-3.5-flash-lite
  models: [...]
webai:
  base_url: "http://localhost:6969"   # local proxy address
  model: "gemini-flash"               # forwarded verbatim to your server
# OpenAI-compatible providers — add any section with `type: openai_compatible`
groq:
  type: openai_compatible
  base_url: https://api.groq.com/openai/v1
  model: openai/gpt-oss-120b
  api_key: "gsk_..."
deepseek:
  type: openai_compatible
  base_url: https://api.deepseek.com
  model: deepseek-v4-flash
  api_key: ""
ollama:
  type: openai_compatible
  base_url: http://localhost:11434/v1    # local, no key needed
  model: qwen3:14b
  api_key: ""
```

- `models:` is optional — it only populates the dropdown suggestions; you can
  type any model name freely (blank = engine default).
- Local providers (webai, Ollama) work without a key; cloud providers without
  a key are shown as "⛔ chưa có key" on the API Keys page and flagged on the
  create-job form.

> **Model name note (Gemini / WebAI):** the old names `gemini-3.*` and
> `gemini-2.*` have been removed. Use `gemini-flash` / `gemini-pro` /
> `gemini-flash-lite`. The `webai` engine forwards `webai.model` verbatim to
> your local server, so set a name **that server accepts**.

---

## CLI usage (`main.py`)

```bat
# Show help
python main.py --help

# Translate chapters 1..10 with WebAI
python main.py --engine webai --input book.epub --output book.dich.epub \
               --from-chapter 1 --to-chapter 10 --from-lang EN --to-lang VI

# Use a Groq model (engine = config section name)
python main.py --engine groq --input book.epub --output book.dich.epub

# Override the model for this job only
python main.py --engine groq --model openai/gpt-oss-20b \
               --input book.epub --output book.dich.epub

# Use a local Ollama model (no API key needed)
python main.py --engine ollama --input book.epub --output book.dich.epub

# Preview a chapter's text (no translation)
python main.py --input book.epub --preview-chapter 3 --preview-chars 4000

# Test the Discord webhook
python main.py --test-discord-webhook --config config.yaml

# Resume: discard the old checkpoint and re-run from the start
python main.py --engine webai --input book.epub --output book.dich.epub --reset-checkpoint

# Disable resume (always translate from the start, ignore checkpoint)
python main.py --engine webai --input book.epub --output book.dich.epub --disable-resume
```

Outputs: `<output>.epub` + `<output>.checkpoint.json` (records finished chapters).

---

## Web UI usage (`webui/`)

```bat
# Recommended:
python -m webui.app

# Or run the file directly (works too; project root is auto-added to sys.path):
python webui/app.py
```

Open **http://127.0.0.1:5000**.

| Page | Purpose |
|------|---------|
| `/` | Dashboard: recent jobs + EPUB library |
| `/jobs/new` | Create a job (engine + optional model, input/output, chapter range, languages, …). The Model dropdown lists the provider's live models, with a **custom-model input** and a refresh button; fallback = config `models:`. |
| `/jobs/<id>` | Realtime log (SSE) + progress bar + Stop button |
| `/books` | List EPUBs, chapter counts, checkpoint status, chapter preview |
| `/config/keys` | **API Keys**: keys + base URL + default model; `models:` list (one per line) with **Fetch from provider**; **add/remove** OpenAI-compatible providers |
| `/config/settings` | **Settings (GUI)**: translation / illustration / consistency / Discord as a form (advanced YAML stays on `/config`) |
| `/config` | Advanced: edit raw `config.yaml` (keys masked, `.bak` backup), test Discord |

**Where books live:** `var/books/` (`PYTB_BOOKS_DIR` moves it). The sidecars next
to a book (`.checkpoint.json`, `.reader.json`, `.ann.json`, `.rules.json`) travel
with it — but a checkpoint remembers the **absolute** `input`/`output` paths, so a
moved book keeps resuming only if those two fields are rewritten; otherwise the
job looks new and starts again at chapter 1. An EPUB left in the checkout is
still scanned, so it cannot silently disappear from the library.
| `/illustrations` | Gallery of generated illustrations |
| `/read?path=<epub>` | **Reader**: iframe-safe chapter rendering, themes/fonts, search, annotations, and read-aloud (local VieNeu-TTS). The read-aloud panel can **pre-generate a chapter range to disk** (`cache/tts/`) with a progress bar; playback then streams off disk (normal listening fills the same cache as it goes). Audio is stored as compact MP3 — **one audio file + one index per chapter** (~2 files/chapter, no file-count explosion), uncapped and cleared from the panel. A pre-render never synthesizes source-language audio, and it does **not** validate the range up front: while it runs it checks each chapter right before rendering it and, if that chapter has no translation yet, **waits** for the running translation job to reach it (progress is followed through `<book>.checkpoint.json`; it gives up and skips a chapter only after `PYTB_TTS_WAIT` seconds without progress, default 900). Started at chapter 1 while the translator is at chapter 26 with 100 requested, it simply renders 1–26 and picks up 27… as they land. |

**TTS speed (measured on an i5-12400, fp32 ONNX):** one engine renders ~39
chars/s no matter how many intra-op threads it gets (3, 6 and 12 threads all land
within 3% — the decode loop is latency-bound), so the pre-render job runs **two
engine instances** (`PYTB_TTS_WORKERS`, default 2; 3 measured +10% more, each extra instance
holds another ~0.7 GB copy of the model). The split is inside a chapter — engine A and B render different paragraphs of
the same chapter — so it already pays off on a single chapter: one 2156-char
chapter went 99.7 s → 54.8 s (1.8x). A two-chapter range goes 78 s → 62 s (that
run included a short chapter below the 1200-char parallelism gate). A pre-render
misses on every new paragraph, and each miss used to re-scan the whole disk index
(~3 s on an 18 GB store, under the lock the panel needs) — that is why a job
looked stuck on one chapter; the render path now skips that refresh and the panel
lists each engine's chapter and paragraph. Playback always uses the single
warm engine. Other levers, if you need more: `Vieneu(precision="int8")` (the
library claims ~3x, needs a VNNI-capable CPU and a locally copied `onnx_int8`
folder) and `Vieneu(mode="v3nano")` (24 kHz, much smaller model, weaker
pronunciation).

**Pre-rendering while translating:** ticking *TTS disk cache* on a job no longer
waits for the whole book. The translator starts a pre-render pool the moment the
job starts: a fixed set of engine instances (3) pulls from one shared queue of
paragraphs, and a chapter joins that queue as soon as the translator writes it.
The pool scans chapters in order and stops at the first untranslated one, so it
can never run ahead of the translation; because every engine pulls from the same
queue, an engine is never parked on "its" chapter while another finished chapter
waits. Resuming (or restarting and resuming) the job re-creates the pool, and
chapters already on disk cost nothing, so it continues where it stopped. The
reader panel lists cached chapters and can delete a single one.

**Cache manifest:** the chapter store keeps its files (`cache/tts/<xx>/<sha1>.mp3`
+ `.json`, one pair per chapter, byte-range addressable) and adds one
`cache/tts/cache.sqlite3` manifest beside them. Every question the cache is asked
is now an index seek instead of a scan: a paragraph lookup is one key on
`(voice, sha1)`, a chapter listing one key on `(book, voice, chapter)`, a
single-chapter delete one range delete, and the size counters one row — so the
panel opens instantly and the delete button answers in ~3 ms instead of ~10 s on
the 19 GB store. A store written before the manifest is migrated once, from the
`.json` indexes, in a background thread (~22 s on 19 GB, overlapped with the
engine load); the migration writes its schema marker last, so an interrupted run
simply repeats. Two server processes can share the store because the manifest is
WAL journaled — no index refresh interval, no listing TTL.

**Stopping a job:** the Stop button halts safely at a **chapter boundary** (it will
not abort a chunk that is mid-API-call).

**Resuming a job whose worker is gone:** the job record is written by the worker
itself, so a killed worker (crash, `Ctrl+C`, a second server process sharing
`webui/jobs`) can leave it at "running" with nothing behind it — Resume then used
to answer *"cannot resume a running job"* forever. The record now carries the
owning PID and is treated as a dead run once that process is gone **and** both the
record and its log have been silent for `PYTB_JOB_STALE` seconds (default 180, so
a slow API call is never mistaken for a crash); Resume takes it over. A genuinely
live run is still refused, and the refusal carries the current state so a page
holding a stale snapshot refreshes instead of retrying. The job page also keeps
polling after a job ends (idle 15 s in v1, 4 s in v2) so a job resumed from
another tab shows up.

---

## WebUI (React, port 5000)

The browser UI is a React/Vite/Tailwind app in `frontend/`, served by Flask on
the official **port 5000**. Flask itself only answers JSON (`/api/…`), book
assets and the app shell — there are no server-rendered pages left.

```bat
cd frontend
npm install
npm run build
cd ..

python -m webui.app
```

Open **http://127.0.0.1:5000/**.

- Dashboard, library, BGM/music library, settings, and reader.
- The reader reuses the iframe chapter renderer, with TTS read-aloud (the
  `/api/tts/stream` audio is preloaded a few paragraphs ahead), search,
  annotations, and reading settings driven from React.
- BGM supports local playback, volume/loop persistence, long titles, and
  YouTube import via `yt-dlp` + `ffmpeg` (`bestaudio`, MP3 192 kbps).
- The build output `webui/static/app/` is git-ignored; rebuild after frontend
  changes. Without a build the server answers 503 with the build command. See
  `frontend/README.md` for development details.
- Old links keep working: `/v2/*` redirects to the same path without the
  prefix, `/books` goes to `/library` and `/config/keys` to `/keys`.

### Publishing it beyond your LAN

The app has no login of its own; it assumes one trusted person on one network.
Before you expose it, read `docs/security-review.md` and set a token:

```bash
PYTB_WEBUI_TOKEN="$(python -c "import secrets;print(secrets.token_urlsafe(24))")"   python -m webui.app
```

- Every request then needs the token. Open `http://<host>:5000/?token=<token>`
  **once**: the cookie it leaves behind keeps the SPA working on that browser,
  and API clients send `X-WebUI-Token: <token>`.
- Without `PYTB_WEBUI_TOKEN` the app still refuses non-LAN clients (its only
  gate), which a tunnel or reverse proxy defeats — `remote_addr` becomes
  `127.0.0.1` or a Docker bridge address. If you front it with nginx/Caddy, keep
  the `Host` header (`proxy_set_header Host $host`) so same-origin writes are
  still recognised, and remember `WEBUI_PUBLIC=1` disables the LAN check entirely.
- Writes from another site are refused (`Sec-Fetch-Site` / `Origin`), job ids are
  validated as ids, `/images` and `/download` resolve real paths and prove they
  stay inside their folder, job paths must be inside the project (or
  `PYTB_JOB_ROOTS`), and provider `base_url` / Discord webhooks may not point at
  link-local or cloud-metadata addresses (`PYTB_ALLOW_PRIVATE_ENDPOINTS=1`
  overrides the private-address rule).

### Knowing what the app is doing

- **Toasts.** Every save, delete, resume and failed request reports its result
  in one toast stack (`lib/toast.tsx`), bottom-right on desktop and bottom-centre
  on phones. Errors stay 9 s, successes 4 s; a failure that used to scroll out
  of view is now on screen.
- **Running-job pill.** `components/JobPill.tsx` reads the shared `["jobs"]`
  query and shows `book · 42 %` next to the offline chip on *every* page, linking
  straight to the job. The tab title shows the same percentage (`42 % · book —
  Translate Book Manager`), so a background tab is a progress indicator.
- **Desktop notifications.** The pill offers a bell the first time a job runs;
  `lib/jobWatch.tsx` then posts a notification when a job reaches `done`,
  `error` or `interrupted`, and clicking it opens that job. Permission is asked
  once, from the "start translation" click, and never stored anywhere else.
- **Per-chapter table.** `GET /api/jobs/<id>/chapters` lists every chapter with
  its title, character count, whether the checkpoint says it is translated, and
  how much cached audio it has. The job page opens on that tab and each row can
  *read* the chapter or *re-translate from here*.
- **Translate from the library.** A library card for a source book carries
  **Dịch** (`/jobs/new?input=…`) and, for a half-translated output, **Tiếp
  chương N** (`&output=…&from=N`), so a resume never starts from a typed path.

### A library that answers immediately

The library page used to rebuild itself from disk: parse every EPUB, count its
chapters, read every checkpoint and job record, then group the result in memory.
On 94 books that was **33 s** cold, and because the cache key included every
`*.checkpoint.json` mtime, a running translation invalidated it after each
finished chapter.

Now `webui/library_db.py` keeps the same facts in `cache/library.sqlite3` (WAL,
next to the TTS manifest) and follows the rules the TTS cache already proved:

- **The files are the truth, the index is disposable.** Delete the database and
  the next scan rebuilds it; nothing in it is authoritative.
- **Scans are incremental.** A file is re-read only when `(mtime_ns, size)`
  changed, so a checkpoint update costs one JSON read instead of an EPUB parse.
  Unchanged files are never parsed again (`tests/test_library_index.py` fails if
  they are).
- **Nothing blocks a request.** `POST /api/library/scan` starts a daemon thread
  and returns; while the index is still empty `GET /api/library/items` answers
  `indexing: true` and the page polls instead of waiting.
- **Books survive renames.** `content_key` (sha1 of the size + the first
  megabyte) names the same book after a move, and two files with equal content
  are marked *Trùng* on both cards.

What the page got from it: filtering, sorting and paging happen server-side
(`GET /api/library/items?q=&status=&sort=&page=&per_page=`) and live in the URL,
so a filtered library can be bookmarked and survives the back button; a card
opens a drawer with the chapter list (`GET /api/library/books/<book_id>`) and a
read link per chapter; **Tiếp tục đọc** (`/api/library/continue`) uses the reader
sidecar; collections (`/api/library/collections`) hold books across pages, with
multi-select and one request per bulk add; and `GET /api/library/search?q=`
searches the *content* of every book in a background job that reports how many
books it has covered. Bulk translate and bulk pre-cache are deliberately absent:
each run costs an engine's worth of RAM.

### Reading on the phone and the desktop at once

The reading position was already stored per book (`<book>.reader.json`, written
through `PUT /api/reader/state`), but each page read it once and then kept saving
its own stale copy: the desktop stayed on chapter 3 while the phone read chapter
9, and the next desktop save — built from the copy it had loaded an hour earlier
— pulled the phone back to 3.

- **A write carries only what this reader owns.** A `PUT` sends `pos` and
  `settings`, and `reader.update_state()` merges them into a file it reads fresh,
  so a tab opened this morning cannot revert what the phone saved.
- **`GET /api/reader/state` reports a `rev`** (the sidecar's `mtime_ns`), and the
  reader polls it every 8 s plus immediately when the tab regains focus. A newer
  revision with a **later** chapter moves this device there and says so
  (`Đã đồng bộ vị trí đọc từ thiết bị khác: chương 9`). It never follows
  backwards — that would undo a page this reader just opened — and never applies
  while this device was touched in the last 30 s, so reading is not interrupted
  mid-sentence.
- **"Đọc tiếp chương N" is the reading position**, not the translation's
  checkpoint: the library card and the detail drawer open the file the reader
  actually stopped in, at that chapter. Translation progress stays separate as
  **Tiếp chương N** (a translation resume, not a read).
- The library rescans positions in the background at most every 15 s
  (`LibraryIndex.maybe_refresh`), so the shelf and the cards follow a phone
  without a server restart.

---

## Global translation rules — `*.rules.json`

Every job owns a rules file sitting next to its output:

```
book.epub.translated.epub          ← translated book
book.epub.translated.rules.json    ← rules: address + relationships + names
```

The path is `os.path.splitext(output)[0] + ".rules.json"` (`translator/job.py`),
or set explicitly through the **Global rules path** job field — several jobs /
editions can **share one rules.json** to stay consistent across the whole
series. The file is committed (only the `*.rules.json.bak-*` backups are
git-ignored).

### Extraction — how rules reach the translation prompt

1. **Chapter analysis** — before a chapter is translated the engine calls
   `chapter_consistency_prompt()` (`translator/engines/base.py`), which demands
   exactly these sections, in order:

   | Section | Content |
   |---------|---------|
   | `1) Characters:` | character names (`Chinese=Vietnamese`), nicknames |
   | `2) Address rules:` | forms of address per pair: `A -> B: xung ho` |
   | `3) Narration:` | 1st/2nd person defaults when the speaker is unclear |
   | `4) Default fallback:` | fallback for ambiguous cases |
   | `5) Relationships:` | `A -> B: parent/child, spouses, neighbours, close friends, childhood sweethearts, lovers, coworkers, master/disciple` |

2. **Merge** — `GlobalRulesManager.merge_from_analysis()` parses each section
   into state. Merging **only ever adds**: the first value wins, later ones are
   dropped with a conflict log entry.
3. **Persist** — `save()` rewrites the file (UTF-8, `indent=2`);
   `_chapter_analyses` + `_analysis_hashes` keep each chapter's raw output and
   content hash so a restarted job reuses it instead of paying for another
   analysis call.
4. **Inject** — `to_prompt_text(only=<this chapter's characters>, budget=<rules_prompt_max_chars>)`
   renders `<CHAPTER_RULES>`: the name header → address rules → **relationships**
   → narration/fallback (always reserved). Scoping + budget keep the prompt
   small even after tens of thousands of characters accumulate.

**A name that is not in the chapter never becomes a character.** The analysis
prompt shows an example pair to fix the output form, and models happily copy
prompt examples. Long ago that example was a real-looking pair
(`白清夏=Bạch Thanh Hạ, 陆远秋=Lục Viễn Thu`), which then seeded the glossary
of every book translated since — and the glossary is offered back to the model
as "established characters", so the cast of one book kept reappearing in the
rules of another. Three guards now prevent that, and heal the old files:

* the prompt's example is the placeholder `王小明=Vương Tiểu Minh` and says
  plainly that it must not be copied (`translator/engines/base.py`);
* `merge_from_analysis(..., source_text=<chapter>)` drops any Chinese name the
  chapter text does not contain, so an analysis can no longer invent a
  character (`translator/global_rules.py`);
* `load()` prunes the two legacy names (`LEGACY_PROMPT_EXAMPLE_NAMES`) from an
  existing file and saves it, so a rules.json written back then heals on the
  next load.

For any other stray name:

```bat
python tools/qa/strip_foreign_names.py --names 白清夏,陆远秋 --dry-run *.rules.json
python tools/qa/strip_foreign_names.py --names 白清夏,陆远秋 book.epub.translated.rules.json
```

It reports what it removed per section, copies the file to
`<file>.bak-names-<timestamp>` first, and must be run while no job holds the
file open (a running translator rewrites it on its next save).

### File layout

```jsonc
{
  "characters": {
    "Bùi Duật": {
      "names": [],                                  // aliases / other spellings
      "calls": { "Thẩm Lê Sơ": "anh -> em" },       // how this character addresses others
      "pronouns": {},                               // pronouns per context
      "relations": {                                // RELATIONSHIPS — merged into the entry
        "Thẩm Lê Sơ": { "type": "người yêu", "label": "người yêu: xưng anh/em" },
        "Tạ Trường Yến": { "type": "bạn thân", "label": "bạn thân" },
        "cha của Bùi Duật": { "type": "bố con", "label": "bố -> con" }
      },
      "notes": "",
      "last_seen": 229                              // chapter that last mentioned them
    }
  },
  "narration_defaults": { "Bùi Duật": "tôi / cậu ấy" },
  "fallback": "tôi - người khác",
  "name_glossary": [                                // source of truth for spellings
    { "canonical": "Bạch Thanh Hạ", "variants": [], "cn": ["白清夏"], "pinyin": [] }
  ],
  "name_whitelist": [],                             // "not pinyin, keep as-is"
  "_chapter_analyses": { "1": "1) Characters: …" },  // raw per-chapter output
  "_analysis_hashes": { "1": "sha1(chapter text)" },
  "_pending_names": { "Bai Qing Xia": "pinyin" }     // names waiting for repair
}
```

- **Relationships live inside the character** (`characters.<name>.relations`)
  rather than in a sibling block: renaming a character carries its relations
  along, `--sanitize` drops unmapable endpoints, and the address rule (`calls`)
  stays an independent fact from the relationship behind it.
- `type`: the relationship category — parent/child, spouses, neighbours, close
  friends, childhood sweethearts, lovers, coworkers, master/disciple, sworn
  siblings, … (stored in the book's language, e.g. Vietnamese).
- `label`: free-text detail rendered into the prompt. A bare string works too,
  `"Vân Hạ": "hàng xóm"` → normalised on load into
  `{ "type": "hàng xóm", "label": "hàng xóm" }`.

### Hand-editing rules.json

`name_glossary`, `name_whitelist` and each character's `relations` are
**user-owned**: before every `save()` the job re-reads the file when it changed
on disk (`_refresh_user_fields_from_disk`), so your edits are never reverted.
Deleting a wrong relationship/address rule from the file sticks, and a
character entry you add by hand (with `relations`) survives the next save.

### API & Web UI

- `GET /api/jobs/<id>/rules` → everything; `?chapter=5` → just that chapter's
  characters (with `calls`/`relations`) plus its raw analysis — keeps the
  payload small for long books.
- The **Rules** tab on the job page (v1 `/jobs/<id>`, v2 `/v2`) shows one card
  per character with their **address rules** and **relationships**.

### Maintenance tool (`names_tool.py`)

The script lives in `tools/maintenance/names_tool.py`; the root file is a thin
shim so every command below keeps working.

```bat
python names_tool.py                # read-only report: characters, relations,
                                    # glossary, pending, dangling targets
python names_tool.py --sanitize     # fold names onto canonicals, drop targets
                                    # that cannot be mapped (backs up first)
python names_tool.py --remerge      # replay every stored analysis
python names_tool.py --rename "Trương Nhữ" "Trương Như"   # rename everywhere,
                                    # including relation keys
python names_tool.py --variant "Trương Như" "Trương Nhu"   # record a spelling variant
python names_tool.py --apply        # normalise names inside the translated EPUB
```

---

## Project structure

```
main.py                  CLI entry (calls translator.job.run_translation)
translator/
  translator.py          Translator core: split -> translate -> reassemble, retry, consistency
  global_rules.py        rules.json: character dictionary (address + relationships)
                         + name glossary — load/merge/render into the prompt
  job.py                 run_translation(): shared orchestration for CLI & web
                         (checkpoint/resume, illustration, discord, stats, progress_cb)
  epub_utils.py          read/write EPUB, iterate chapters, inject manifest
  html_utils.py          split/assemble HTML, normalize <br>
  model_lister.py        live model fetch (OpenAI-compatible / Gemini / Ollama / WebAI)
  illustration.py        generate illustrations
  discord_notifier.py    send Discord webhook
  engines/                TranslationEngine: openai / gemini / webai / compatible (+ base)
webui/
  app.py                 Flask server: JSON API, SPA shell, SSE log stream
  music.py               BGM library, streaming, YouTube import jobs (/api/music)
  reader.py              EPUB reader endpoints + local TTS engine + TTS chapter disk cache
  jobs.py                JobRegistry + Job (state, log, progress; persisted in webui/jobs/)
  core_runner.py         runs run_translation in a thread, forwards log/events -> SSE
  config_store.py        safe read/write of config.yaml (mask keys + backup)
  config_schema.py       metadata for the settings form (non-secret fields)
  books.py               list EPUBs, preview chapters
  static/app/            built frontend (git-ignored)
frontend/                React/Vite/Tailwind source for the WebUI
tests/                   offline unittest (no AI calls)
requirements.txt         dependencies
config.example.yaml      config template
```

---

## Running the tests (offline, free)

```bat
python -m unittest tests.test_html_utils tests.test_translator \
                     tests.test_epub_utils tests.test_job_core tests.test_engines \
                     tests.test_webui tests.test_music -v
```

- `test_job_core`: runs `run_translation` with a fake engine + a small EPUB and
  asserts the output, checkpoint, and stats are produced.
- `test_engines`: multi-provider factory (openai-compatible providers, model
  suggestions, model override plumbing into `build_engine` + checkpoint).
- `test_webui`: Flask test client + a real job run (engine/Discord stubbed) and
  asserts an EPUB is produced; also covers the API Keys page (save/keep/leak-safe).

---

## Security notes

- `config.yaml`, `*.checkpoint.json`, `*.p12`, `webui/jobs/`, and `cache/`
  (reader TTS audio) are git-ignored.
- The web UI has **no authentication**. Run it locally only. If you need remote
  access, put it behind an authenticated reverse proxy (VPN / Tailscale /
  Cloudflare Access) — never expose it bare.
- API keys live in `config.yaml` on your local machine; do not commit them.

---

## Troubleshooting

| Symptom | Cause / fix |
|---------|-------------|
| `ModuleNotFoundError: No module named 'webui'` | ran `python webui/app.py` from the wrong directory. Use `python -m webui.app` from the project root. |
| Translation runs but uses the "wrong model" | `webai.model` is an old name (`gemini-3.*`). Change it to `gemini-flash`. |
| Job hangs / retries forever | model returned HTML with lost tags; code caps retries (max 30) + falls back to splitting. |
| Web UI shows no log | jobs run in a thread; reloading `/jobs/<id>` reloads from the buffer. |

---

Tiếng Việt: see [README.vi.md](README.vi.md).
