# Đề xuất cải thiện UI/UX — toàn bộ WebUI

Đo trên app thật (`python -m webui.app`, `http://127.0.0.1:5000`) bằng Playwright:
**12 route × 2 viewport** (desktop 1366×900, điện thoại 390×844), mỗi trang đo
contrast từng đoạn text theo WCAG, kích thước mọi target bấm được, tràn ngang,
số control, thời gian tới nội dung (TTI) và dung lượng tải.

## Số đo hiện tại

| Trang | Control | Text fail contrast | Overflow ngang | TTI (desktop / phone) |
|---|---|---|---|---|
| Tổng quan | 29 | 25 | 0 | 2,1 s / 2,1 s |
| `/jobs` | 13 | 6 | 0 | **404 – Không tìm thấy trang** |
| Job dịch mới | 33 | 33 | 0 | 2,0 s / 2,0 s |
| Job dịch (chi tiết) | **235** | **217** | 0 | 2,2 s / 2,0 s |
| Thư viện | 173 | 79 | 0 | 2,2 s / 2,2 s |
| Minh hoạ | 13 | 8 | 0 | 2,1 s / 2,1 s |
| Nhạc nền | 129 | 26 | 0 | 2,0 s / **7,7 s** |
| Thống kê đọc | 16 | 35 | 0 | 2,1 s / 2,0 s |
| API Keys | 57 | 33 | 0 | 2,1 s / 2,0 s |
| Cài đặt dịch | 43 | 38 | 0 | 2,0 s / **4,4 s** |
| config.yaml | 16 | 9 | 0 | 2,0 s / 2,1 s |
| Giao diện | 26 | 13 | 0 | 2,1 s / 2,2 s |

Bundle: **670 KB JS (1 chunk) + 67 KB CSS**; mỗi trang tải 757–975 KB.

Mức ưu tiên: **P0** = sai/lỗi người dùng gặp ngay · **P1** = rõ ràng, hiệu quả ·
**P2** = hoàn thiện. Công sức: S ≤ ½ ngày, M ≈ 1 ngày, L ≥ 2 ngày.

---

## P0 — những chỗ đang sai

### 1. Bốn trang không vào được trên điện thoại (S)
Sidebar 10 mục bị ẩn dưới `md`, bottom-nav chỉ có 5 mục (Tổng quan, Dịch mới,
Thư viện, Nhạc, Cài đặt). Kiểm tra link vào từng trang:

| Trang | Vào được trên phone? |
|---|---|
| Thống kê đọc | có (link ở Tổng quan) |
| API Keys | chỉ qua gợi ý nhỏ trong form Dịch mới |
| Cài đặt dịch / YAML | chỉ qua gợi ý nhỏ trong form Dịch mới |
| **Minh hoạ** | **không có link nào ngoài sidebar** |

**Đề xuất:** mục thứ 5 của bottom-nav đổi từ "Cài đặt" thành **"Khác"**, mở
bottom-sheet liệt kê đủ 10 đích (kèm theme + mở reader), hoặc thêm sheet "⋯" cạnh
header. Trang `/settings` thêm một khối "Đi tới" trỏ Thống kê / Minh hoạ / API
Keys / Cài đặt dịch / YAML.

### 2. `/jobs` trả về 404 (S)
URL tự nhiên nhất của app là danh sách job, hiện chỉ có danh sách rút gọn
(6 dòng) trên Tổng quan. **Đề xuất:** trang `/jobs` thật — bảng job có lọc theo
trạng thái + tìm theo tên sách, dùng lại `GET /api/jobs` và `ChapterTable`/pill
sẵn có; giữ `/jobs/:id` nguyên. Tối thiểu: 302 về `/`.

### 3. Chữ mờ không đọc được (S)
Token `--color-faint` fail WCAG AA (4.5:1) ở **3/5 theme** trên nền `surface`, và
fail trên `surface-2` ở **cả 5 theme** — trong khi nó được dùng **103 lần**, phần
lớn cho thông tin thật (ngày sửa, số chương, %, "đang dịch"…). Đo được:

| theme | faint hiện tại | ratio | cần |
|---|---|---|---|
| dark | `#6f7d8f` | 3,77 | `#7d8b9d` |
| light | `#8491a1` | 2,83 | `#626f7f` |
| sepia | `#96836c` | 2,92 | `#77644d` |
| deep-yellow | `#88795f` | 3,78 | `#95866c` |

Thêm nữa: **24 chỗ `text-[10px]`**, 77 chỗ cỡ 10–11px. **Đề xuất:** đổi 4 giá trị
`--color-faint` ở trên, đặt sàn **12px** cho text nội dung (10–11px chỉ cho nhãn
uppercase có tracking và không mang thông tin), rồi thêm một e2e đo contrast để
không tái phát.

### 4. "Đọc tiếp chương 329" và "Tiếp chương 558" nằm cạnh nhau (S)
Hai nút cùng kiểu, cùng hàng, nghĩa hoàn toàn khác: một là *đọc* (vị trí reader),
một là *dịch tiếp* (checkpoint của bản dịch). Người dùng đọc "329" và "558" cạnh
nhau sẽ tưởng một trong hai là sai.

**Đề xuất:** tách hai nhóm có nhãn — **Đọc:** `Đọc tiếp chương 329` (icon sách,
primary) · `Xem trước` · `Tải offline`; **Dịch:** `Dịch từ đầu` · `Dịch tiếp từ
558` (icon Play, secondary, có tooltip "tính theo checkpoint bản dịch"). Không
bao giờ để hai con số chương cạnh nhau mà không nói rõ nguồn.

### 5. Bảng chương trên điện thoại phải cuộn ngang (M)
Job chi tiết render 200 dòng `<tr>` trong bảng rộng **664 px** nhét vào **314 px**
màn hình → cuộn ngang từng dòng, không đọc được cột tiêu đề. **Đề xuất:** dưới
`sm` render danh sách card (`số chương · tiêu đề · badge đã dịch/audio · nút Đọc`),
bảng giữ cho desktop; giữ phân trang 200.

---

## P1 — rõ ràng và nhanh hơn

### 6. Thẻ thư viện có 6 hành động, 19 `<select>` trên một trang (M)
Mỗi thẻ cao 379 px với 6 nút; mỗi thẻ có bản dịch nhiều phiên bản lại thêm một
`<select>` native. **Đề xuất:** 2 hành động chính (Đọc tiếp, Chi tiết) + menu
`⋯` (Xem trước, Tải offline, Dịch, Dịch tiếp, chọn phiên bản); phiên bản đổi
thành chip `v1 v2` cạnh tiêu đề. Thẻ xuống ~280 px, danh sách đọc nhanh hơn.

### 7. 18 dialog native (M)
`window.confirm` ×10, `window.alert`/`prompt` ×8. Chúng chặn trang, không dịch
được, không style, không undo. **Đề xuất:** dùng `Dialog` Radix đã có
(`ConfirmDialog` dùng chung), và với hành động xoá (job, bộ sưu tập, offline,
track) dùng **toast có "Hoàn tác"** thay vì hỏi trước — đúng chuẩn "xoá mềm 5 s".

### 8. Tổng quan lấy "sách gần đây" từ localStorage (S)
Mỗi máy một danh sách khác nhau: điện thoại đọc chương 329 nhưng desktop vẫn
xếp sách đó theo lần đọc cũ. Server đã có `GET /api/library/continue` (dùng
`pos.at` của reader). **Đề xuất:** Tổng quan dùng endpoint đó cho cả "Sách gần
đây" và số liệu; bỏ dần `recentBooks()`.

### 9. Trộn ngôn ngữ và nhãn hệ thống (S)
`EPUB library`, `SYSTEM`, `Cấu hình`, `WebUI`, `config.yaml`, `TTS, tìm kiếm &
ghi chú` nằm cạnh tiêu đề tiếng Việt; trang thì lúc gọi "Cài đặt" (giao diện),
lúc "Cài đặt dịch". **Đề xuất:** một quy ước — nhãn eyebrow/system giữ tiếng Anh
in hoa (đúng chất "system"), mọi tiêu đề và mô tả tiếng Việt; đổi `/settings`
thành **"Giao diện"** trên nav để không trùng "Cài đặt dịch"; rà các chuỗi chưa
qua `t()` bằng một script so khớp `copyVi` ↔ `copyEn`.

### 10. Target bấm quá nhỏ (S)
Checkbox ở API Keys **13×13 px**, nút `A−`/`A+` trong reader **30×28 px**,
checkbox chọn track ở Nhạc nền 13 px. Chuẩn tối thiểu 40×40 (mobile 44). **Đề
xuất:** bọc input trong label có padding, đổi checkbox thành switch/badge bấm
được, tăng nút reader lên 36–40 px.

### 11. 670 KB JS trong một chunk (M)
`vite build` cảnh báo chunk > 500 KB; TTI ~2 s trên localhost, 7,7 s cho trang
Nhạc trên phone (mẫu). **Đề xuất:** `React.lazy` theo route (reader, job, config,
music nặng nhất), `<Suspense>` với skeleton, prefetch khi hover nav; cắt
highlight.js/soup nếu chỉ dùng ở 1 trang.

### 12. Reader thiếu phím tắt và thanh công cụ mobile (M)
Hiện chỉ có `ArrowLeft`/`ArrowRight`. **Đề xuất:** `Space` (play/pause TTS),
`↑/↓` (chương), `t` (TOC), `/` (tìm), `n` (ghi chú), `Esc` (đóng panel), `?`
(bảng phím tắt); trên phone gom 8 icon thành menu `⋯` + 2 nút chính.

---

## P2 — hoàn thiện

13. **Empty state có CTA**: Minh hoạ/Nhạc trống chỉ có một dòng chữ — thêm nút
    "Tạo minh hoạ đầu tiên" / "Import nhạc từ YouTube" + mô tả 1 dòng.
14. **Tìm kiếm thư viện**: gộp "Tìm trong nội dung" thành tab của ô tìm
    (`Tên sách | Nội dung`) thay vì một nút riêng bật panel; nhớ tab đã chọn.
15. **Badge thay text 10px**: trạng thái job trong bảng, `%` tiến độ, "Chưa
    dịch" đang là chữ mờ; đổi thành badge có nền như ở thư viện.
16. **Thống kê đọc cũng nên sync**: hiện chỉ localStorage → mỗi máy một biểu đồ;
    đẩy `recordReading` lên server (endpoint nhỏ, cộng dồn theo ngày) để hai
    thiết bị ra cùng một hình.
17. **Focus & bàn phím**: kiểm tra focus ring trên mọi control (đã có
    `.focus-ring`), thêm skip-link "Tới nội dung", đảm bảo dialog trả focus.
18. **Đồng nhất icon/nhãn hành động**: "Dịch" (tạo job) vs "Dịch tiếp" vs "Dịch
    lại từ chương này" — dùng một bộ động từ + icon (Play/RefreshCw/Languages)
    thống nhất ở thư viện, job, drawer.
19. **Số liệu trang chủ**: 4 thẻ đếm hiện `—` khi loading; thêm skeleton để không
    nhảy layout.

---

## Trạng thái

Đã làm hết 19 mục, chia bốn commit:

| Commit | Mục | Nội dung |
|---|---|---|
| `f885dfb` | 1, 2, 3, 9 (một phần), 17 | sheet "Khác" trên điện thoại, trang `/jobs`, token contrast + sàn 11px, skip-link |
| `4e71396` | 4, 6, 7, 10, 13, 14, 15, 19 | thẻ thư viện 1 hành động chính + menu, `lib/dialog.tsx` thay 18 dialog native, undo cho xoá job/offline, tab tìm kiếm, empty state, skeleton |
| `7cf2134` | 5, 11, 12 | card chương trên mobile, lazy route (670 kB → 365 kB), phím tắt + sheet công cụ reader |
| commit này | 8, 16, 18 | Tổng quan đọc "sách gần đây" từ server, đồng bộ thống kê đọc giữa thiết bị, thống nhất động từ Dịch |

Kiểm chứng: `docs/ui-ux-proposals.md` giữ nguyên số đo gốc để so sánh;
`frontend/tests/ui-a11y.e2e.mjs` chặn tái phát contrast/nav/`/jobs`;
`frontend/tests/reader-keys.e2e.mjs` chặn phím tắt và sheet công cụ;
`tests/test_webui.py::test_reading_stats_sync_merges_devices_and_is_idempotent`
và `frontend/tests/readingStats.test.mjs` chặn việc cộng trùng phút đọc.

Một thay đổi sau đó, không nằm trong 19 mục: **tên chương trên header là nút mở
mục lục**. Bỏ icon `ListTree` (một icon nữa trong hàng đã có 8 icon) và cho chính
khối tiêu đề mở panel: dòng chương + `x/tổng` là thứ người dùng đang đọc, nên nó
cũng là thứ họ bấm. Trên điện thoại, dải dưới header đã hiện tên chương nên dải đó
là nút (40 px), còn header giữ tên sách dạng chữ thường để không có hai nút cùng
mở một panel. Đo: vùng bấm 858 × 44 px ở 1280, 242 × 40 px ở 390 (trước đây icon
40 × 40); tiêu đề dài vẫn cắt bằng `ellipsis`. Canh bởi
`frontend/tests/reader-keys.e2e.mjs` ("the chapter title in the header is the way
into the table of contents").

Còn lại (không nằm trong 19 mục, để sau): rà toàn bộ chuỗi chưa qua `t()`
(mục 9 mới sửa nhãn trang, chưa quét hết dictionary), và gộp bản đồ chương
giữa các thiết bị trong thống kê (hiện chỉ gộp ngày và sách, vì số lần đọc
một chương không thể gộp mà không bịa dữ liệu).

## Thứ tự đề xuất



| Đợt | Nội dung | Vì sao trước |
|---|---|---|
| **1** | #1 nav mobile, #2 `/jobs`, #3 contrast + font floor, #4 tách Đọc/Dịch | người dùng gặp ngay, sửa rẻ, không đổi kiến trúc |
| **2** | #5 bảng chương mobile, #6 thẻ thư viện gọn, #7 dialog + undo | giảm số bước và số lần bấm sai |
| **3** | #11 code splitting, #12 phím tắt reader, #9 chuỗi/ngôn ngữ, #10 target | hiệu năng và tính nhất quán |
| **4** | #8, #13–#19 | hoàn thiện dần |

Nếu chỉ làm một việc: **#3 (contrast + sàn 12px)** — nó sửa 100+ chỗ trong một
lần đổi 4 dòng CSS và là thứ duy nhất ở đây khiến người dùng không đọc được.

## TTS highlight đoạn đang đọc (làm sau đợt 19 mục)

Đo trên page thật bằng Playwright, `/api/tts/stream` được thay bằng khung WAV
giả (engine không warm trong automation):

| | trước | sau |
|---|---|---|
| Nền đoạn đang đọc | `color-mix(--rd-fg 6%)` → `rgba(23,32,43,.06)` | `rgba(127,145,255,.20)` |
| Viền trái | không | `inset 3px 0 0 #6f8cff` |
| Padding | 0 | `4px 8px` + `margin -8px` bù lại |
| Câu đang đọc | vàng 45% | giữ nguyên |

Nguyên nhân: bản React dùng class mới `.rd-tts-active` với nền 6% trong khi CSS
card-style của reader cũ (`.rd-speaking`, đúng độ đậm + viền + padding) vẫn nằm
trong `webui/reader_page.py` nhưng không còn ai dùng — dead CSS.

Bỏ `transition:background .12s` khỏi rule mới: đo được ngay sau khi thêm class
thì computed trả `rgba(0,0,0,0)` (transition bắt đầu từ trong suốt), tức highlight
hiện ra chậm và nhạt trong đúng khoảnh khắc người dùng cần thấy nó.

Canh bằng `frontend/tests/reader-tts-highlight.e2e.mjs`: (1) đoạn đang đọc có nền
alpha ≥ 0,15, có viền inset, padding 4px 8px, và card đi theo playhead (đoạn trước
mất class); (2) dừng đọc xoá cả card lẫn dấu câu.

## Bôi đen & thanh công cụ highlight (3 lỗi người dùng báo)

### 13. Chọn nhiều đoạn thì thanh highlight không hiện (P0, đã sửa)

`selectionInfo()` trong `frontend/src/features/reader/readerDom.ts` chỉ tìm block
qua `blockMap.byElement.get(range.commonAncestorContainer)`. Khi vùng chọn vắt qua
hai `<p>`, node chung là `.rd-content` (hoặc `body`) — không có trong map — nên hàm
trả `null` và toolbar không bao giờ mở.

Sửa: duyệt mọi block mà range giao (`range.intersectsNode`), cắt mỗi block theo
offset đầu/cuối, và trả về **một `parts[]` cho mỗi đoạn** thay vì một `quote` duy
nhất. Lưu nhiều đoạn bằng một quote dài là không tái hiện được: một offset trong
container sẽ trỏ sai chỗ sau khi chương được render lại, nên phần highlight sẽ
lệch hoặc mất.

- `webui/reader_anns.py`: `_ann_parts()` chuẩn hoá `parts` (≤ 24 đoạn, mỗi đoạn
  ≤ 500 ký tự, `pre`/`post` ≤ 80), `quote` cấp ngoài thành chuỗi hiển thị
  (≤ 4 000) và `item`/`pre`/`post` trỏ về đoạn đầu/cuối — client cũ vẫn đọc được.
  Annotation cũ không có `parts` vẫn hoạt động như trước.
- `applyAnnotations()` vẽ từng phần bằng `findQuote()` + `data-ann` chung một id,
  nên bấm vào bất kỳ đoạn nào cũng mở đúng annotation đó.

### 14. Thanh highlight đè lên thanh đọc và thanh nhạc (P0, đã sửa)

Thanh chọn màu là `position:fixed` ở đáy, và trước đây đoán vị trí bằng biến
`--bgm-bar-height` cộng một hằng số `6.2rem` cho thanh đọc — sai mỗi khi thanh đọc
cao/thấp khác đi hoặc khi có cả hai thanh.

Sửa: thanh đọc cũng công bố chiều cao của nó (`ttsBarRef` + `ResizeObserver` →
`--tts-bar-height`, xoá khi thanh biến mất), thanh đọc luôn xếp trên thanh nhạc
(`bottom: calc(var(--bgm-bar-height,0px) + 0.75rem + env(safe-area-inset-bottom))`),
và thanh chọn dùng một công thức duy nhất:
`calc(var(--bgm-bar-height,0px) + var(--tts-bar-height,0px) + 1.5rem + env(safe-area-inset-bottom))`.

Đo bằng `frontend/tests/reader-selection.e2e.mjs` (test 2): bật đọc, bôi đen, so
`toolbar.getBoundingClientRect().bottom` với `ttsBar.getBoundingClientRect().top`.
Phải đo **sau** animation vào (~400 ms): `animate-slide-up` làm thanh thấp hơn vị
trí cuối 16 px, nên đo giữa animation sẽ báo "đè" một cách sai.

### 15. Trả lại bảng màu highlight cũ (P1, đã sửa)

Bản React đầu tiên dùng màu Tailwind-400 đậm (`rgba(250,204,21,.32)`,
`rgba(52,211,153,.30)`, `rgba(96,165,250,.30)`, `rgba(244,114,182,.30)`) — chói
trên nền giấy tối và mỏi mắt sau vài trang.

Lấy lại đúng palette của reader server-render cũ (`webui/reader.py` trước khi bị
xoá): vàng `rgb(255 214 91 / .55)`, xanh lá `rgb(120 220 140 / .45)`, xanh dương
`rgb(110 180 255 / .45)`, hồng `rgb(255 140 200 / .45)`, kèm `border-radius:3px;
padding:1px 0; box-decoration-break:clone` (đánh dấu trải qua dòng vẫn liền mạch).

Canh bằng test 3 của `reader-selection.e2e.mjs`: computed background phải đúng
`rgba(255, 214, 91, 0.55)`, radius `3px`, padding `1px 0px`.

## Hệ thống thiết kế: 8 mục đo được (đợt 8 mục, đã làm)

Đo bằng `PerformanceObserver({type:"layout-shift"})` thật, Playwright 390×844 và
1440×900, sau khi mọi request xong (`frontend/tests/layout-shift.e2e.mjs`).

### Trước → sau

| Mục | Trước | Sau |
| --- | --- | --- |
| CLS thư viện (điện thoại) | **0,229** | **0** |
| CLS thống kê | 0,113 | 0,001 |
| CLS keys / dashboard / nhạc / reader | 0 | 0 |

> Đo lại sau: `nhạc` chỉ bằng 0 khi thư viện rỗng. Với 15 bài, route này shift
> **0,135** — danh sách cao 368 px lúc đang tải rồi 1258 px khi dữ liệu về, đẩy
> card “Trình phát” từ y=720 xuống y=1610. Đã sửa bằng
> `MusicTrackListSkeleton` (6 hàng × 65 px, đúng chiều cao hàng thật) → đo lại 0.
| Cỡ chữ nhỏ nhất trong UI | 11 px ×14, 12 px ×69, 13 px ×6 | chỉ `text-xs` (12 px) |
| Cỡ `h1` cùng vai trò | 48 / 36 / 30 / 24 px | **30 px**, dashboard 48 px |
| Target bấm < 32 px | 20 chỗ (dashboard 20, nhạc 32×16, keys 16, job-new 16–19) | **0** |
| Thẻ thư viện | cao thay đổi theo số dòng | **235 px cố định**, khung xương cùng cỡ |
| Trang thư viện (điện thoại) | **7 611 px** | **4 070 px** |
| Bóng đổ | 20 giá trị `shadow-*` rời rạc, đen tuyền trên nền tối | 3 mức `--shadow-1/2/3`, đổi theo theme |
| Khoảng cách đoạn trong reader | 15,2 px = **0,45 × line-height** | **0,75 × LH** (0,55 / 0,75 / 1), thụt đầu dòng tuỳ chọn |

### 1. Khung xương thay cho spinner (S)

`components/Skeleton.tsx` (`Skeleton`, `LibraryCardSkeleton`, `ProviderCardSkeleton`,
`MusicTrackListSkeleton`).
Thư viện: 6 thẻ xương cùng grid, cùng chiều cao 235 px. Keys: 3 thẻ provider.
Nhạc: 6 hàng xương 65 px — trước đó là một dòng “Đang tải…” cao 124 px, đổi
thành danh sách 1258 px.
Dashboard: không đổi (đã đúng). Kệ "Đọc tiếp" có placeholder cao đúng 126 px —
đây là thứ gây 0,10 CLS còn lại sau khi thẻ đã cố định chiều cao: kệ xuất hiện
sau, đẩy thẻ tìm kiếm và cả lưới xuống 150 px.

Thống kê: dòng phụ đề `min-h-10 sm:min-h-0` (hậu tố "· N thiết bị" đến sau).

### 2. Một bậc chữ nhỏ (S)

Toàn bộ `text-[11px]`, `text-[12px]`, `text-[13px]` → `text-xs`; `text-[15px]` →
`text-base`; `text-[Npx]` còn **0** trong `frontend/src`. `font-variant-numeric:
tabular-nums` cho mọi con số thống kê.

### 3. Tiêu đề trang (S)

`.page-title` (30 px/700, `-0.025em`) và `.hero-title` (30 → 48 px từ `sm`) trong
`index.css`. Audit: `h1` = 30 px ở 10 route, 48 px ở dashboard desktop.

### 4. Target bấm ≥ 32 px (S)

Link trong câu ("API Keys", "YAML nâng cao", "Tất cả job", "Mở thư viện") thành
`inline-flex min-h-8 items-center`. Ô checkbox lên 20 px và **nhãn bọc nó** mới là
target (nhạc: `h-10 w-10`, keys: `min-h-11`, cài đặt: `py-2.5`); bản audit đo hộp
`<label>` chứ không đo glyph 20 px bên trong.

Hàng nhạc trên điện thoại: ẩn thời lượng và nút yêu thích dưới `sm`, tiêu đề
`min-w-24` — trước đó 5 nút + checkbox ép tiêu đề còn **6 px** (chữ không đọc được).

### 5. Hình học thẻ thư viện (M)

Bìa `h-36 w-24` (96×144), tiêu đề `line-clamp-2 min-h-10`, **một** hàng pill không
xuống dòng (trạng thái + tối đa 2 pill + `+N`), hai dòng meta `min-h-4`. Bỏ tên
file khỏi thẻ (vẫn còn trong menu ⋯ và drawer). `<select>` phiên bản chuyển xuống
footer thay vì cột chữ — vẫn là control thật (nhãn, link "Đọc tiếp chương N" và
dòng "đọc tới" đều theo nó), nhưng không còn làm thẻ cao thấp khác nhau.

### 6. Nhịp đoạn trong reader (M)

`p{margin:0 0 calc(var(--rd-gap) * var(--rd-lh) * 1em)}` + `text-indent:var(--rd-indent)`.
Ba nút "Chặt / Vừa / Rộng" (0,55 / 0,75 / 1 line-height, mặc định 0,75) và hai nút
thụt đầu dòng (Không / 1,5 chữ, mặc định Không) trong bảng cài đặt đọc. Đo thật
trên sách đang đọc: 25,4 px (0,75 × 33,82), "Rộng" 33,8 px, thụt 28,5 px.
`reader-typography.e2e.mjs` + `test_reader_paragraph_gap_is_relative_to_the_line_height`.

### 7. Trang thư viện ngắn hơn trên điện thoại (M)

Điện thoại tải **12** thẻ/trang (`PAGE_SIZE_PHONE`), desktop giữ 24; đổi kích
thước cửa sổ thì trang tự lùi về trang cuối còn tồn tại. Hàng chip lọc thành một
dải cuộn ngang **không xuống dòng** và dính dưới header 56 px (`sticky top-14`) —
vừa là thứ giữ CLS = 0 (chip dài thêm một chữ số từng đẩy cả lưới xuống một hàng),
vừa để bộ lọc luôn trong tầm tay khi cuộn 4 000 px.

### 8. Ba mức bóng đổ (S)

`--shadow-1/2/3` đặt riêng cho nền tối, nền sáng/sepia (bóng ấm `rgb(76 62 40)`),
và nền đen; ba class `.shadow-card` / `.shadow-float` / `.shadow-dialog` thay toàn
bộ `shadow-lg shadow-black/10`, `shadow-2xl`, `shadow-2xl shadow-black/30`.

### 9. Khe 3 px giữa thanh đọc và thanh nhạc (S, đã làm)

Hai thanh nổi trong reader là hai khối `rounded-2xl` có viền, đặt sát nhau: thanh
nhạc ở `bottom: 0.75rem`, thanh đọc ở `bottom: calc(--bgm-bar-height + 0.75rem)`
nên chúng dùng chung một mép — trông như một khối cao bị kẻ một đường ngang.

Thêm biến `--bar-gap: 3px` (`index.css`) và cộng vào cả hai công thức:
thanh đọc `+ var(--bar-gap)` và thanh bôi đen (vốn xếp trên cả hai)
`+ var(--bar-gap)`. Đo thật: thanh nhạc cao 64 px thì thanh đọc cách đáy 79 px
(12 + 64 + **3**), khe = **3 px**; không có nhạc thì 15 px (12 + 3).
Test: `reader-tts-highlight.e2e.mjs` — "the read-aloud bar sits on the music strip
with a seam, never sharing an edge".

### 10. Ba mươi ba kiểu chữ, 29 font nhúng sẵn (M, đã làm)

Panel Cài đặt trước đây chỉ có **Serif / Sans**, mà cả hai đều là font hệ thống:
"Serif" là Cambria (Android không có), "Sans" là `system-ui`. Trên điện thoại
đọc sách cả buổi thì đó là kiểu chữ *của máy*, không phải của app.

Nay panel có **33 lựa chọn** chia 4 nhóm, mỗi ô một mẫu `Ếộữ` (đủ dấu để lộ ngay
font nào thiếu ký tự Việt):

| Nhóm | Số font | Ví dụ |
|---|---|---|
| Serif (đọc sách) | 14 | Literata (mặc định), EB Garamond, Lora, Merriweather, Source Serif, Noto Serif, Plex Serif, Crimson Pro, Alegreya, Bitter, Newsreader, Playfair, Cormorant, Vollkorn |
| Sans | 13 | Be Vietnam Pro, Noto Sans, Source Sans, Inter, Roboto, Open Sans, Montserrat, Nunito Sans, Raleway, Plex Sans, Work Sans, Mulish, Jakarta Sans |
| Mono | 2 | JetBrains Mono, Plex Mono |
| Font máy | 4 | Georgia, Palatino, Times, hệ thống |

**29 font nhúng sẵn**: 64 file `.woff2`, **885 kB** (chỉ subset `latin` +
`vietnamese`; mọi family không có subset Vietnamese đều bị loại — PT Serif, PT
Sans, Libre Baskerville, Zilla Slab, Lato, Karla, Figtree, Outfit — vì font thiếu
glyph sẽ mượn dấu từ font khác và chữ "đến" hiện sai). Giấy phép OFL/UFL ghi ở
`frontend/public/fonts/LICENSES.md`.

Cả hai bản stylesheet **do một script sinh ra** —
`python tools/fonts/build_fonts.py` (manifest nằm trong script): `frontend/src/fonts.css`
cho shell (preview trong panel) và `frontend/public/fonts/reader.css` cho document
của iframe, vì `@font-face` không đi qua ranh giới document. Thiếu bản thứ hai thì
chương lặng lẽ rơi về Cambria trong khi ô preview vẫn đúng — không có lỗi nào
hiện ra. Vì vậy có test so **đúng tập family** ở hai bên, theo cả hai chiều (font
ship mà không ai chọn được cũng bị bắt).

`font-display` khác nhau có chủ đích: shell `optional` (swap làm `/statistics`
nhảy **0,067 CLS** trên 390 px — Be Vietnam Pro rộng hơn `system-ui`, mọi card đổi
bề rộng; `optional` cho 0), iframe `swap` vì ở đó kiểu chữ là nội dung.

Service worker precache `reader.css` + 10 file của hai font mặc định; ~54 file còn
lại được cache ở lần chọn đầu tiên (`ASSET_RX` lưu mọi thứ nó tải), nên install
không phải kéo 885 kB.

Đo trên máy: 33 ô, **175×59** ở 1280 / **162×59** ở 390, không nhãn nào bị cắt,
khung chọn font cao 286 px và cuộn trong chỗ (scrollHeight 1235 px) để các mục
Cài đặt khác không bị đẩy khỏi màn hình; không tràn ngang. Chọn JetBrains Mono →
`font-family` tính toán của đoạn văn là JetBrains Mono, `.fonts.load()` trong
iframe trả `loaded`.
Test: `reader-fonts.test.mjs` (6), `reader-font.e2e.mjs` (2),
`test_the_chapter_document_links_its_own_font_stylesheet`,
`the reading faces survive offline, and every precached name exists`.
