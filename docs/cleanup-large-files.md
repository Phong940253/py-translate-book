# Kế hoạch dọn các file lớn

> Mục đích: chia những file/hàm đang quá lớn thành đơn vị đọc được trong một lần,
> **không đổi hành vi, không đổi API, không đổi route**. Đây là kế hoạch *move-only*:
> mỗi commit chỉ di chuyển code, không trộn tính năng (AGENTS §5.2).
>
> Số đo dưới đây lấy trên HEAD `f119d5f`.

## 0. Số đo hiện tại

### Python (hygiene chỉ canh phần này)

| file | dòng | ghi chú |
|---|---|---|
| `src/pytb/tts/engine.py` | **1180** | cách trần `MODULE_LIMIT = 1200` đúng **20 dòng** |
| `src/pytb/rules/store.py` | 990 | vừa sửa (latest-wins) → để yên |
| `webui/library_db.py` | 981 | `scan` 188 dòng, `detail`/`query`/`groups` mỗi cái ~100 |
| `src/pytb/tts/cache.py` | 939 | `put_item` 116 |
| `src/pytb/translate/segments.py` | 883 | 3 hàm > 120 dòng |
| `webui/i18n.py` | 833 | 751 dòng chỉ là bảng chuỗi, gần như không có logic |
| `src/pytb/translate/chunks.py` | 806 | `_translate_chunk` **391 dòng** |
| `src/pytb/segmenter.py` | 775 | |
| `src/pytb/job.py` | 773 | `run_translation` **461 dòng** = cả nửa file |
| `webui/music.py` | 630 | `_run_import` 130 |
| `webui/api/jobs.py` | 609 | `api_job_stream` 108, `api_job_chapters` 100, `gen` 88 |

### Frontend (hiện **không có** ratchet nào canh kích thước)

| file | dòng | dấu hiệu |
|---|---|---|
| `features/reader/ReaderPage.tsx` | **2179** | 32 `useState`, 26 `useEffect`, 17 `useCallback`, 1 hàm `ReaderPage()` ~2000 dòng |
| `features/library/LibraryPage.tsx` | 1066 | 1 component khổng lồ |
| `lib/api.ts` | 1058 | 71 hàm API không chia nhóm |
| `features/reader/useReaderTts.ts` | 1055 | 9 `useState` + 17 `useEffect` + 20 `useCallback`: 3 player trong 1 hook |
| `features/jobs/JobPage.tsx` | 699 | |
| `lib/copy.ts` | 614 | bảng chuỗi, ổn |
| `features/music/MusicPage.tsx` | 597 | |
| `features/music/MusicPlayer.tsx` | 462 | |

### 24 hàm > 80 dòng (Python), xếp theo độ dài

| dòng | vị trí | hàm |
|---|---|---|
| 461 | `src/pytb/job.py:313` | `run_translation` |
| 391 | `src/pytb/translate/chunks.py:55` | `_translate_chunk` |
| 261 | `src/pytb/translate/segments.py:494` | `_translate_segment_group` |
| 188 | `webui/library_db.py:276` | `scan` |
| 170 | `src/pytb/rules/store.py:174` | `merge_from_analysis` |
| 165 | `src/pytb/translate/segments.py:328` | `_translate_html_segments` |
| 156 | `src/pytb/translate/segments.py:171` | `translate_book_html_batch` |
| 148 | `apps/translate.py:29` | `main` (CLI, để yên) |
| 143 | `src/pytb/rules/store.py:807` | `sanitize` |
| 134 | `src/pytb/translator.py:83` | `__init__` |
| 130 | `webui/music.py:372` | `_run_import` |
| 125 | `src/pytb/engines/base.py:235` | `system_prompt` |
| 123 | `src/pytb/translate/segments.py:47` | `translate_html` |
| 116 | `src/pytb/tts/cache.py:514` | `put_item` |
| 108 | `webui/reader_book.py:286` | `parse_book` |
| 108 | `webui/api/jobs.py:502` | `api_job_stream` |
| 107 | `src/pytb/rules/text.py:413` | `prune_names` |
| 103 | `src/pytb/translate/names.py:34` | `_analyze_chapter_consistency` |
| 103 | `src/pytb/job.py:150` | `build_engine` |
| 100 | `webui/api/jobs.py:236` | `api_job_chapters` |
| 100 | `src/pytb/runner.py:285` | `_run` |
| 92 | `src/pytb/discord_notifier.py:15` | `send_translation_completed` |
| 88 | `webui/api/jobs.py:512` | `gen` (closure của SSE) |
| 84 | `src/pytb/rules/store.py:722` | `mapping` |

## 1. Nguyên tắc (áp dụng cho mọi bước)

1. **Move-only**: một commit = một file đích, một mục đích. Không sửa logic trong
   lúc di chuyển, kể cả khi thấy chỗ "dở".
2. **Public surface không đổi**: giữ `from x import y` cũ hoạt động (shim re-export
   như `translator/`, `global_rules.py` đang làm). Không đổi route, không đổi tên
   hàm API, không đổi chữ ký CLI.
3. **State dùng chung định nghĩa đúng 1 lần** (AGENTS §9): `_CACHE`, `_ANN_LOCK`,
   `tokenRef`… không được copy sang module mới.
4. **Tách theo *bước có tên*, không theo số dòng**: "đọc input", "validate output",
   "ghi checkpoint", "retry theo id" là ranh giới tốt; "phần thứ ba của hàm" thì không.
5. **Chỉ tách khi có test canh**: mỗi bước ghi rõ test phải xanh *trước và sau*.
6. **Ratchet chỉ được giảm**: sau mỗi bước chạy `python tools/qa/hygiene.py`, nếu
   chỉ số giảm thì `--write` để khoá lại (không được để phép giảm bị tiêu lại).
7. **Vùng dịch/segment là vùng nguy hiểm nhất** (marker rò = lỗi chất lượng nặng):
   mọi bước chạm `translate/` phải chạy thêm
   `python tools/qa/scan_segment_markers.py out.epub src.epub`.

## 2. Thứ tự làm (và vì sao)

| # | việc | vì sao trước |
|---|---|---|
| P0 | `tts/engine.py` 1180 → ≤ 900 | còn 20 dòng là **vỡ ratchet**; thêm 1 feature TTS là fail ngay |
| P1 | `job.py::run_translation` 461 → 4 hàm | nửa file là 1 hàm; mọi thay đổi đường ống dịch phải cuộn 461 dòng |
| P2 | `ReaderPage.tsx` 2179 → hook + panel | file lớn nhất repo, 32 state; càng để càng đắt |
| P3 | `translate/segments.py` + `chunks.py` | 4 hàm > 120 dòng nhưng rủi ro nhất → làm khi có thời gian đo QA |
| P4 | `useReaderTts.ts` 1055 → 3 hook | 3 player trong 1 hook, đang là nơi sinh bug (resume, pacing) |
| P5 | `lib/api.ts` 1058 → 6 file + index | cơ học, rủi ro ~0, làm lúc nào cũng được |
| P6 | `library_db.py`, `webui/api/jobs.py`, `i18n.py` | đang ổn; làm sau cùng cho gọn |
| P7 | thêm ratchet kích thước cho frontend (tuỳ chọn) | chỉ có ý nghĩa sau khi P2/P4/P5 xong |

## 3. Từng bước

### P0 — `src/pytb/tts/engine.py` (1180 → ≤ 900)

Hiện một file chứa 3 thứ: `SynthSlot` (khe model song song), `TTSEngine` (facade
cho web + cache) và `TTSCacheJob` (job pre-render chạy nền).

1. Chuyển `TTSCacheJob` (từ `class TTSCacheJob` → hết file) sang
   `src/pytb/tts/cache_job.py`, và `engine.py` import lại
   (`from .cache_job import TTSCacheJob`). Người dùng thật của class này là
   `pytb/tts/__init__.py` và `webui/reader.py` (import qua package), nên chỉ cần
   `__init__` trỏ đúng module mới; giữ re-export ở `engine.py` để đường import cũ
   (`from pytb.tts.engine import TTSCacheJob`) không chết.
2. Tách `SynthSlot` + vòng đời model (`_load`, `_build_tts`, `ensure_warm`,
   `_session`, `synth_slots`, `_extra_slot`, `_render_piece`) sang
   `src/pytb/tts/runtime.py`, `TTSEngine` uỷ thác. **Chỉ làm nếu P0.1 chưa đủ
   xuống 900** — mỗi lần tách chỉ một hướng.
3. Xong khi: `wc -l src/pytb/tts/engine.py` ≤ 900, `cache_job.py` ≤ 400.

Test: `tests.test_tts_audio`, `test_tts_cache_manifest`, `test_tts_mp3`,
`test_tts_prerender`, `test_webui_tts`, `test_webui_tts_cache`,
`test_webui_tts_prerender`, `test_webui_tts_stream`; smoke `/api/tts/cache/status`
và `/api/tts/chapter-audio?meta=1` ở port 5058.

Rủi ro: `TTSEngine` giữ `_CACHE` và lock **theo instance**; chuyển sang module mới
thì state phải theo instance, không được thành global của module mới (AGENTS §9).

### P1 — `src/pytb/job.py::run_translation` (461 → ≤ 80 mỗi hàm)

Đường ống dịch có 5 bước rõ ràng, hiện nằm liền mạch trong một hàm:

1. `_load_inputs(...)` — mở EPUB nguồn, đọc/khôi phục output, checkpoint.
2. `_plan_range(...)` — `from_chapter`/`to_chapter`/`segment_translation` → danh sách chương.
3. `_translate_chapters(...)` — vòng lặp chương: gọi translator, `progress_cb`,
   `checkpoint`, `save_epub`.
4. `_finish(...)` — đóng sách, thống kê, notifier, trả kết quả.
5. `run_translation` còn lại chỉ là ghép 4 bước trên + docstring.

Mỗi bước một commit; **không đổi thứ tự gọi** (checkpoint trước khi ghi EPUB là
ràng buộc đã học: mất checkpoint thì resume dịch lại từ đầu).

Test: `tests.test_job_core`, `test_checkpoint*`, `test_webui_jobs` (resume/stop),
và một job thật 2 chương qua UI 5058.

### P2 — `frontend/src/features/reader/ReaderPage.tsx` (2179 → ≤ 600)

Tách theo *nguồn trạng thái*, không theo khối JSX. 6 commit nhỏ, chạy
`reader-*.e2e.mjs` sau mỗi commit:

1. `useReaderDoc.ts` — `metaQuery`/`tocQuery`/`chapterQuery`, `blocksRef`,
   `frameReady`, iframe `onLoad`, điều hướng chương (`goChapter`, `requestedChapter`).
2. `useReaderPanels.ts` — 8 cờ panel (`toc/shortcuts/mobileMenu/settings/tts/ann/
   search/lookup`) + `openPanel` để chỉ một panel mở tại một thời điểm.
3. `useReaderShortcuts.ts` — toàn bộ `keydown` (Space/←/→/↑/↓/T///N/Esc/?),
   gồm cả listener gắn vào `contentWindow` của iframe (AGENTS §10c). Đây là hook
   **đã có test**: `reader-keys.e2e.mjs` 4 test.
4. `useReaderSync.ts` — đồng bộ vị trí hai thiết bị (`write only pos+settings`,
   guard 30 s, chỉ tiến) + reading stats.
5. `features/reader/panels/*.tsx` — mỗi `ReaderPanel` (TOC, cài đặt, ghi chú, tìm,
   giải thích, phím tắt, menu công cụ) thành file riêng, nhận props thay vì closure.
   Chú ý: dialog confirm/prompt trong root riêng phải tự bọc `MotionProvider` (§9).
6. `ReaderBar.tsx` / `ReaderTopBar.tsx` — thanh dưới (tiến độ, điều hướng) và thanh
   trên (tên sách, công cụ), để `ReaderPage` còn là *lắp ghép*.

Xong khi: `ReaderPage.tsx` ≤ 600 dòng; không file mới nào > 400; `--tts-bar-height`
vẫn do chính thanh đọc công bố qua `ResizeObserver` (đừng thay bằng hằng số).

Test sau mỗi bước: `npx tsc --noEmit`, `node --test frontend/tests/*.test.mjs`,
`reader-typography/selection/autoadvance/search-layout/keys` (12 test), cuối cùng
chạy cả `reader-*.e2e.mjs` (41 test: 40 pass, 1 skip là `AudioLines`).

### P3 — `src/pytb/translate/segments.py` (883) + `chunks.py` (806)

Chỉ tách ranh giới **vòng retry/validate** khỏi **gọi model** khỏi **parse output**:

- `_translate_segment_group` (261) → `_ask_model_group` + `_validate_and_repair_group`
  + `_apply_group_result` (đúng 3 việc nó đang làm tuần tự).
- `_translate_html_segments` (165) → `_segments_from_html` + `_translate_segments_loop`.
- `_translate_chunk` (391) → `_chunk_prompt`, `_chunk_request`, `_chunk_validate`,
  `_chunk_write`.
- Không đổi prompt, không đổi ngân sách CJK 20% **per segment** (AGENTS §3.7),
  không đổi điều kiện handoff sau 2 lần bị từ chối.

Test: `tests.test_segments`, `test_translator`, `test_hanviet_calque`,
`tools/qa/scan_segment_markers.py` trên ít nhất 3 EPUB đã dịch (0 leak), và 1 job
2 chương thật.

### P4 — `frontend/src/features/reader/useReaderTts.ts` (1055 → 3 hook ≤ 400)

Ba player đang chung một hook, chia theo *nguồn phát*:

1. `useParagraphBuffer.ts` — `chunkCacheRef`, `inflightRef`, `fetchParagraph`,
   `primeCache`, `paragraphAudio` (WAV theo câu, `/api/tts/stream`).
2. `useChapterPlayer.ts` — `loadBundle`, `playBundle` (byte map, `exact`, rAF
   sampler, `?from=`), `chapter_audio` meta cache.
3. `useMediaSession.ts` — `registerMediaSource`, `claimMediaOwner`,
   `setMediaOwnerPlaybackState`, freeze watchdog (chỉ **một** owner được ghi
   `navigator.mediaSession`).
4. `useReaderTts.ts` còn lại: state máy (`idle/loading/playing/paused`), `playFrom`,
   `pause`/`resume` (kèm `pausedAtRef`, `droppedRef`, `watchRestarted`), `seek`, `test`.

Interface trả về **giữ nguyên** (`state, error, currentItem, resumeItem, voice,
setVoice, rate, setRate, voices, status, play, pause, resume, toggle, stop, seek,
test, speakFrom`) để `ReaderPage`/`ReaderPanel` không phải sửa.

Test: `reader-tts-resume` (3), `reader-chapter-audio` (10), `reader-tts-highlight`,
`reader-chapter-pacing`, `background-audio` (biết trước 2 fail vì headless không
có tiếng).

### P5 — `frontend/src/lib/api.ts` (1058 → 6 file)

`lib/api/` theo domain: `jobs.ts`, `reader.ts`, `tts.ts`, `library.ts`, `music.ts`,
`config.ts`, `types.ts`; `lib/api/index.ts` **re-export toàn bộ** để 40+ chỗ
`import … from "../lib/api"` không phải sửa. Ràng buộc: `tests/test_links.py` đọc
literal `/api/...` trong `frontend/src` → path phải vẫn là chuỗi literal trong file
mới (nó tự walk cả thư mục, không cần sửa test).

Test: `npx tsc --noEmit`, `python -m unittest tests.test_links`, build.

### P6 — phần còn lại (làm lúc rảnh)

- `webui/library_db.py::scan` (188) → `_index_book(card)` + `_index_audio(card)`;
  test `test_library_index`, `test_webui_library`.
- `webui/api/jobs.py` (609): SSE (`api_job_stream` + `gen`) sang
  `webui/api/jobs_stream.py`, giữ nguyên route + `webui/links.py`.
- `webui/i18n.py` (833): `TRANSLATIONS` → `webui/i18n/{vi,en}.py`. **Phải thêm test
  "mọi key `vi` có `en`" trước** khi tách, nếu không sẽ mất khoá mà không ai biết.
- `webui/music.py::_run_import` (130) → `_import_from_url` + `_import_from_playlist`.
- `src/pytb/engines/base.py::system_prompt` (125) → hằng chuỗi theo mảnh (đọc dễ hơn).

### P7 — ratchet cho frontend (tuỳ chọn, sau khi P2/P4/P5 xong)

`tools/qa/hygiene.py` mới chỉ quét Python, nên `ReaderPage.tsx` đã lớn lên mà không
ai chặn. Đề xuất thêm 2 chỉ số vào chính script đó (không thêm công cụ mới):

- `frontend_modules`: số file `frontend/src/**/*.{ts,tsx}` quá 600 dòng;
- `frontend_god_components`: số file quá 1200 dòng.

Chốt baseline sau khi dọn xong, để không tái phát.

## 4. Không làm (có lý do)

- **`src/pytb/rules/store.py`**: vừa sửa xong logic relationships (latest-wins,
  `_refresh_user_fields_from_disk` merge từng cặp). Tách bây giờ là trộn rủi ro mới
  với vùng vừa ổn định — để ít nhất 1 tháng.
- **`apps/translate.py::main` (148)**: argparse của CLI; tách ra chỉ làm khó đọc
  luồng tham số. Giữ.
- **`lib/copy.ts` (614), `webui/i18n.py` TRANSLATIONS**: là *dữ liệu*, không phải
  logic. Chỉ tách khi cần (P6).
- **File 600–900 dòng**: không phải vấn đề. Ngưỡng đáng lo là > 1000 hoặc một hàm
  > 150 dòng.
- **Không đổi cấu trúc thư mục để "đẹp"**: mọi bước ở trên là tách file trong cùng
  package, không di chuyển package (trừ `webui/` → `src/pytb_web` đã nằm trong
  `docs/refactor-plan.md` và là việc khác).

## 5. Cách đo lại (dùng đúng lệnh này)

```bash
PY=/c/Users/phong/.conda/envs/translate-book/python.exe
cd /f/learning/py-translate-book

# file lớn (Python + frontend)
find src webui apps crawler -name "*.py" | xargs wc -l | sort -rn | head -12
find frontend/src -name "*.ts" -o -name "*.tsx" | xargs wc -l | sort -rn | head -12

# hàm Python > 80 dòng (nguồn của long_functions)
$PY tools/qa/hygiene.py            # phải ở baseline hoặc thấp hơn
$PY -m unittest                    # 668 OK / 1 skip là mức hiện tại

# frontend
cd frontend && npx tsc --noEmit && npm run build
node --test tests/*.test.mjs                                   # 88
node --test --test-concurrency=4 tests/*.e2e.mjs               # 76 / 74 pass / 2 fail
```

## 6. Ước lượng

| bước | commit | ước lượng | rủi ro |
|---|---|---|---|
| P0 | 1–2 | 1–2 h | thấp (có test TTS dày) |
| P1 | 4 | 3–4 h | trung bình (checkpoint/resume) |
| P2 | 6 | 1,5–2 ngày | trung bình (26 effect, e2e 41 test canh) |
| P3 | 4 | 1 ngày | **cao** (chất lượng dịch) |
| P4 | 4 | 1 ngày | trung bình (đã có 15 test TTS) |
| P5 | 1 | 1 h | ~0 |
| P6 | 4 | 1 ngày | thấp |
| P7 | 1 | 1 h | ~0 |

Thứ tự khuyến nghị: **P0 → P5 → P1 → P4 → P2 → P3 → P6 → P7** (P5 rẻ và cơ học,
P0 gấp vì sát trần ratchet; P3 để cuối vì tốn thời gian đo QA nhất).
