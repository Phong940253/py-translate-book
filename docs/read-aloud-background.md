# Read-aloud khi tắt màn hình (Chrome / Firefox trên điện thoại)

Mục tiêu: bấm "Đọc" trong reader, tắt màn hình (hoặc chuyển app), audio vẫn chạy
hết chương, tự sang chương kế, và điều khiển được từ màn hình khoá.

---

## 1. Hiện trạng (đọc từ code, không phỏng đoán)

| Thành phần | Hiện tại | Hệ quả khi màn hình tắt |
|---|---|---|
| Phát audio | `frontend/src/features/reader/useReaderTts.ts`: **một** `new Audio()` (`preload="auto"`), mỗi **câu** một blob URL WAV từ `/api/tts/stream`, `playBlob()` await `ended` rồi vòng lặp lấy câu kế | Đúng hướng (HTMLMediaElement, không Web Audio) nhưng mỗi câu là một lần gán `src` → có **khoảng lặng** giữa các câu |
| MediaSession | **Không có** (`grep mediaSession frontend/src` → 0) | Android không có notification/controls; OS không biết đây là "media đang phát" |
| Nạp trước | `primeCache(index + 1)` — vài paragraph phía trước | Đủ cho foreground; khi background bị throttle thì buffer cạn nhanh |
| Chuyển chương | `onEnd` → `setChapter(+1)` → `autoPlayRef` → `speakFrom(0)` **sau khi iframe nạp xong** | Giữa 2 chương có **round trip API + render**, tức khoảng lặng dài → trang bị freeze |
| Backend | `/api/tts/stream` trả từ **bundle trên đĩa** nếu paragraph đã render (`synthesize_stream` nhánh `cached`), ngược lại mới gọi model | Khi cache ấm, background không cần chờ model — chỉ cần frontend không để khoảng lặng |

Điểm mấu chốt: trình duyệt mobile **không** dừng audio chỉ vì màn hình tắt; nó dừng
khi (a) trang mất "audible media" quá lâu → bị freeze, (b) không có media session
để giữ audio focus, hoặc (c) logic phát dựa vào timer/round trip mà timer đã bị
throttle.

## 2. Vì sao từng nền tảng dừng

- **Chrome Android**: tab bị *freeze* sau ~5 phút không có audio. Audio đang phát
  liên tục thì trang được miễn freeze; mỗi khoảng lặng dài (buffer cạn, chờ
  chương kế) là một lần tiến gần ngưỡng đó. Không có MediaSession → notification
  mất, audio focus dễ bị app khác lấy.
- **Firefox Android**: có MediaSession (105+), hành vi gần Chrome; JS bị throttle
  mạnh hơn (timer 1 phút), nên mọi thứ phải chạy bằng **event** (`ended`,
  `visibilitychange`, fetch resolve) chứ không bằng `setTimeout`.
- **iOS Safari**: khoá màn hình thường **pause** `<audio>` của web page thường
  (chỉ PWA standalone mới giữ). Không hứa được nếu không chuyển sang PWA —
  ghi rõ trong tài liệu cho người dùng, không giả vờ đã sửa.

## 3. Thiết kế

### P1 — MediaSession + metadata (nhỏ nhất, giá trị lớn nhất)
`useReaderTts.ts` (hoặc hook mới `useReaderMediaSession.ts`):
- `navigator.mediaSession.metadata = new MediaMetadata({title: "Chương 12 — <tên>", artist: "<tên sách>", album: "Đọc truyện"})` khi bắt đầu phát, cập nhật khi đổi chương/đoạn.
- `setActionHandler` cho `play`, `pause`, `stop`, `nexttrack` (chương kế), `previoustrack` (chương trước), `seekbackward`/`seekforward` (±1 đoạn).
- `setPositionState({duration, position, playbackRate})` khi audio có duration hữu hạn (bỏ qua với WAV chunk).
- `navigator.mediaSession.playbackState = "playing" | "paused"`.
- Feature-detect: `if ("mediaSession" in navigator)`.

Điều kiện đạt: e2e headless thấy `navigator.mediaSession.metadata.title` khác null
sau khi bấm Đọc; bấm `nexttrack` handler → chương +1.

### P2 — Không có khoảng lặng giữa các câu (gapless queue)
Hai `HTMLAudioElement` luân phiên: trong khi A phát câu *i*, B đã `src` + `load()`
câu *i+1*; `A.ended` → `B.play()` → hoán vai. Giữ nguyên blob URL sống tới khi
element phát xong (revoke sau `ended`).
- Trích phần chọn/ghép câu thành module thuần (`lib/audioQueue.ts`) để unit test
  được: "next source đã sẵn sàng trước khi ended", "không revoke blob đang phát",
  "rate đổi giữa 2 câu".
- Vẫn giữ hành vi cũ (1 element) làm fallback nếu `Audio.canPlayType` lạ.

Điều kiện đạt: e2e đo trong `page.evaluate` (một lần, sample từng rAF): khi phát
liên tiếp 3 câu, `paused` không bao giờ true và `currentTime` không nhảy lùi; unit
test cho scheduler.

### P3 — Background mode
- `document.visibilitychange` → `hidden`: bật `backgroundMode = true`.
  - Buffer sâu hơn: nạp trước **toàn bộ paragraph còn lại của chương** (thay vì 2–3),
    ưu tiên cache đĩa (stream trả ngay, không gọi model).
  - **Prefetch chương kế**: gọi `getReaderChapter(ch+1)` và lấy audio của paragraph
    đầu (cache hit) để `onEnd` không cần round trip khi chuyển chương.
- `visible` trở lại: tắt buffer sâu (tiết kiệm RAM/pin), không đổi vị trí phát.
- Tuyệt đối không `pause()` khi hidden (`ReaderPage.tsx` đã có vài listener
  `visibilitychange` cho reading-stats — không đụng nhau).

Điều kiện đạt: e2e giả lập `document.visibilityState = "hidden"` qua CDP
(`Emulation.setPageVisibilityOverride` / Playwright `page.emulateMedia`) → audio
vẫn tiến, chương tự sang mà không chờ API (đo bằng `performance` mark).

### P4 — Watchdog chống treo khi bị freeze
- Nếu đang `backgroundMode` và `await` kế tiếp không resolve trong 20 s
  (`requestAnimationFrame`/`setTimeout` cũng có thể đứng → dùng `performance.now()`
  so sánh trong lần resume kế tiếp), thì `resume` từ paragraph hiện tại.
- Chỉ log + retry, không hiện toast khi tab ẩn (người dùng không thấy).

Điều kiện đạt: unit test cho state machine (mock timer fire muộn 30 s → có resume).

### P5 — Điều khiển trên màn hình khoá
- `nexttrack`/`previoustrack` → `setChapter(±1)` + `autoPlayRef` (đã có sẵn cơ chế).
- `seekbackward`/`seekforward` → `seek(-1|+1)` paragraph (đã có).
- `stop` → `tts.stop()` + `mediaSession.playbackState = "none"`.

## 4. Không làm (và vì sao)

- **Wake Lock / giữ màn hình sáng**: ngược yêu cầu, tốn pin.
- **Silent loop giữ trang "audible"**: Chrome phạt "inaudible media", pin và
  chính sách autoplay xấu đi; chỉ che lỗi khoảng lặng thay vì sửa nó.
- **Web Audio API**: `AudioContext` bị suspend khi background — đúng thứ cần tránh.
- **Service Worker phát audio**: không cần, audio đã là stream cùng origin.
- **Hứa hẹn iOS Safari**: khoá màn hình vẫn pause với web page thường; ghi rõ
  giới hạn, đề xuất "Thêm vào màn hình chính" nếu muốn thử.

## 5. Ma trận kiểm thử

Tự động (CI):
1. `frontend/tests/reader-media-session.e2e.mjs` — metadata + handlers + `playbackState`
   sau khi bấm Đọc; `nexttrack` đổi chương.
2. `frontend/tests/reader-gapless.e2e.mjs` — 3 câu liên tiếp không `paused`, không
   nhảy lùi `currentTime`; blob cũ bị revoke sau `ended`.
3. `frontend/tests/audio-queue.test.mjs` — unit test scheduler (thuần JS, không DOM).
4. e2e background: `visibilityState = hidden` → chương tự sang trong ≤ 2 s khi cache ấm.

Thủ công (không tự động hoá được, ghi vào checklist khi release):
- Android Chrome: bấm Đọc → tắt màn hình 10 phút → vẫn đọc, tự sang chương, notification
  có nút pause/next; bật tiết kiệm pin → ghi lại hành vi.
- Firefox Android: tương tự, kiểm tra media notification.
- iOS Safari: ghi nhận "pause khi khoá màn hình" là giới hạn đã biết.
- Mất mạng giữa chừng khi đang background (cache ấm vẫn phải chạy tiếp).
- Chuyển app khác (Zalo, YouTube) → audio không bị cướp focus sai.

## 6. Thứ tự & ước lượng

| Phase | File chính | Rủi ro | Ước lượng |
|---|---|---|---|
| P1 MediaSession | `frontend/src/features/reader/useReaderMediaSession.ts` (mới), `useReaderTts.ts` | thấp | ~150 dòng + 1 e2e |
| P2 gapless | `frontend/src/lib/audioQueue.ts` (mới), `useReaderTts.ts` | trung bình (highlight theo `timeupdate` phải theo element đang phát) | ~200 dòng + 1 e2e + unit |
| P3 background | `useReaderTts.ts`, `ReaderPage.tsx` (prefetch chương) | trung bình (RAM, gọi API sớm) | ~120 dòng + e2e |
| P4 watchdog | `useReaderTts.ts` | thấp | ~50 dòng + unit |
| P5 controls | `useReaderMediaSession.ts` | thấp | ~40 dòng |

Ngân sách bundle: P1–P5 chỉ thêm code vào chunk `ReaderPage` (đã lazy), **không
được** tăng entry — đo lại `index-*.js` gzip sau mỗi phase (hiện 410,74 / 131,92 kB).

Mỗi phase = một commit xanh: `tsc`, `npm run build`, unit, e2e (mức bình thường
**43 pass / 2 fail** AudioLines), Python không đổi.
