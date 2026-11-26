# Kế hoạch: tải audio TTS về máy để nghe offline (ưu tiên dung lượng)

> Trạng thái: **kế hoạch**, chưa có code. Số đo trong tài liệu này lấy trên máy
> dev ngày 2026-11-26 bằng script một lần (xem §3), không phải ước lượng.

## 0. Quyết định trước khi đọc tiếp

| câu hỏi | quyết định | vì sao |
|---|---|---|
| lưu cái gì | **một file audio/chương do server tạo ra**, không phải bundle cache 111 kbps | bundle nặng gấp ~4,8 lần mức cần (§3) |
| định dạng | **Opus mono 24 kbps trong `.ogg`** (mặc định), 32 ("cân bằng"), 48 ("cao") | nhỏ nhất trong các codec WebView đọc được; xem bảng §3 |
| khi máy không có ffmpeg | fallback **MP3 45,8 kbps** bằng `soundfile` (level 0,75) | vẫn nhỏ 2,4×, không cần thêm phụ thuộc |
| nơi lưu trên client | **Cache API `pytb-tts-offline`** (giống `pytb-v2-offline` của sách) | SW không đụng LRU `pytb-tts-v1`, xoá được theo sách |
| timeline highlight | lấy `start`/`dur` **theo giây** từ pack (`exact: true`) | pack là một stream CBR liên tục, không cần `bstart/blen` |
| mức ưu tiên | **dung lượng > chất lượng > tốc độ tải** | yêu cầu của user |

Ngân sách dung lượng đặt ra: **≤ 25 % so với bundle hiện tại**, tức 100 chương
(≈ 16 h audio) **≤ 200 MB**, một sách 57 h **≤ 600 MB** (hiện 2,69 GB).

## 1. Hiện trạng đo được

Store audio hiện tại (`cache/tts`, manifest `cache/tts/cache.sqlite3`):

| chỉ số | giá trị |
|---|---|
| định dạng | MP3 do `libsndfile` ghi (`_PIECE_LEVEL` ≈ 0), mono 48 kHz,
  **111 kbps trung bình** |
| đã index | 658 chương / **4,53 GB** / **94,9 giờ** audio |
| mỗi chương | **7,6 MB** trung bình (sách 都重生了: 9,5 phút/chương) |
| mỗi giờ | **~43 MB** |
| sách 都重生了 (363 ch, 57,6 h) | **2,69 GB** |
| cả store trên đĩa | ~19,5 GB (phần lớn là bundle cũ chưa index) |

Phía client hôm nay: SW cache **cache-first** `/api/tts/chapter-audio` trong
`pytb-tts-v1` với `AUDIO_KEEP = 24` (24 bundle gần nhất), tức nghe lại được
chương vừa nghe, không có "tải cả sách để nghe offline". Đã có sẵn hạ tầng tải
offline cho **sách** (`frontend/src/lib/offline.ts`, cache `pytb-v2-offline`,
index `v2.offline.books`) — dùng lại đúng khuôn đó cho audio.

## 2. Vì sao không "copy nguyên bundle sang máy"

1. **Quá nặng**: bundle là 111 kbps trong khi nội dung là giọng đọc tổng hợp
   sạch, 24 kbps đã đủ (giảm **4,8×**).
2. **Bundle không phải một file sạch**: nó là *hàng trăm stream MP3 độc lập*
   ghép lại (mỗi đoạn một stream, để giữ byte-range cho timeline). Khi phát thì
   server phải dựng một "virtual file" bằng cách nối các range theo thứ tự đọc.
   Mang nguyên xi sang máy nghĩa là bê cả bộ máy đó vào client.
3. **Đoạn lặp dùng chung giữa chương**: bundle có thể chứa đoạn của chương
   khác, nên "copy chapter nào" không đủ để biết file chứa gì.

Ngược lại, **dedupe nội dung giữa các chương không đáng làm**: đo trên toàn store,
chỉ **0,3 %** byte nằm trong các bản sao lặp (§6).

## 3. Định dạng & bitrate — số đo thật

Đo trên chương nặng nhất của một sách thật (重生之邻家双子初长成, chương 464:
**14,2 MB / 1 069 s / 17,8 phút**). Cách đo: giải mã từng đoạn theo manifest
(2,6 s), nối thành WAV, encode bằng `ffmpeg`; các con số là file thật thu được.

| codec | dung lượng | kbps | MB/giờ | so với hiện tại | thời gian encode |
|---|---|---|---|---|---|
| MP3 111k (hiện tại) | 14,20 MB | 111 | 42,7 | 1,0× | — (đã có sẵn) |
| **Opus 24k** (mặc định) | **2,98 MB** | 23,4 | 10,1 | **4,8× nhỏ hơn** | 25 s |
| Opus 32k | 3,90 MB | 30,6 | 13,1 | 3,6× | 25 s |
| Opus 48k | 5,73 MB | 45,0 | 19,3 | 2,5× | 25 s |
| Opus 24k @ 24 kHz | 2,87 MB | 22,5 | 9,7 | 4,9× | 16 s |
| AAC 32k (`.m4a`) | 4,37 MB | 34,3 | 14,7 | 3,3× | 41 s |
| MP3 48k (`libmp3lame`) | 6,12 MB | 48,0 | 20,6 | 2,3× | 12 s |

Chương đo được ở trên dài **17,8 phút** (gần gấp đôi chương trung bình 9,5 phút
của sách 都重生了), nên bảng dưới quy về chương trung bình rồi mới nhân lên:

Suy ra cho cả sách (57,6 h):

| chất lượng | 1 chương | 100 chương | 57,6 h (một sách) |
|---|---|---|---|
| hiện tại (111k) | 7,6 MB | 760 MB | **2,69 GB** |
| Opus 24k | 1,6 MB | **160 MB** | **580 MB** |
| Opus 32k | 2,1 MB | 210 MB | 780 MB |
| Opus 48k | 3,1 MB | 310 MB | 1,16 GB |
| MP3 45,8k (fallback) | 3,2 MB | 320 MB | 1,15 GB |

Ghi chú:
- **Không dùng `soundfile` để ghi Opus**: `compression_level` của libsndfile không
  map sang bitrate (đo: 0,0 → 257 kbps, 0,75 → 70 kbps, 0,9 → 29 kbps). Bitrate
  chỉ điều khiển được bằng `ffmpeg`. `soundfile` chỉ dùng cho fallback MP3.
- **Opus phải nằm trong `.ogg`.** `ffmpeg -c:a libopus` ghi `.m4a` sẽ chết với
  `Could not find tag for codec opus in stream #0` (đã vấp khi đo).
- Downsample 24 kHz chỉ được thêm **3,7 %** → không đáng làm mặc định.
- VBR không giúp gì ở mức 24 kbps (đo: 23,4 kbps cả VBR on/off).

## 4. Kiến trúc

### 4.1 Server

Module mới `src/pytb/tts/offline.py`:

```
class OfflinePack:            # một book+voice+quality
    root = CACHE_DIR / "tts-offline"      # ngoài cache/tts: mọi scan/range của
                                          # store 19 GB không bao giờ thấy nó
    key(book, voice, ch, quality, ver) -> sha1
    build(book, voice, ch, quality) -> Path   # decode → concat → ffmpeg
    meta(book, voice, ch, quality) -> dict    # {i, start, dur, parts[]}
    total_bytes() / evict_lru(max_bytes)
```

- Nguồn: nếu chương chưa có bundle thì gọi đúng đường đang có
  (`ENGINE.chapter_audio(doc, ch, voice, fill=12)`), không tự render lại từ đầu.
- Giải mã **theo từng đoạn** bằng `para.off/len` trong manifest. **Không**
  `sf.read(file)` cả file: libsndfile dừng ở stream MP3 đầu tiên (đo: xin 60 s,
  nhận 1,6 s) — đây là bẫy dễ mất nửa chương mà không báo lỗi.
- Encode: `ffmpeg -c:a libopus -b:a <q> -ac 1 -ar 48000` → một `.ogg` liên tục.
  Không có ffmpeg → `soundfile` MP3 `compression_level=0.75` (45,8 kbps).
- Meta: `start`/`dur` theo giây, cộng dồn từng đoạn, `total` = tổng. Sau khi
  encode, đo lại độ dài thật (`ffprobe -show_entries format=duration`) và
  **scale** các mốc theo tỉ lệ đó — cùng lý do đã ghi ở `docs/read-aloud-background.md`
  (số sample của synthesiser lệch ~6 % so với file giải mã thật).
- Dung lượng server: pack cũng tốn chỗ (580 MB/sách). `evict_lru` với trần cấu
  hình được (mặc định 10 GB), chạy sau mỗi lần build; **không** xoá pack đang
  được serve.

Routes (thêm vào `webui/links.py` — `tests/test_links.py` fail nếu quên):

| route | việc |
|---|---|
| `GET /api/tts/offline/manifest?path=&voice=&q=` | chương nào tải được (bundle đã có), dung lượng ước tính từng chương và tổng |
| `GET /api/tts/offline/chapter?path=&n=&voice=&q=` | file `.ogg` của một chương, hỗ trợ `Range` (dùng cho cả downloader lẫn player) |
| `...&meta=1` | meta timeline như trên (`exact: true`, `total`, `items[]`) |
| `GET /api/tts/offline/packs?path=` · `POST /api/tts/offline/packs/delete` | xem/xoá pack trên server |
| `POST /api/tts/offline/build` | build cả khoảng chương ở background (dùng `chaplog` + registry sẵn có), trả `job id` |

### 4.2 Client

`frontend/src/lib/offlineAudio.ts` (khuôn giống `offline.ts`, có test riêng cho
phần pure như `offlineUrls.mjs`):

- Cache API `pytb-tts-offline`; index `localStorage["v2.offline.audio"]` =
  `{path, voice, q, chapters:[{n, bytes, url, metaUrl}], bytes, at}` → xoá theo
  sách/giọng chính xác, không phải đoán URL.
- Hàng đợi: `CONCURRENCY = 2` (mỗi file 1,6–3 MB nên 2 là đủ, đỡ nóng máy), có
  tiến độ `{done, total, bytes, pct}`, huỷ được, tải lại phần thiếu.
- Trước khi tải: `navigator.storage.estimate()` → nếu `quota - usage < needed*1,2`
  thì cảnh báo và đề nghị xoá bớt sách offline. Đo trên emulator/điện thoại thật ở
  P0 (Android WebView có quota khác Chrome desktop).
- Sau khi tải xong một chương: ghi cả `meta.json` vào cache để offline không cần
  gọi mạng lấy timeline.

### 4.3 Player

- `playFrom` (trong `useChapterBundle.ts`) kiểm tra index offline trước: có pack
  cho `(path, n, voice, q)` → dùng `meta` đã lưu (không gọi `/chapter-audio`) và
  URL pack trong cache. Không có → đường mạng như hiện nay, không đổi gì.
- Timeline dùng `exact: true` nên card chạy theo `currentTime` trực tiếp
  (đúng nhánh đã có, xem `docs/read-aloud-background.md`).
- SW: `pytb-tts-offline` là **cache riêng**, không nằm trong LRU `AUDIO_KEEP`;
  SW chỉ đọc nó khi offline (fetch fail) để không che bản mới hơn của server.
- **"Đọc từ đây" khi offline**: đây là chỗ duy nhất phải bỏ quy tắc "from là một
  file khác". Pack là một file local 1,6–3 MB đã nằm trong cache, nên seek theo
  `start` là tất định — nhưng phải chứng minh ở P0 (đo `currentTime` sau seek
  ±0,3 s, và card đúng đoạn). Nếu hỏng: fallback build "sub-pack" `?from=` phía
  server và cache theo cặp `(n, from)` (đắt hơn, chỉ dùng khi cần).

### 4.4 UI

- Panel TTS của reader: nút **"Tải audio offline"** → chọn chất lượng
  (Tiết kiệm 24 / Cân bằng 32 / Cao 48) → hiện "N chương · ~X MB" **trước khi**
  bấm; đang tải thì progress + huỷ; xong hiện badge "Có audio offline (X MB)"
  + nút xoá.
- Card sách trong thư viện: badge nhỏ "audio offline" cạnh badge sách offline;
  cùng một menu xoá.
- Trang cài đặt: dung lượng audio offline đang dùng + trần (mặc định 2 GB) +
  "xoá tất cả".

## 5. Ưu tiên dung lượng: các đòn bẩy, theo thứ tự đã cân nhắc

| đòn bẩy | lợi | quyết định |
|---|---|---|
| Opus 24 kbps thay vì MP3 111 kbps | **−79 %** | ✅ mặc định |
| một stream/chương thay vì hàng trăm stream | gộp trong số trên (bỏ overhead mỗi đoạn) | ✅ |
| chooser 32/48 kbps | +30 %/+93 % dung lượng | ✅ tuỳ chọn, không mặc định |
| downsample 24 kHz | −3,7 % | ⬜ chỉ khi cần thêm, không mặc định |
| VBR | 0 % ở 24 kbps | ❌ |
| cắt khoảng lặng giữa câu | chưa đo; ước tính 3–8 % | ⬜ P3, phải đo trước |
| dedupe đoạn lặp giữa chương | **0,3 %** | ❌ không đáng |
| chỉ tải chương chưa nghe / từ chương hiện tại | −50…−90 % với người đọc dở | ✅ có trong UI (chọn khoảng) |
| FLAC / WAV | to hơn 5–20× | ❌ |
| zip cả sách | không giảm byte, mất phát từng chương | ❌ |
| đổi luôn định dạng **cache online** sang Opus | −79 % cho cả 19 GB store | ⬜ P3 riêng: phải re-render/transcode 19 GB và đổi chất lượng online |

## 6. Kiểm thử & tiêu chí nghiệm thu

Python (`tests/test_tts_offline.py`):

1. **size ratchet**: encode 30 s fixture ở `q=24` phải **≤ 0,25 ×** byte nguồn;
   fail nếu ai đó đổi sang codec/level khác làm phình file.
2. **meta khớp file**: `Σ dur` của `items` lệch `total` ≤ 1 %; `start` tăng nghiêm
   ngặt; danh sách `parts` giữ nguyên (test sentence highlight).
3. **không có ffmpeg** → fallback MP3 và vẫn ≤ 0,5 × byte nguồn (dùng
   `mock.patch` cho `shutil.which`).
4. **giải mã theo đoạn**: fixture chương 3 đoạn; nếu ai đó `sf.read` cả file thì
   test đỏ (đoạn 2, 3 mất → tổng < 90 % độ dài).
5. **LRU**: build 3 pack với trần nhỏ → pack cũ nhất bị xoá, pack mới còn.
6. **route list**: `tests/test_links.py` xanh (mọi route mới khai trong `links.py`).

Frontend:

7. `frontend/tests/offline-audio.test.mjs`: index/xoá/quota/thứ tự URL (pure).
8. `frontend/tests/reader-offline-audio.e2e.mjs`: tải 3 chương (route mock) →
   chặn mạng → phát → card chạy đúng thứ tự, **không** có request
   `/api/tts/chapter-audio` nào; và một case seek "đọc từ đây" ±0,3 s.
9. `reader-tts-resume.e2e.mjs` vẫn xanh (pause/resume trên pack).

Nghiệm thu dung lượng (ghi vào commit message khi làm xong):

- 100 chương thật ≤ **200 MB** (Opus 24k) và ≤ 320 MB ở fallback MP3.
- Một sách 57 h ≤ **600 MB**.
- Tải lại sách đã tải: 0 byte mạng (kiểm bằng `page.route` đếm request).

## 7. Giai đoạn

| giai đoạn | nội dung | ước lượng | rủi ro |
|---|---|---|---|
| **P0 (spike)** | build tay 1 pack bằng `ffmpeg`, phát trong Chrome desktop + WebView trên emulator; đo: seek ±0,3 s, card đúng đoạn, `canPlayType("audio/ogg; codecs=opus")`, quota `storage.estimate()` | 0,5 ngày | **cao**: Opus/seek/WebView; nếu fail thì chuyển AAC `.m4a` 32k (3,3× thay vì 4,8×) |
| **P1 (server)** | `pytb/tts/offline.py` + routes + 6 test; LRU; build background | 1,5 ngày | trung bình: CPU encode (17,8 phút audio ≈ 25 s một core → cả sách 57 h ≈ 80 phút, 4 worker ≈ 20 phút) |
| **P2 (client)** | `offlineAudio.ts`, UI tải/xoá, player ưu tiên pack, SW, e2e | 1,5 ngày | trung bình: quota Cache API trên Android; "đọc từ đây" (§4.3) |
| **P3 (tuỳ chọn)** | chooser chất lượng + trần dung lượng + cắt lặng (đo trước) + doc hoàn chỉnh | 1 ngày | thấp |

Thứ tự làm: P0 phải xong trước P1 (định dạng là quyết định không thể sửa rẻ sau
khi đã tải hàng trăm MB về điện thoại).

## 8. Bẫy đã biết (ghi để khỏi vấp lại)

- `ffmpeg -c:a libopus` **không** ghi được vào `.m4a`; dùng `.ogg`
  (`audio/ogg; codecs=opus`).
- `libsndfile` **dừng ở MP3 stream đầu tiên** → luôn giải mã theo `(off, len)`
  của từng đoạn trong manifest.
- `soundfile` không set được bitrate Opus (chỉ có `compression_level` phi tuyến);
  chỉ `ffmpeg` mới điều khiển được kbps.
- Pack **không** được nằm trong `cache/tts/` (store 19 GB, mọi scan/range đều
  giả định layout `.mp3` + `.json`).
- Key pack phải chứa `voice` + `ver` + `q`: đổi giọng clone hoặc đoạn thu là
  audio cũ không còn hợp lệ (xem bẫy "mã giọng phải chứa digest" trong AGENTS).
- Windows: swap file pack phải đi qua `epub_utils.replace_with_retry`-kiểu helper
  hoặc ghi `.part` rồi `os.replace` có retry — đừng `os.replace` trần.
- `?from=` cho pack offline là **ngoại lệ có chủ đích** của quy tắc "from là một
  file khác"; nếu P0 thấy seek không tất định thì quay lại sub-pack.
- Đừng quên `webui/links.py` cho mọi route mới (`tests/test_links.py`).

## 9. Việc cần user quyết

1. Chất lượng mặc định: **24 kbps** (khuyến nghị, nhỏ nhất) hay 32 kbps?
2. Trần audio offline trên điện thoại: 2 GB (khuyến nghị) hay không giới hạn?
3. Có cần "tải cả sách một nút" (build cả sách trên server, tải dần) ngay ở P2,
   hay chỉ tải khoảng chương đang đọc?
