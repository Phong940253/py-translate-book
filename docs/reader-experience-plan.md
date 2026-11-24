# Kế hoạch nâng trải nghiệm đọc

> Trạng thái: **P0 và P1 đã làm** (mục 1–9), P2 còn nguyên. Số đo lấy trên máy này,
> tháng 11. Kết quả từng mục ở §Kết quả cuối file.
> Mỗi mục ghi *vấn đề đo được* → *cách làm (file cụ thể)* → *test canh* → *cỡ*.
> Cỡ: S ≤ ½ ngày, M ≈ 1 ngày, L ≥ 2 ngày.

---

## 0. Chỗ đang đứng (đo được)

| Thứ | Hiện tại |
|---|---|
| `ReaderPage.tsx` | **1059 dòng**, 19 `useState` — mọi mục P0 dưới đây sẽ chạm file này |
| Panel/khung | 9 panel + 3 dialog (`panels/`): toc · search · notes · tts · settings · footnote · lookup · menu · shortcuts |
| Cài đặt đọc | **14 trường** (`size, lh, width, margin, gap, indent, ls, align, family, breakWords, overrideFont, pageTheme, mode, columns`), 7 theme, 2 chế độ (cuộn / lật, 1–2 cột) |
| Phím tắt | 11: `← → ↑ ↓ Space t / n ? Esc` — **không có phím cho cỡ chữ** |
| Vị trí đọc | `pos = {v, ch, pct, item}`; `pct = ch / total` (chỉ theo **chương**), `pos.item` chỉ dùng cho **TTS**, không dùng để khôi phục chỗ đọc |
| Kích thước chương | 11 187 · 8 354 · 12 400 · 11 899 · 10 881 ký tự (5 chương mẫu của *都重生了谁谈恋爱啊*) → trung vị **~11,2k ký tự ≈ 11–13 phút ≈ 26 màn hình** 390×844 |
| Thống kê | `chapters[path][ch] = {seconds, visits, lastReadAt}` **chỉ trong localStorage**; `/api/reading/sync` chỉ gửi `days` + `books` → dấu "đã đọc" không sang thiết bị khác |
| Ghi chú | `NotesPanel` chỉ sắp theo chương: không tìm, không lọc màu, không xuất |
| Tra cứu | Bôi đen → gọi model **mỗi lần**, không cache (`webui/lookup.py:explain`) |
| Không có | bookmark/ghim đoạn · ETA · % trong chương · vuốt/chạm lật trang · cài đặt riêng từng sách |
| Theme | `app` theo **system** (`lib/theme.tsx` `prefers-color-scheme`), không theo giờ |

**Đọc lâu là mất chỗ.** Tải lại trang (điện thoại tự đóng tab, PWA bị đẩy khỏi
bộ nhớ) → mở lại đúng chương nhưng **về đầu chương**: với chương 11k ký tự là mất
~26 màn hình. `pos.item` đã lưu nhưng chỉ đường TTS dùng — không có ai khôi phục
cuộn. Đây là mục P0 số 1 vì nó *đang sai*, không phải thiếu tính năng.

> **Đã sửa** (mục 1): `pos.sc` (tỉ lệ cuộn) + `pos.part`, khôi phục sau khi chương
> render, kể cả khi URL mang `?n=` (link "Đọc tiếp").

---

## P0 — đang sai hoặc thiếu ngay khi đọc lâu

### 1. Nhớ chỗ trong chương, không chỉ số chương (S)

- **Vấn đề**: như trên. Không test nào canh (e2e reader hiện mở chương rồi thoát).
- **Làm**: `hooks/useReaderSync.ts` ghi thêm `pos.item` (đang có) + `pos.scroll`
  (0–1, tỉ lệ `scrollTop / (scrollHeight - clientHeight)`, debounce 400 ms, chỉ
  ghi khi **không** đang phát TTS vì lúc đó vị trí do audio điều khiển).
  `ReaderPage.tsx`: sau khi chương render xong (`frameReady`), nếu có
  `pos.item`/`pos.scroll` thì cuộn tới đoạn đó bằng `buildBlockMap()` (đúng hàm
  `jumpToAnnotation` đang dùng) — một lần, `behavior: "instant"`, rồi bỏ cờ.
  Ghi `pos.scroll` là **tỉ lệ** nên đổi cỡ chữ / bề rộng vẫn đúng chỗ tương đối.
- **Test**: `frontend/tests/reader-position.e2e.mjs` — cuộn tới đoạn 30, reload,
  đo `scrollTop` lệch < 5 %; và "không khôi phục khi đang phát audio".
- **Rủi ro**: ghi quá nhiều → giữ debounce + chỉ gửi khi `ch`/`item`/`scroll`
  đổi quá 2 %.

### 2. Tiến độ đọc thật: % cả sách + thanh mảnh (S)

- **Vấn đề**: header chỉ có `chương 12/768`; không biết đã đọc bao xa *trong*
  chương, và `pct` hiện tại nhảy 0,13 % mỗi chương (768 chương) nên vô dụng khi
  cuộn.
- **Làm**: hàm thuần `lib/readerProgress.mjs`: `bookPercent({ch, total, scroll})
  = ((ch - 1 + scroll) / total) * 100`. Thanh 2 px ở đáy header (`ReaderPage`,
  `aria-hidden`, `transform: scaleX()` để không gây layout) + số `%` trong
  `TocPanel` cạnh "chương X/Y" và ở `MobileMenu`.
- **Test**: `reader-progress.test.mjs` (biên: chương 1 đầu sách = 0, chương cuối
  cuộn hết = 100, total 0 không NaN); e2e: cuộn → `%` tăng, không có CLS
  (`layout-shift.e2e.mjs` ≤ 0,02).

### 3. "Còn bao lâu?" cho chương và cả sách (S)

- **Vấn đề**: không có ETA ở đâu cả; người đọc 768 chương không biết còn 3 hay 30
  giờ.
- **Làm**: `lib/readerProgress.mjs` thêm `readingSpeed()` — trung vị `chars /
  seconds` từ `stats.chapters[path]` (≥ 3 chương mới tin), mặc định
  **1 000 ký tự/phút** (≈ 5,5 phút cho chương 5,5k). ETA chương = `chars / speed`,
  ETA sách = `(total - ch + 1) × medianSecondsPerChapter`. Hiện trong `TocPanel`
  ("còn ~2 giờ 40 phút") + tooltip ở chip header.
- **Test**: unit (chưa đủ dữ liệu → dùng mặc định; tốc độ lấy từ stats; không
  hiện số âm); e2e: chuỗi ETA khớp `^\s*còn ~`.

### 4. Đọc đêm: theme tự đổi theo giờ + lớp ấm (S)

- **Vấn đề**: theme `app` chỉ theo system; người đọc 23h vẫn nhận nền sáng nếu
  máy không bật dark mode. Không có cách giảm ánh sáng xanh ngoài đổi theme.
- **Làm**: `settings.autoNight: "off" | "22-6" | "19-7"` (mặc định `off` — không
  đổi hành vi ai đang dùng). `lib/theme.tsx`/`applyFrameTheme` chọn theme hiệu
  dụng khi trong khung giờ; thêm `--rd-warm: 0…1` (overlay `background: rgb(255
  190 120 / var(--rd-warm))`, `mix-blend-mode: multiply`, `pointer-events: none`)
  + slider "Đèn nền ấm" trong `SettingsPanel`.
- **Test**: `reader-night.test.mjs` (hàm `effectiveTheme(settings, now)` thuần:
  trong/ngoài khung giờ, qua nửa đêm, `autoNight: off` giữ nguyên);
  e2e: đặt giờ bằng Playwright `page.clock` → nền iframe đổi, `--rd-warm` có
  hiệu lực khi slider > 0.
- **Vì sao không theo cảm biến sáng**: web không có API đó; đoán theo giờ là đủ
  và giải thích được.

### 5. Phím tắt cho cỡ chữ và kiểu chữ (S)

- **Vấn đề**: đổi cỡ chữ phải mở panel → 3 lần chạm; đang đọc mà muốn phóng to
  là mất chỗ.
- **Làm**: `hooks/useReaderShortcuts.ts` thêm `+`/`=`, `-`, `0` (reset) cho `size`,
  `Shift+↑/↓`? không — giữ tối thiểu: `+` `-` `0` cho cỡ chữ. Cập nhật
  `ShortcutsDialog` (nó render từ một mảng, đừng để lệch với listener) và
  `tests/test_links.py` không liên quan.
- **Test**: mở rộng `reader-keys.e2e.mjs` — ấn `+` 2 lần → `--rd-size` tăng đúng
  1 px mỗi lần và **không** cuộn trang; `0` về mặc định; danh sách trong
  `ShortcutsDialog` chứa đúng các phím đang bắt (test so hai nguồn).

---

## P1 — không mất dấu vết của những gì đã đọc

### 6. Dấu "đã đọc" trong mục lục (M)

- **Vấn đề**: `TocPanel` là danh sách phẳng 768 dòng, không phân biệt chương đã
  đọc; muốn biết "đọc tới đâu rồi" phải nhớ số.
- **Làm**: `stats.chapters[path]` đã có `seconds/visits/lastReadAt` → dấu chấm
  (`đã đọc` = seconds ≥ 20, `đang đọc` = chương hiện tại) và một dòng "Tiếp tục
  chương chưa đọc đầu tiên" ở đầu panel. Không thêm request: đọc từ
  `lib/readingStats.ts` sẵn có.
- **Test**: unit cho `chapterMarks(stats, path, total)`; e2e: đọc chương 3 rồi
  quay lại TOC → chương 3 có `data-read="done"`.
- **Ghi chú**: dữ liệu này **chỉ ở máy đang đọc** (xem §"không làm" — sync
  per-chapter cần đổi payload `/api/reading/sync`).

### 7. Ghim đoạn (bookmark) tách khỏi highlight (M)

- **Về sao**: highlight là "chỗ này hay", bookmark là "quay lại đây" — dùng
  annotation với `quote` rỗng sẽ làm hỏng `parts[]` và highlight dò theo quote.
- **Làm**: `bookmarks: [{ch, item, scroll, at}]` trong sidecar `.reader.json`
  (server đã merge state, chỉ cần `webui/reader_*.py` chấp nhận khoá mới + test
  schema), phím `b` để ghim/bỏ, danh sách trong `NotesPanel` (tab "Ghim") và dấu
  ở TOC.
- **Test**: `tests/test_webui_reader.py` (khoá mới được giữ khi merge, không phá
  `pos`/`settings`, chặn mảng quá dài); e2e: `b` → reload → ghim còn, bấm vào thì
  nhảy đúng đoạn.

### 8. Ghi chú & đánh dấu dùng được thật (M)

- **Vấn đề**: panel chỉ liệt kê (85 dòng). Sách 700 chương có 200 highlight là
  không tìm nổi; không xuất được để học lại.
- **Làm**: ô tìm (lọc `quote` + `note`, giống `TocPanel` dùng `tocQuery`), chip
  lọc theo 4 màu, sắp xếp "theo chương / mới nhất", nút **Xuất Markdown** (blob
  client-side, `# Chương 12 — <title>`, `> quote` + note) — không cần route mới.
- **Test**: unit (lọc + sinh markdown, escape `>`); e2e: gõ từ khoá → còn đúng
  số mục; xuất tải file có `download` attribute.

### 9. Cache kết quả tra cứu (S)

- **Vấn đề**: bôi đen lại đúng câu vừa tra (rất hay xảy ra khi đọc) → gọi model
  lần nữa, tốn tiền và chậm.
- **Làm**: `webui/lookup.py` bọc `explain()` bằng cache file
  `var/cache/lookup/<sha1(text|ctx|engine)>.json`, TTL 30 ngày, `?refresh=1` để
  bỏ qua. Route không đổi (`/api/reader/lookup` đã có trong `links.py`).
- **Test**: hai lần gọi cùng input → 1 lần gọi model (patch `_call`), `refresh=1`
  gọi lại; cache không ghi khi model lỗi.

---

## P2 — hoàn thiện

### 10. Lật trang bằng chạm và vuốt (M)

- Chỉ ở `mode: "page"` (`.rd-content` cuộn ngang). Vùng chạm trái/phải 22 % bề
  rộng → chương trước/sau; giữa → ẩn/hiện thanh. Vuốt ngang (≥ 60 px, < 500 ms)
  cũng lật. **Không** làm ở `mode: "scroll"` (đang cuộn dọc).
- Phải chừa vùng bôi đen: chỉ nhận chạm khi `selectionInfo()` rỗng và chạm <
  300 ms.
- Test: `reader-pageturn.e2e.mjs` — chạm mép phải → chương +1, chạm giữa → thanh
  đọc ẩn, và bôi đen một câu **không** lật trang.

### 11. Tự ẩn header khi cuộn xuống (S)

- Trả lại ~56 px chiều cao (đo: header `sm+` 858×44, dải điện thoại ~40 px). Ẩn
  khi cuộn xuống > 120 px, hiện lại khi cuộn lên hoặc chạm đỉnh. Dùng
  `transform: translateY(-100%)` + `transition` (không animate `height`).
- Test: e2e đo `getBoundingClientRect().top` trước/sau khi cuộn; CLS vẫn 0.

### 12. Cài đặt riêng cho từng sách (M)

- Truyện chữ và sách có hình cần cỡ chữ/bề rộng khác nhau; hiện `settings` là
  một bộ dùng chung cho mọi sách (localStorage + sidecar).
- Làm: `bookSettings[path]` ghi đè lên bộ chung, nút "Chỉ áp dụng cho sách này"
  trong `SettingsPanel`; server đã merge `settings` vào `.reader.json` nên không
  cần route mới.
- Test: unit (merge, xoá override về mặc định); e2e: đổi cỡ chữ ở sách A, mở sách
  B vẫn cỡ cũ.

### 13. Ảnh minh hoạ: bấm để phóng to (S)

- Chỉ làm **nếu** sách có `items[].type == "img"` (đo trước bằng một script đếm
  trên `var/books`; nếu 0 ảnh trong toàn thư viện thì bỏ mục này).
- `<button>` bọc `img` → dialog toàn màn hình, `Escape` đóng, kính lúp trên
  desktop.

---

## Đã cân nhắc, **không** làm

| Ý | Vì sao không |
|---|---|
| Sync "đã đọc" theo từng chương lên server | `/api/reading/sync` đang merge theo `days`+`books`; thêm `chapters` là đổi định dạng dữ liệu của 3 thiết bị và cần luật xung đột. Chỉ làm khi có người thực sự đọc 2 máy luân phiên. |
| EPUB CFI / highlight theo offset | Hiện dùng `quote` + `parts[]` theo từng đoạn — đã đúng khi chương render lại. CFI là viết lại toàn bộ annotation để đổi lấy lợi ích không ai thấy. |
| Tự chỉnh độ sáng màn hình | Web không có API; giả lập bằng overlay tối chỉ làm chữ xám. Lớp ấm ở P0-4 là mức trung thực. |
| Animation lật trang | Cần dựng lại layout 2 trang và đo CLS; lợi ích cảm giác, không phải khả năng đọc. Để sau P2. |
| Đổi mặc định (theme tối, cỡ chữ, chế độ lật) | Người dùng đang đọc với mặc định hiện tại; mọi thứ trên là **tuỳ chọn**, mặc định giữ nguyên. |

---

## Thứ tự và điều kiện tiên quyết

1. **Cổng kích thước frontend** (P0 của `docs/cleanup-frontend.md`): thêm
   `frontend_big_modules`/`frontend_god_files` đã có trong `tools/qa/hygiene.py`
   — `ReaderPage.tsx` 1059 dòng vượt trần 600, nên mọi mục dưới đây phải kèm
   việc **tách** chứ không thêm vào file đó.
2. Tách `ReaderPage.tsx` hai bước (move-only): (a) selection + lookup + footnote
   ra hook/panel; (b) đồng bộ vị trí + phím tắt ra hook. Xong mới làm P0.
3. P0 theo thứ tự 1 → 2 → 3 → 4 → 5 (1 và 2 dùng chung `pos.scroll`; 3 dùng
   chung `readerProgress.mjs`; 4 và 5 độc lập, làm sau).
4. P1 6 → 7 → 8 → 9; mục 7 cần sửa schema sidecar nên làm cùng lượt với test
   `test_webui_reader.py`.
5. P2 khi P0/P1 đã ổn định ≥ 1 tuần dùng thật.

Mỗi mục: 1 commit, kèm test **đỏ khi bỏ bản vá** (sabotage), và cập nhật
`AGENTS.md` §11 nếu số test/asset đổi.

## Đo lại sau mỗi mục

```bash
$PY -m unittest                                  # 728 OK (1 skip) là mốc hiện tại
$PY tools/qa/hygiene.py                          # 9/9 ở baseline
node --test --test-force-exit frontend/tests/*.test.mjs
E2E_BASE_URL=http://127.0.0.1:5064/ node --test --test-force-exit \
    --test-concurrency=4 frontend/tests/*.e2e.mjs # 84 test / 81 pass / 2 AudioLines
cd frontend && npx tsc --noEmit && npm run build
```

Thêm riêng cho kế hoạch này: `layout-shift.e2e.mjs` phải giữ **≤ 0,02** (thanh
tiến độ và header tự ẩn là hai thứ dễ làm nhảy layout nhất), và mọi panel mới
phải mở được bằng bàn phím (`focus-ring` + `Escape`).


---

## Kết quả (đã làm)

Chín mục P0/P1 ở trên đã xong trong một lượt. Ghi lại cái đã đổi và cái đo được,
để lần sau không phải đọc lại code.

### P0-1 · Nhớ chỗ trong chương

- `hooks/useReaderScroll.ts` (mới): đo tỉ lệ cuộn của **iframe** (`scrollingElement`,
  `scrollLeft` ở chế độ lật), gom về một phép đo mỗi `requestAnimationFrame`, và
  giữ `anchorRef` (tỉ lệ) + `dirtyRef` (cần ghi). Kèm `applyScrollRatio()` và
  `itemAtScroll()` (đoạn ở đỉnh khung nhìn, đọc từ `BlockMap` chứ không quét DOM).
- `useReaderSync.ts` ghi `pos.sc`, `pos.item`, `pos.part`; **vòng 4 s** ghi vị trí
  đang "bẩn" — chạy cả khi đang đọc aloud, vì người đọc hay cuộn trước giọng đọc.
- `ReaderPage.tsx` khôi phục sau `frameReady`, áp lại một lần ở 400 ms cho ảnh/font
  về muộn; **bỏ qua khi TTS đang khôi phục** (hai lệnh cuộn giành nhau thì không
  lệnh nào thắng).
- Lỗi thật đã lộ ra khi viết test: nhánh "URL có `?n=`" thoát sớm nên **link "Đọc
  tiếp" không bao giờ khôi phục chỗ trong chương**. Nay vị trí trong chương được
  khôi phục ở cả hai nhánh; `restoreTick` đánh thức effect khi sidecar về sau khi
  chương đã load.
- Test: `reader-scroll-memory.e2e.mjs` (2) — cuộn 50 % rồi chờ PUT có `sc` ∈
  (0,3; 0,7) và `item`; mở lại với `sc: 0.5` thì dừng ở 40–60 %. Bỏ dòng ghi `sc`
  hoặc bỏ `restoreTick` → cả hai đỏ.

### P0-2 · % cả sách + thanh 2 px

`lib/readerProgress.mjs` (mới, hàm thuần): `scrollRatio`, `bookPercent`,
`charsPerMinute`, `medianChapterSeconds`, `chapterEtaSeconds`, `bookEtaSeconds`,
`chapterMarks`, `nextUnreadChapter`, `parseNightWindow`, `inNightWindow`,
`effectivePageTheme`. 7 unit test (`reader-progress.test.mjs`), có biên: chương 1
đầu sách = 0 %, chương cuối cuộn hết = 100 %, `total = 0` không NaN.

Thanh tiến độ và số `%` được **vẽ trực tiếp vào DOM qua ref** (`progressOf(sc)`),
không `setState`: mỗi vòng cuộn mà re-render `ReaderPage` là remount iframe chương.

### P0-3 · ETA

`bookEtaSeconds` từ `stats.chapters` (tốc độ đọc thật, **≥ 3 chương** mới tin,
dưới thì 1 000 ký tự/phút); `TocPanel` nhận `eta` + `continueChapter` + `marks`.

### P0-4 · Đọc đêm

`settings.autoNight: "off" | "22-6" | "19-7"` (mặc định `off`) + `settings.warm`
(0…1). `ReaderPage` áp `effectivePageTheme` (đồng hồ 5 phút) và lớp ấm nhân
`--rd-warm`; `SettingsPanel` có hàng chọn khung giờ + slider.

### P0-5 · Phím cỡ chữ và ghim

`panels/shortcutList.ts` (mới) — **một** mảng `READER_SHORTCUTS` vừa render
`ShortcutsDialog` vừa là nguồn cho listener, nên bảng phím không thể lệch với
phím thật. Thêm `+ = - _ 0` (cỡ chữ) và `b B` (ghim).

### P1-6 · Dấu đã đọc trong mục lục

`chapterMarks()` (localStorage stats) → `TocPanel` vẽ chấm "đã xong / đang đọc",
và nút "Tiếp tục chương chưa đọc" (`data-testid="toc-continue"`).

### P1-7 · Ghim tách khỏi highlight

- `hooks/useReaderBookmarks.ts` (mới) + `panels/NotesPanel.tsx` tab "Ghim".
- `webui/reader_state.py`: `_clean_bookmark` (cắt 200 ký tự, id bắt buộc),
  `merge_bookmarks` **hợp theo `id`** (hai thiết bị mỗi bên biết một nửa danh
  sách), trần 300 ghim, và khoá `unbookmark` cho xoá tường minh. Không bao giờ là
  annotation rỗng `quote` — `parts[]` và `findQuote()` sẽ vỡ.
- Ghim lưu `{id, ch, item, sc, quote, at}`; bấm vào ghim = `goChapter(ch)` +
  `pendingScRef = {ch, sc}` nên về đúng dòng.
- Test: `test_bookmarks_of_two_devices_are_a_union_not_a_replacement` (python) +
  `reader-bookmarks.e2e.mjs` (2: `b` gửi PUT có `sc`/`quote`/`id`; panel liệt kê
  và xoá bằng `unbookmark`).

### P1-8 · Ghi chú dùng được

`NotesPanel` có ô tìm (quote + note), hàng chip lọc màu, hai tab kèm số đếm, và
`notesMarkdown()` xuất Markdown (Blob + `a.download`, không cần server).

### P1-9 · Cache tra cứu

`webui/lookup.py`: `CACHE_VERSION`, `CACHE_TTL` 30 ngày, trần 2 000 file, ghi
atomic `.part` + `os.replace`, `_prune_cache` theo mtime. `explain(..., refresh)`
trả `{"cached": true}` khi trúng; route nhận `refresh`; UI có nút "Tra lại".
Hỏng thư mục cache **không** làm hỏng tra cứu (test riêng).
`tests/web_support.py` trỏ `paths.CACHE_DIR` vào tmp để test không đọc/ghi cache
thật của người dùng.

### P1 (phát sinh) · Đọc lại đúng **câu** đang đọc

Yêu cầu P1 thứ hai: nhảy tới chương đang đọc aloud thì phải vào đúng câu, không
phải đầu đoạn. `ttsTimeline.partSeconds(item, part)` (tỉ lệ sample của các câu
trước × `dur`), `useChapterBundle.startPart` seek vào giữa paragraph trên đường
bundle, `useReaderTts.speakFrom(index, part)` bỏ qua `part` chunk đầu trên đường
stream. `pos.part` được lưu cùng vị trí.
Test: `tts-timeline.test.mjs` (`partSeconds`) + 2 test mới trong
`reader-tts-resume.e2e.mjs` — mở sách với `pos.part = 2` thì `__playFrom[0] ≈ 2 s`
(đỏ nếu bỏ seek), và vị trí đã lưu có `part ≥ 1`.

### Kích thước file sau lượt này

`ReaderPage.tsx` **1 105 dòng** (đỉnh tạm 1 226 khi thêm tính năng, nên đã tách
`panels/ReaderHeader.tsx` 210 dòng — move-only, không đổi hành vi). Vẫn trên trần
600 của `frontend_big_modules` (baseline 4, đúng 4); mục "tách ReaderPage" của
`docs/cleanup-frontend.md` vẫn còn nguyên, giờ nhẹ hơn ~160 dòng.

### Đo lại

```bash
$PY -m unittest                                  # 731 OK (1 skip)
$PY tools/qa/hygiene.py                          # 9/9 baseline (frontend_god_files 0)
node --test --test-force-exit frontend/tests/*.test.mjs        # 137 pass
E2E_BASE_URL=… node --test --test-force-exit --test-concurrency=4     frontend/tests/*.e2e.mjs                     # 90 test / 87 pass / 2 AudioLines / 1 skip
```
