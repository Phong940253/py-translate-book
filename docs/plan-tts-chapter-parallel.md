# Kế hoạch: 2 engine cho pre-render, chia việc theo **chương**

Trạng thái hiện tại (commit `5f8cb1c`): đã có 2 engine, nhưng chia việc theo
**đoạn văn trong cùng một chương** — các chương vẫn chạy tuần tự.

Mục tiêu: mỗi engine nhận **một chương** (chapter-level parallelism), ví dụ
engine A render chương 27, engine B render chương 28 cùng lúc. Nhờ vậy:

* chương ngắn (1–2 đoạn) vẫn dùng được cả 2 engine — hiện tại loại chương này
  chỉ chạy 1 engine;
* engine đang **chờ dịch** một chương không chặn engine còn lại (nó nhận chương
  kế tiếp);
* đơn vị công việc trùng với đơn vị cache (mỗi chương = 1 file MP3 + 1 index),
  nên tiến độ/ETA và ghi đĩa rõ ràng hơn.

## 1. Hiện trạng (để so sánh)

| Thành phần | Hiện tại |
|---|---|
| Đơn vị chia việc | 1 đoạn văn (`TTSCacheJob._render_chapter` → `ThreadPoolExecutor`) |
| Số engine | `TTSEngine.prefetch_workers` (env `PYTB_TTS_WORKERS`, mặc định 2) |
| Cổng bật song song | `pending_chars >= _PARALLEL_MIN_CHARS` (1200) **theo từng chương** |
| Tiến độ | `ch_now` = chương đang render, `pieces_done/pieces_total` của chương đó |
| Đo được | 1 engine 39 ch/s → 2 engine 57 ch/s; pre-render 2 chương 78 s → 62 s |

Điểm yếu của cách hiện tại: chương cuối của dải thường chỉ còn 1 chương → tụt về
39 ch/s; chương ít đoạn cũng vậy; và một chương đang chờ dịch làm cả job đứng.

## 2. Thiết kế mới

### 2.1 Hàng đợi chương + N worker

```
TTSCacheJob.run()
├── lập kế hoạch: [(ch, items, chars)] cho toàn dải      ← biết trước tổng chữ
├── phase 1 (theo thứ tự): worker lấy chương kế tiếp
│     ├─ chapter_ready(ch)?  → render (engine của worker đó)
│     └─ chưa dịch?          → đẩy vào `parked`, lấy chương sau (skip-ahead)
└── phase 2: lần lượt chờ từng chương trong `parked`
      ├─ ready → render
      └─ hết hạn chờ (checkpoint đứng yên / job dịch đã completed) → skipped
```

* Mỗi worker = 1 `SynthSlot` (engine + lock riêng), chạy trong 1 thread.
* Một chương **chỉ** thuộc một worker → không có 2 thread ghi cùng file cache
  (`TTSChapterCache._base` khác nhau theo `book` + `ch`, nên ghi song song giữa
  các chương là an toàn; trong cùng chương vẫn tuần tự như hiện nay).
* `parked` giữ đúng thứ tự để `skipped_chapters` vẫn tăng dần.

### 2.2 Kế hoạch công việc lập trước (thay `_estimate`)

```python
plan = []          # [(ch, [(text, pieces)], chars)]
chars_total = sum(...)      # chính xác ngay từ đầu
```

Bỏ dần `_estimate()`/`chars_total` ghép dần, nhờ đó thanh tiến độ và ETA không
nhảy khi gặp chương trống/cached. Đoạn đã có trong cache vẫn được trừ ngay khi
lập kế hoạch (`disk.has_item`) — như hiện nay.

### 2.3 Trạng thái job (`cache_status()["job"]`)

Giữ nguyên các khóa cũ để UI không vỡ, thêm khóa mới:

| Khóa | Ý nghĩa |
|---|---|
| `ch_now` | chương nhỏ nhất đang render (tương thích UI cũ) |
| `active_chapters` | `[{ch, pieces_done, pieces_total}]` — đang render song song |
| `pieces_done/pieces_total` | tổng của cả dải (không còn là "của chương hiện tại") |
| `chars_done/chars_total` | tổng của cả dải, `chars_total` cố định từ đầu |
| `waiting_chapter` | chương đang chờ dịch (phase 2) |
| `skipped_chapters` | chương bỏ qua, tăng dần |
| `workers` | số engine thực tế đang dùng |

`rate` vẫn đo theo đồng hồ thực (`_note_synth`), nên ETA đúng khi 2 chương chạy
song song.

### 2.4 Ngưỡng và cấu hình

* Song song bật khi **tổng chữ của dải** ≥ `_PARALLEL_MIN_CHARS` (1200) — không
  còn xét theo từng chương.
* Số engine: `PYTB_TTS_WORKERS` (mặc định 2). Dự kiến thêm khóa
  `reader.tts_prefetch_workers` trong `config.yaml` để chỉnh bằng GUI (bước 5).
* `workers` luôn bị chặn bởi số chương còn phải render (không tạo 2 worker cho 1
  chương).

### 2.5 Dừng job

`stop()` đặt cờ; mỗi worker kiểm tra cờ ở ranh giới **đoạn văn** (như hiện nay)
và ở ranh giới **chương**; job chờ các worker hiện tại kết thúc rồi mới trả
`state="stopped"`. Không worker nào được bắt đầu chương mới sau khi có cờ.

## 3. Các bước thực hiện

| # | Việc | File | Kiểm chứng |
|---|---|---|---|
| 1 | Tách phần "render 1 chương" thành `_render_unit(ch)` (đã có `_render_chapter`) trả về `(chars_done, ok)` | `webui/reader.py` | test cũ vẫn xanh |
| 2 | Lập kế hoạch trước (`render_plan`) + `chars_total` cố định; bỏ `_estimate` khỏi vòng lặp | `webui/reader.py` | test tiến độ: `chars_total` không đổi, `chars_done` tăng đơn điệu |
| 3 | Vòng lặp chương → hàng đợi + `workers` thread, mỗi thread một `SynthSlot`; skip-ahead cho chương chưa dịch, `parked` cho phase 2 | `webui/reader.py` | test: 2 chương cùng render một lúc (assert giao nhau), chương 1 đoạn vẫn chạy 2 engine |
| 4 | `status()` thêm `active_chapters`; `waiting_chapter`/`skipped_chapters` giữ nguyên | `webui/reader.py` | test status |
| 5 | UI v1 + v2: "Đang render chương 27, 28 · 2 luồng" / "Chờ dịch chương N…" | `webui/static/reader.js`, `frontend/src/features/reader/ReaderPage.tsx`, `webui/i18n.py`, `frontend/src/lib/api.ts` | xem bằng mắt + `npm run build`, `tsc --noEmit` |
| 6 | (tuỳ chọn) đưa số engine vào `config.yaml` + GUI Settings | `webui/config_schema.py`, `webui/app.py` | test cấu hình |
| 7 | Đo lại trên sách thật: 1 engine / 2 engine, dải 5 chương ngắn + 5 chương dài | `.tmp/bench_prerender.py` | ghi số vào README |

Ước lượng: bước 1–4 khoảng 1–2 giờ; bước 5 khoảng 30 phút; bước 6–7 tuỳ chọn.

## 4. Test cần có

`tests/test_webui.py` (nhóm TTS disk cache):

1. `test_chapter_level_parallelism`: 2 engine giả, 2 chương × 1 đoạn, đo khoảng
   thời gian chồng nhau của 2 chương → phải có 2 chương render đồng thời.
2. `test_small_chapters_use_both_engines`: 4 chương × 1 đoạn ngắn (dưới ngưỡng
   cũ) → cả 2 engine đều được gọi.
3. `test_unready_chapter_does_not_block_the_other_worker`: chương 2 chưa dịch,
   chương 3 đã dịch → chương 3 render trong phase 1, chương 2 render khi dịch
   xong (hoặc vào `skipped_chapters` nếu hết hạn).
4. `test_skipped_chapters_are_ordered_and_counted`: `[27, 28]`, `ch_done` = số
   chương của dải, thanh tiến độ đạt 100%.
5. `test_stop_during_parallel_render`: `stop()` khi 2 worker đang chạy → không
   chương mới nào bắt đầu, `state == "stopped"`, cache của chương đã xong vẫn
   đọc được.
6. `test_single_worker_still_sequential` (`PYTB_TTS_WORKERS=1`): hành vi cũ.
7. `test_no_duplicate_chapter_writes`: mỗi chương vào cache đúng 1 lần
   (`inspect_cache` của từng chương, không có đoạn trùng).

Chạy: `/c/Users/phong/.conda/envs/translate-book/python.exe -m unittest discover -s tests -q`
(hiện 463 test OK, 1 skipped).

## 5. Rủi ro và cách xử lý

| Rủi ro | Xử lý |
|---|---|
| RAM: mỗi engine thêm ~0.7 GB | mặc định 2, `PYTB_TTS_WORKERS=1` để tắt; ghi rõ trong README |
| Hai worker cùng parse chương (`BookDoc._chapter_data` đang build trong lock) | chấp nhận: parse ~10 ms, chỉ chặn ngắn; không cần đổi |
| Ghi đĩa song song | an toàn theo thiết kế (file theo `book`+`ch`); `put_item` đã có lock riêng cho index |
| Chương chờ dịch làm lệch thứ tự `skipped_chapters` | `parked` giữ thứ tự, phase 2 duyệt theo thứ tự |
| Tiến độ/ETA sai khi 2 chương chạy | `chars_total` cố định + `rate` theo đồng hồ thực |

## 6. Tiêu chí nghiệm thu

* Dải 5 chương ngắn (~800 ký tự/chương): nhanh hơn ≥ 30% so với 1 engine (hiện
  tại gần như không lợi vì chương ngắn).
* Dải 2 chương như bài đo cũ: từ 62 s xuống ≤ 55 s.
* Không có chương nào bị render 2 lần; cache từng chương đủ đoạn.
* Chương chưa dịch: không tổng hợp tiếng nguồn, hiện "Chờ dịch chương N…", hết
  hạn thì vào `skipped_chapters`.
* `python -m unittest discover -s tests -q` xanh; `tsc --noEmit` + `npm run build`
  sạch; panel đọc hiện đúng 2 chương đang render.
