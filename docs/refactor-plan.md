# Kế hoạch refactor cấu trúc project

Mục tiêu: đưa repo về cấu trúc chuẩn của một app Python + WebUI, **không đổi hành
vi** (566 test Python, 37 e2e phải xanh sau mỗi giai đoạn), không đổi URL công
khai, không đổi `python -m webui.app`.

Số đo bên dưới lấy từ chính repo tại `6819656`.

## 1. Hiện trạng

| Khu vực | Số đo | Ghi chú |
|---|---|---|
| Thư mục gốc | **230 entry** (94 `.epub`, 76 `.json`, log, `.bak`, `.p12`) | Sách, bản dịch, checkpoint, backup và cả log đều nằm cùng chỗ với code |
| File được track ở gốc | 10 | `main.py`, `names_tool.py`, `migrate_epub.py`, `test.txt`, 1 file `.rules.json` tiếng Trung |
| `translator/` | 18 file, 818 KB | domain thuần, **không** import `webui` (tốt) |
| `webui/` | 13 module + `static/`, 169 file, 28 MB | `webui/jobs/` là **23 MB dữ liệu runtime nằm trong package** |
| `tools/` | 203 file / 85 tracked, 19 MB | 8 thư mục con không cùng quy ước (`probe_*`, `*_2`, `*_v2`) |
| `crawler/` | 9 tracked | trùng ý tưởng với `tools/{fanqie,mirrors,waf}` |
| `frontend/` | 93 tracked (7537 file gồm `node_modules`) | ổn, không đề xuất đổi tên |
| `tests/` | 29 module, 566 test | `test_webui.py` = **3 697 dòng** |
| `data/` | 9 428 file, 136 MB | raw crawl, đã gitignore, nhưng nằm trong repo |
| `cache/` | 4 905 file, **20 GB** | TTS + library index, đã gitignore |
| `images/`, `artifacts/`, `xet/`, `music/` | nhỏ, **không** gitignore (`images`, `xet`) | |
| Packaging | chỉ `requirements.txt`, **không có** `pyproject.toml`, không lint/format config | |
| Hằng số đường dẫn | `PROJECT_ROOT` định nghĩa **4 lần**, `DEFAULT_CONFIG_PATH` **2 lần** | `webui/app.py`, `books.py`, `config_store.py`, `music.py` |

File lớn nhất (dòng):

```
tests/test_webui.py  3697      webui/reader.py       3316
translator/translator.py 2445  webui/app.py          2425
translator/global_rules.py 1977  migrate_epub.py     1176
webui/library_db.py   967      translator/segmenter.py 775
```

## 2. Vấn đề, theo mức ưu tiên

**P0 — sai chỗ, gây lỗi vận hành thật**

1. **Dữ liệu runtime nằm trong package**: `webui/jobs/` (23 MB JSON+log). Xoá
   `webui/` để cài lại là mất lịch sử job; `pip install -e .` sẽ copy nó vào
   site-packages. Phải là `var/jobs/` (hoặc `cache/jobs/`).
2. **Sách và bản dịch nằm trong thư mục code** (94 EPUB + 76 JSON + backup
   `.bak-*`). Thư viện mặc định quét `PROJECT_ROOT` nên "thư viện" trộn sách với
   rác; mỗi lần backup lại mọc thêm card. Cần "data root" tách khỏi "code root"
   và cấu hình được.
3. **Không có packaging metadata**: không khai báo Python version, dependency,
   entry point; `python -m webui.app` chỉ chạy được khi CWD đúng (đã có
   `sys.path` hack trong `app.py` để bù).
4. **Bốn bản `PROJECT_ROOT`** + hai bản config path: đổi layout một lần phải sửa
   4 nơi và rất dễ lệch (chính là gốc của lỗi path traversal vừa vá: mỗi route tự
   nối chuỗi).

**P1 — dễ sai về sau**

5. **God files**: `webui/app.py` 2 425 dòng chứa route + guard + path + config +
   job + TTS + music proxy; `webui/reader.py` 3 316 dòng gồm EPUB parse, CSS
   inject, TTS engine, cache manifest, annotation, search.
6. **Test khổng lồ**: `test_webui.py` 3 697 dòng (≈ 1/3 test suite) — một file
   cho 10 domain, sửa gì cũng phải chạy cả file.
7. **Logic đặt sai tầng**: `webui/diff_utils.py` là domain (diff/segment
   structure) nhưng nằm trong UI; `webui/books.py` có `epub_facts()` (parse EPUB)
   trùng vai với `translator/epub_utils.py`; `translator/job.py` (753) và
   `webui/jobs.py` (registry) đọc/ghi cùng một định dạng job JSON mà không có
   model chung.
8. **i18n hai nơi**: `webui/i18n.py` (833 dòng) cho chuỗi server, `frontend/src/lib/i18n.ts`
   cho chuỗi React — hiện chấp nhận được, nhưng phải nói rõ đâu là nguồn sự thật
   ("UI text = frontend; API error = webui/i18n").
9. **`crawler/` vs `tools/`**: cùng mục đích crawl, khác quy ước; 85 file tools
   tracked nhưng nhiều script một lần (`probe_*`, `*_2`) không còn dùng.

**P2 — vệ sinh**

10. File lạ ở gốc: `test.txt`, `t.log`, `translation.log`, `config.yaml.bak`,
    `manual_translation_queue.jsonl`, `mitmproxy-ca-cert.p12`, `xet/logs`.
11. `images/` (generated output) và `xet/` **không** nằm trong `.gitignore` dù là
    output.
12. Một file `.rules.json` tiếng Trung được track ở gốc — lẽ ra phải là fixture
    trong `tests/fixtures/`.

## 3. Cấu trúc đích

```
py-translate-book/
├── pyproject.toml            # metadata, deps, [project.scripts], ruff config
├── README.md  README.vi.md
├── docs/
├── src/
│   └── pytb/                 # domain thuần (KHÔNG import web)
│       ├── paths.py          # PROJECT_ROOT / DATA_ROOT / CACHE_DIR (một nơi duy nhất)
│       ├── config.py         # load/save/mask config (từ webui/config_store.py)
│       ├── epub.py           # epub_utils + html_utils + epub_facts (gộp)
│       ├── segment.py        # segmenter + calque
│       ├── rules.py          # global_rules
│       ├── engines/          # base, openai, gemini, webai, compatible
│       ├── translate.py      # translator.py
│       ├── job/
│       │   ├── model.py      # Job dataclass + storage (translator/job.py + webui/jobs.py)
│       │   ├── runner.py     # run_translation, core_runner
│       │   └── diff.py       # diff_utils (từ webui/)
│       └── tts/              # TTS engine + chapter cache (tách khỏi webui/reader.py)
├── src/
│   └── pytb_web/             # adapter HTTP
│       ├── app.py            # create_app() — dựng app, đăng ký blueprint
│       ├── guards.py         # token / LAN / same-origin / safe_path (đã có, tách ra)
│       ├── library.py        # library_db.py + books.py (index, epub_facts)
│       ├── reader_service.py # reader API (tách khỏi pytb/tts)
│       ├── music.py
│       └── api/
│           ├── jobs.py  library.py  reader.py  tts.py  config.py  misc.py
│           └── __init__.py   # register_all(app)
├── apps/                     # CLI mỏng, gọi vào pytb
│   ├── translate.py          # main.py
│   ├── names.py              # names_tool.py
│   └── migrate_epub.py
├── frontend/                 # giữ nguyên tên + vị trí
├── tools/                    # script dev, giữ nhưng nhóm lại (xem §6)
├── tests/                    # soi gương src/: tests/core/, tests/web/, tests/tools/
└── var/                      # 100% gitignored — dữ liệu runtime
    ├── books/                # EPUB nguồn + bản dịch (DATA_ROOT mặc định)
    ├── cache/                # tts/, library.sqlite3
    ├── jobs/                 # <id>.json / <id>.log / <id>.stop
    ├── music/  images/  data/  logs/
```

Vì sao `src/`: tránh import nhầm thư mục CWD, và bắt buộc dùng entry point thay
vì `sys.path` hack. Vì sao **không** đổi `frontend/`: 93 file + toàn bộ script
build/e2e tham chiếu đường dẫn đó, lợi ích gần bằng 0.

## 4. Nguyên tắc bắt buộc trong suốt refactor

- **Một chiều phụ thuộc**: `pytb` (domain) không bao giờ import `pytb_web` hay
  `flask`. Hiện `translator/` đã đúng (0 import ngược) — giữ nguyên tính chất đó.
- **Mọi đường dẫn đi qua `pytb/paths.py`**: `PROJECT_ROOT`, `DATA_ROOT`,
  `CACHE_DIR`, `JOBS_DIR`, `MUSIC_DIR`, `ILLUSTRATION_DIR`. Mỗi hằng chỉ định
  nghĩa một lần; route không tự nối chuỗi.
- **Dữ liệu không nằm trong package**: `var/` (hoặc `DATA_ROOT` do config chỉ
  định). Không có `.json`/`.log`/`.epub` nào được sinh ra trong `src/`.
- **Tương thích ngược bằng shim**: `webui/app.py` giữ lại 3 dòng
  `from pytb_web.app import create_app` + `app = create_app()` để lệnh
  `python -m webui.app` cũ và mọi script/docs hiện có vẫn chạy. Shim ở lại ít
  nhất 2 giai đoạn rồi mới xoá.
- **Mỗi bước là một commit xanh**: `python -m unittest` (566), `npx tsc -b`,
  `node --test tests/*.test.mjs` (81), e2e (37 + 2 lỗi AudioLines đã biết).
- **Không trộn refactor với tính năng**: mỗi giai đoạn chỉ di chuyển/đổi tên, diff
  phải đọc được.

## 5. Giai đoạn

### GĐ0 — Vệ sinh, không đụng code (0.5 ngày, rủi ro thấp)

1. `pyproject.toml`: `requires-python`, `dependencies` (lấy từ `requirements.txt`),
   `[project.scripts] pytb = "apps.translate:main"`, `pytb-web = "pytb_web.app:main"`,
   `[tool.ruff]` (line-length 100, target py311) — chỉ để lint, không bắt buộc pass
   100% ngay.
2. `.gitignore`: thêm `images/generated/`, `xet/`, `var/`, `*.bak`, `*.bak-*`,
   `test.txt`, `t.log`.
3. Xoá/git rm file rác đã track: `test.txt`, file `.rules.json` tiếng Trung (đưa
   bản sao vào `tests/fixtures/rules_zh.rules.json`).
4. `docs/README.md` mục lục cho `ui-ux-proposals`, `security-review`,
   `refactor-plan`, `plan-tts-chapter-parallel`.
5. Chuyển 3 script CLI vào `apps/` bằng `git mv`, giữ shim
   `main.py → from apps.translate import main` để `python main.py` không gãy.

**Nghiệm thu**: `git ls-files | grep -v /` còn ≤ 6 file; suite xanh.

### GĐ1 — Tách dữ liệu khỏi code (0.5–1 ngày, rủi ro trung bình)

1. Thêm `pytb/paths.py`:
   `PROJECT_ROOT` (repo), `DATA_ROOT` (env `PYTB_DATA_ROOT`, mặc định
   `PROJECT_ROOT/var`), `CACHE_DIR`, `JOBS_DIR`, `BOOKS_DIR`, `MUSIC_DIR`.
   Thay 4 bản `PROJECT_ROOT` + 2 bản `DEFAULT_CONFIG_PATH` bằng import từ đây.
2. `webui/jobs/` → `var/jobs/`: `PYTB_JOB_DIR` đã có sẵn, chỉ đổi default và
   `git mv` dữ liệu một lần (script nhỏ, chạy tay, không commit).
3. `cache/` → `var/cache/` (TTS 20 GB): **chỉ đổi hằng số**, không move file;
   giữ fallback đọc `cache/tts` nếu `var/cache` chưa có để không phải render lại
   19.5 GB.
4. Thư viện: thêm `library.dirs` vào config (mặc định `[DATA_ROOT/books]`), và
   migration: nếu `DATA_ROOT/books` chưa có thì vẫn liệt kê `PROJECT_ROOT` như cũ.
   Kèm script `tools/maintenance/move_books.py` để người dùng tự chuyển 94 EPUB
   (không tự động: có thể đang đọc dở, và sách người dùng có thể nằm ngoài repo).
5. Test: `tests/test_paths.py` — mọi hằng trỏ đúng, `DATA_ROOT` override được,
   không module nào tự định nghĩa `PROJECT_ROOT` (test bằng `ast`/grep).

**Nghiệm thu**: không file `.json`/`.log` mới nào sinh ra dưới `src/` hay
`webui/`; suite xanh; e2e xanh (job dir đổi chỗ nhưng API không đổi).

### GĐ2 — `app.py` thành app factory + blueprint (1–1.5 ngày, rủi ro trung bình)

`webui/app.py` 2 425 dòng → `pytb_web/`:

| Nội dung hiện tại | Đích |
|---|---|
| `_lan_only`, `_same_origin_only`, `_token_gate`, `_job_id_gate`, `_token_cookie` | `pytb_web/guards.py` (`install_guards(app)`) |
| `_safe_path`, `_job_paths_error`, `_inside`, `_job_roots`, endpoint SSRF | `pytb_web/paths.py` + `pytb_web/endpoints.py` |
| `/api/jobs/*` (≈ 20 route) | `pytb_web/api/jobs.py` |
| `/api/library/*`, `/api/books/*`, `/api/reading/*` | `pytb_web/api/library.py` |
| `/api/reader/*`, `/api/tts/*` | `pytb_web/api/reader.py` |
| `/api/config/*`, `/api/bootstrap`, `/health`, `/set-lang` | `pytb_web/api/config.py` |
| `/`, `/v2/*`, `/<path>`, `/images/*`, `/download` | `pytb_web/api/misc.py` |
| `if __name__ == "__main__"` | `pytb_web/app.py:main()` |

`create_app()` đọc config, dựng `JobRegistry`/`LibraryIndex` một lần và gắn vào
`app.extensions`. Route lấy service qua `current_app.extensions`, không dùng
global module nữa (hiện global `registry`, `LIBRARY` khiến test phải `mock.patch`
thuộc tính module).

**Nghiệm thu**: mỗi file ≤ 600 dòng; `webui/app.py` chỉ còn shim;
`grep -c "@app\." src/pytb_web/api/*.py` phân bổ đều; suite + e2e xanh.

### GĐ3 — Đưa domain vào `src/pytb/` (1 ngày, rủi ro trung bình-cao)

`git mv translator/*.py → src/pytb/...` theo bảng ở §3, kèm shim
`translator/__init__.py` re-export để 85 file `tools/` + 29 file `tests/` không
phải sửa trong cùng commit. Codemod import:

```bash
git grep -l "from translator" | xargs python tools/maintenance/rewrite_imports.py
```

Thứ tự move (từng commit nhỏ): `paths/config` → `epub` (gộp `epub_utils` +
`html_utils` + `books.epub_facts`) → `segment/calque` → `rules` → `engines` (đã
đúng) → `job` (gộp `webui/jobs.py` registry thành `pytb/job/model.py`) →
`translate`.

**Nghiệm thu**: `import pytb` không kéo flask (`python -c "import pytb, sys;
print('flask' in sys.modules)"` → `False`); suite xanh; shim còn 1 commit sau đó
mới xoá.

### GĐ4 — Chia god file + tách test (1–2 ngày, rủi ro thấp, làm dần được)

1. `webui/reader.py` (3 316) → `pytb/tts/engine.py` (engine + warm pool),
   `pytb/tts/cache.py` (manifest, bundle, prune), `pytb_web/reader_service.py`
   (chapter HTML, CSP, annotations, search). Không đổi hành vi; mỗi lần cắt một
   nhóm hàm + chạy suite.
2. `translator/translator.py` (2 445) → `translate.py` (orchestration) +
   `chunks.py` (chia chunk, retry) + `prompt.py` (build prompt) +
   `validate.py` (CJK guard, segment validation).
3. `tests/test_webui.py` (3 697) → `tests/web/test_jobs.py`,
   `test_library.py`, `test_reader_api.py`, `test_config_api.py` (đã có),
   `test_tts_api.py`, `test_pages.py`; di chuyển fixture chung vào
   `tests/web/conftest_support.py` (unittest `TestCase` base).
4. `tools/`: gom theo mục đích, xoá script một lần —
   `tools/{epub,qa,crawl,media,maintenance}/`. `crawler/` giữ là package (được
   `tools/` và `apps/` import) nhưng chuyển vào `src/pytb/crawl/` nếu muốn một
   nguồn duy nhất.

**Nghiệm thu**: không file `.py` nào > 1 200 dòng; suite chia đều (mỗi module
test < 800 dòng).

#### Trạng thái GĐ4 (đo trên HEAD hiện tại)

| Bước | Kết quả | Số dòng |
|---|---|---|
| 4a tách TTS khỏi `reader.py` | xong (`b983a30`) | 3 316 → **1 379** |
| 4b tách `translator.py` | xong | 2 445 → **216** (`translate/`: segments 838, chunks 804, repair 237, names 232, common 291) |
| 4c tách `tests/test_webui.py` | xong | 3 697 → `test_webui_{jobs 817, tts 1 495, reader 501, pages 400, library 177}` + `web_support.py` 441 |
| 4d bảng route ↔ frontend | xong | `webui/links.py` + `tests/test_links.py` |
| 5 ratchet chất lượng | xong | `tools/qa/hygiene.py` + `docs/hygiene-baseline.json` + `tests/test_hygiene.py` |

Hai phát hiện thật khi làm 4d/5:

* `deleteAnnotation()` gọi `DELETE /api/reader/annotations/<id>` — route đó
  **không tồn tại**, nên xoá highlight trong reader luôn 404. Đã sửa thành
  `DELETE /api/reader/annotations?path=…&id=…` (`frontend/src/lib/api.ts`).
  `tests/test_links.py` sinh ra để bắt đúng loại lỗi này.
* Không có ruff/mypy trong môi trường, nên ratchet GĐ5 là script AST tự viết:
  `broad_except 76`, `silent_except 14`, `print_calls 9`, `undocumented 29`,
  `long_functions 24`, `large_modules 2`, `todo_comments 0`. Test chỉ cho phép
  giảm, không cho tăng; chạy `--write` khi số giảm để khoá lại.

Hoàn tất GĐ4 (commit sau `2f4136f`):

| Tệp trước | Sau |
|---|---|
| `webui/reader.py` 1 361 | `reader.py` 127 (shim) + `reader_page.py` 513 + `reader_book.py` 600 + `reader_state.py` 118 + `reader_anns.py` 107 |
| `tests/test_webui_tts.py` 1 500 | `test_webui_tts_stream.py` 557 + `test_webui_tts_cache.py` 520 + `test_webui_tts_prerender.py` 504 + `test_webui_tts.py` 12 (shim) |
| `src/pytb/global_rules.py` 1 977 | `global_rules.py` 119 (shim) + `rules/text.py` 551 + `rules/store.py` 950 + `rules/analysis.py` 251 + `rules/prompt.py` 144 |

Không còn tệp `.py` nào > 1 200 dòng (`large_modules = 0` trong ratchet), và mỗi
module test < 850 dòng. Ba điểm cần nhớ khi đọc lại:

* Shim phải giữ **cả** stdlib mà test chạm tới: `webui.reader.os` (test patch
  `reader.os.walk`/`cpu_count` để đếm số lần duyệt store) và
  `pytb.global_rules.threading`/`os` (dùng trong `__init__`). Đây là cái giá của
  re-export thay vì di chuyển thật.
* Biến trạng thái dùng chung (`_CACHE`, `_CACHE_LOCK`, `_ANN_LOCK`) chỉ được
  định nghĩa **một lần**; module nào dùng thì import, nếu không mỗi bản sao sẽ
  khoá riêng và LRU đếm sai.
* `_atomic_write` nằm ở `reader_state.py` nhưng `reader_anns.py` cũng ghi file,
  nên nó được import chứ không copy.

## 6. Bảng di chuyển tóm tắt

| Hiện tại | Đích |
|---|---|
| `webui/app.py` (2 425) | `pytb_web/{app,guards,paths,endpoints}.py` + `api/*.py` |
| `webui/reader.py` (3 316) | `pytb/tts/{engine,cache}.py` + `pytb_web/reader_service.py` |
| `webui/library_db.py` (967) + `webui/books.py` (557) | `pytb_web/library.py` (+ `pytb/epub.py:epub_facts`) |
| `webui/jobs.py` (registry) | `pytb/job/model.py` |
| `webui/core_runner.py` | `pytb/job/runner.py` |
| `webui/diff_utils.py` | `pytb/job/diff.py` |
| `webui/config_store.py`, `config_schema.py`, `i18n.py` | `pytb/config.py`, `pytb_web/config_schema.py`, `pytb_web/i18n.py` |
| `translator/*` | `pytb/*` (bảng chi tiết §3) |
| `main.py`, `names_tool.py`, `migrate_epub.py` | `apps/{translate,names,migrate_epub}.py` |
| `webui/jobs/*` (23 MB) | `var/jobs/*` |
| `cache/*` (20 GB) | `var/cache/*` (đổi hằng số, không move) |

## 7. Rủi ro và cách chặn

| Rủi ro | Chặn |
|---|---|
| Move 20 GB cache làm mất TTS đã render | Chỉ đổi hằng số + fallback đọc đường dẫn cũ; **không** `mv` |
| Move 94 EPUB khi đang đọc dở (`.reader.json`, checkpoint đi kèm) | Script riêng, chạy tay, có `--dry-run`, chỉ chuyển khi cả bộ 3 file cùng có |
| Job đang chạy bị "mất" sau khi đổi `JOBS_DIR` | Migration một lần: copy `webui/jobs/*` → `var/jobs/` trước khi đổi default |
| Import vỡ trong 85 script `tools/` | Shim `translator/__init__.py` + codemod; suite không cover tools nên phải `python -c "import"` từng file sau GĐ3 |
| `python -m webui.app` gãy | Shim `webui/app.py` + `webui/__main__.py`; test `pyproject` entry point trong GĐ2 |
| Refactor lẫn tính năng | Mỗi commit chỉ di chuyển; PR/commit message ghi "move only" |

Smoke check sau mỗi giai đoạn (ngoài test tự động): mở `/`, `/library` (card →
drawer), `/read?path=…&n=1` (đọc + TTS 1 đoạn), `/jobs/<id>` (bảng chương),
`/music` (phát 1 bài), `/statistics`.

## 8. Không làm

- Không đổi `frontend/` → `web/` (churn 93 file + script build, lợi ích ~0).
- Không viết lại `reader.py`/`translator.py` từ đầu; chỉ cắt theo nhóm hàm, giữ
  nguyên logic đã kiểm chứng.
- Không đổi wire format API (`/api/...`), không đổi URL trang (đã có redirect
  `/v2/*`).
- Không thêm framework mới (không FastAPI, không SQLAlchemy, không Pydantic) —
  chỉ `pyproject` + `ruff`.
- Không move sách/cache tự động: cần người dùng xác nhận.

## 9. Thứ tự thực thi

| Giai đoạn | Effort | Rủi ro | Giá trị |
|---|---|---|---|
| GĐ0 vệ sinh + packaging | 0.5 ngày | thấp | repo đọc được, có metadata |
| GĐ1 tách `var/` + `paths.py` | 0.5–1 ngày | trung bình | hết P0 #1, #2, #4 |
| GĐ2 app factory + blueprint | 1–1.5 ngày | trung bình | `app.py` 2 425 → ~250 |
| GĐ3 `src/pytb` | 1 ngày | trung bình-cao | hết `sys.path` hack, layering rõ |
| GĐ4 chia file + test | 1–2 ngày | thấp | hết P1 #5, #6 |

Tổng ≈ **4–6 ngày công**, nên làm GĐ0+GĐ1 trước (giá trị cao nhất so với rủi ro),
GĐ2–GĐ4 làm dần theo từng commit nhỏ, mỗi commit phải xanh.

## 10. Ba điều cần bạn quyết trước khi bắt đầu

1. **Có đổi tên package `translator` → `pytb` không?** Tên `translator` hiện
   trùng tên module với `translator/translator.py`, dễ gây nhầm khi import. Đổi
   thì sạch hơn nhưng 85 script `tools/` phải sửa (có shim hỗ trợ).
2. **Sách có chuyển vào `var/books/` không?** Sạch repo, nhưng nếu bạn hay mở
   sách bằng đường dẫn trong repo (Kobo/Calibre) thì phải đổi bookmark một lần.
3. **`crawler/` giữ riêng hay gộp vào `src/pytb/crawl/`?** Gộp thì một nguồn duy
   nhất, nhưng crawler là công cụ một lần chứ không phục vụ app.
