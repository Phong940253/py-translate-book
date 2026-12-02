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

## 2b. Xung đột với nhạc nền (BGM) — phải xử lý **trước** P1

App đã có MediaSession cho nhạc nền, nên thêm MediaSession cho TTS sẽ đụng 4 chỗ
nếu làm thẳng:

| Chỗ đụng | Hiện tại | Nếu TTS ghi đè |
|---|---|---|
| `navigator.mediaSession.metadata` | `MusicPlayer.tsx:254-268` ghi theo track | Một document **chỉ có một** metadata → hai effect ghi qua lại, notification nhấp nháy |
| `play/pause` handler | `mediaController.mjs:28` `installMediaToggle()` → `toggleAllMedia()` dừng/phát **mọi** source đã đăng ký | `setActionHandler` là last-writer-wins → nút cứng chỉ còn tác dụng với một bên |
| `nexttrack`/`previoustrack` | nhạc sở hữu (`MusicPlayer.tsx:264`) | TTS muốn “chương kế” → một trong hai mất nút |
| Âm lượng | nhạc phát full, `useReaderTts.ts` **không** đụng volume | Đọc truyện chồng lên nhạc, không nghe được lời |

Seam đã có sẵn: `frontend/src/features/mediaController.mjs` (registry source +
`installMediaToggle`). Vì vậy thêm **P0** thay vì sửa rải rác:

### P0 — Phân xử media session (một người ghi duy nhất) — **xong** (`6146e4f`)
- TTS đăng ký như một source: `registerMediaSource("tts", { isPlaying, pause, resume })`
  → `installMediaToggle()` vẫn là nơi **duy nhất** gắn `play`/`pause`, và nút cứng
  dừng/phát **cả hai** (đọc + nhạc) mà không cần handler thứ hai.
- Chuyển phần ghi metadata + `nexttrack`/`previoustrack` + `playbackState` khỏi
  `MusicPlayer.tsx` sang `claimMediaOwner(id, payload)` / `releaseMediaOwner(id)`
  trong `mediaController.mjs`. Ưu tiên: **TTS khi đang đọc > nhạc**. Nhạc chỉ
  claim khi đang phát và TTS không sở hữu.
  - Metadata gộp: `title` = “Chương 12 — …”, `artist` = “♪ <tên track>” nếu nhạc
    cũng đang phát; khi TTS dừng, nhạc claim lại bình thường.
  - `nexttrack`/`previoustrack`: TTS active → chương ±1; ngược lại → track ±1.
- ~~**Ducking**: thêm `duck(0.22)` vào `playerStore`~~ — **đã bỏ** (user yêu cầu
  nghe BGM ở đúng âm lượng đã chọn khi đọc aloud). Nhạc và giọng đọc phát song song
  ở volume người dùng đặt; không có hệ số tự động nào, và reload không thể kẹt
  nhạc ở 22%.

Điều kiện đạt (e2e `reader-bgm-session.e2e.mjs`): (a) nhạc đang phát → bấm Đọc →
metadata là chương, **volume nhạc giữ nguyên** (không duck); (b) dừng Đọc →
metadata về track, volume vẫn là giá trị người dùng; (c) `pause` trên khoá dừng cả hai và `play` phát lại cả hai;
(d) TTS idle + bấm `nexttrack` → đổi track, không đổi chương.

## 3. Thiết kế

### P1 — MediaSession + metadata (nhỏ nhất, giá trị lớn nhất) — **xong** (`6146e4f`)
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

### P2b — Phát từ bundle MP3 bằng HTTP Range (đo được: ít pin hơn 3,5×)
`/api/tts/stream` trả **WAV 48 kHz mono** (96 kB/s), trong khi bundle trên đĩa là
**MP3 ~220 kbps**. Đo trên 4 chapter cache thật:

| | mỗi chương (≈3,3 phút) | mỗi giờ nghe |
|---|---|---|
| WAV từ `/api/tts/stream` | 19 MB | ~345 MB |
| MP3 trong `cache/tts/*.mp3` | 5,5 MB | ~99 MB |

Radio là phần tốn pin nhất khi nghe ngoài màn hình, nên chương đã pre-render nên
được phát **thẳng file MP3 của bundle** với `Range` (`<audio src=…>` một lần cho
cả chương): ít dữ liệu 3,5×, giải mã nhẹ hơn (không cắt WAV thành blob từng câu),
`setPositionState` có duration thật, và Chrome coi đây là media element bình
thường (đúng đường sống sót khi tắt màn hình). Chỉ chương **chưa** có bundle mới
rơi về đường stream WAV hiện tại.

**Đã làm** (`/api/tts/chapter-audio` + `webui/tts_audio.py` + `useReaderTts.playBundle`).
Đo trên chương 370 của `重生后才发现我有青梅1` (giọng Ngọc Huyền), bundle thật:

| | giá trị đo được |
|---|---|
| kích thước "file ảo" | 7 362 000 B (104 paragraph, 4 bundle khác nhau) |
| thời lượng | 497,1 s (`ffprobe`) → **118 kbps** ≈ 53 MB/giờ |
| `Content-Length` khai báo vs bytes thật | bằng nhau (7 362 000) |
| `Range: bytes=1000-2000` | 206, `Content-Range: bytes 1000-2000/7362000` |
| `Range: bytes=99999999-` | 416, `bytes */7362000` |
| chương thiếu 1–14 paragraph (render lỗi, câu sửa) — 28/30 chương liền kề chương 370 | |

Bốn điều học được, ghi lại để lần sau không phải đo lại:

1. **Byte của paragraph không nằm theo thứ tự đọc** — pre-render append theo thứ tự
   render xong. Vì vậy route phục vụ một *file ảo*: đi `items` theo thứ tự đọc, mỗi
   đoạn `seek` vào bundle chứa nó. Không copy, không encode lại.
2. **Một paragraph có thể nằm trong bundle của chương khác** (câu lặp lại được chia
   sẻ), nên tra cứu phải theo `(voice, hash)` trên toàn cache, không lọc `chap = ch`
   — lọc theo chương làm 20+ paragraph của mỗi chương bị coi là "thiếu".
3. **Dòng chỉ có dấu câu ("……") không bao giờ được bundle** (nó render ra im lặng,
   `_save_item` bỏ qua). Nếu tính chúng là "thiếu" thì *không chương nào* đủ để phát
   liền mạch; bỏ qua chúng không mất âm thanh nào.
4. **`dur` trong manifest là số sample, không phải thời lượng giải mã thật**: lệch
   hệ thống ~6% (7 362 000 B / 118 kbps = 497 s, còn tổng sample = 527 s) vì mỗi
   paragraph là một file MP3 riêng. Vì vậy frontend nhân mọi mốc với
   `audio.duration / meta.total` (sai số còn lại ~1 paragraph ở cuối chương), thay
   vì tin tuyệt đối vào sample.

**"Đọc từ đây" trên đường bundle.** Nút này gửi index của block người dùng bôi đen,
và đường bundle **không seek**: `?from=<item>` là một virtual file khác, cắt ngay
tại đoạn đó rồi rebase `start` về 0 (`webui/tts_audio._items`). Seek trên media
đang stream phải thắng một cuộc đua — element phải có metadata, cú ghi
`currentTime` phải không bị nguồn mới reset, iOS phải không bỏ qua vì ngoài user
gesture — và trong trình duyệt thật nó thua, nên chương lại phát từ đầu. Một file
bắt đầu đúng chỗ thì không thể thua. Reader đánh số item theo cả mảng `items` nên
`items[].i` cũng phải là index đó (tiêu đề cũng là một item).

**Thời lượng thật: đếm khung MP3, không hỏi ai.** Chương 138 của
`重生之邻家双子初长成` là ví dụ chuẩn cho cả ba con số sai:

| nguồn | giá trị | vì sao |
|---|---|---|
| manifest (`samples / sr`) | 494,4 s | số sample của synthesiser, không phải của encoder |
| `audio.duration` trong Chrome | 426,2 s | bitrate khung đầu × số byte |
| ffprobe `format.duration` | 426,2 s | cùng một phép ước lượng |
| **`ffprobe -count_frames`** | **20 806 khung → 499,4 s** | giải mã thật, 48 kHz, 1152 sample/khung |

Vì vậy server tự đếm khung: `src/pytb/tts/mp3.py` đi qua header MPEG trong đúng
byte range của từng paragraph (0,3–1 ms mỗi file, cache LRU), và
`TTSChapterCache.chapter_audio` trả `items[].dur` cùng `"exact": true`. Khi
`meta.exact` bật, reader so `currentTime` thẳng với `start` — không cần
`audio.duration`, không clamp, không trôi 14 %.

Cũng vì thế mà card phải lấy mẫu **mỗi frame**: `timeupdate` chỉ bắn ~4 lần/giây
nên card trễ tới 250 ms. `playBundle` chạy vòng `requestAnimationFrame` khi trang
visible, dừng khi ẩn (trình duyệt ngừng rAF) và `timeupdate` tiếp quản — đúng ca
"tắt màn hình vẫn đọc".

**Nhịp highlight đi theo byte, không theo ước lượng.** `meta` giờ mang
`bstart`/`blen` cho từng đoạn — offset thật trong file đang phát — và reader tìm
đoạn bằng `currentTime / duration × bytes`. `start`/`dur` lấy từ sample trong
manifest và lệch có hệ thống: chương 138 đo được 494,4 s ước lượng trên file
426,2 s (14 %). Với ước lượng đó card chạy nhanh hơn tiếng rồi dừng trước cuối
chương — đúng hiện tượng "highlight nhảy liên tục, không chờ TTS". Byte thì không
lệch, vì độ dài một đoạn đúng bằng file MP3 của nó. Bật `?ttsdebug=1` để xem
`from/i/t/dur/meta/scale/rate/est`.

**Không tin `audio.duration`.** Với MP3, element chỉ *đoán* độ dài (bitrate khung
đầu × số byte) và còn tăng dần khi đang tải; bundle lại là nhiều MP3 ghép. Một
duration sai cỡ 0,4 s cho chương 9 phút làm card quét hết chương trong ~3 giây rồi
đứng ở đoạn cuối trong khi giọng vẫn đọc. `total()` chỉ nhận duration khi nó nằm
trong `[0,6, 1,6] × meta.total`; ngoài band thì dùng `meta.total` (lệch ~14 %, chậm
một chút, không bao giờ chạy trước). `reader-chapter-pacing.e2e.mjs` dựng đúng ba
kiểu sai (quá ngắn, quá dài, NaN) và đo nhịp bằng thời gian thật; thêm hai test cho
bảng byte hỏng (`bstart` toàn 0 → card nhảy xuống paragraph cuối; bảng lệch file →
card teleport) và một test cho `exact` (bỏ nhánh `exact` là card trễ).

Cùng lúc sửa một lỗi tốc độ: gán `audio.src` reset `playbackRate` về
`defaultPlaybackRate`, nên đặt rate trước khi gán `src` làm mọi chương phát ở 1×.
`begin` đặt lại rate sau `loadedmetadata`.

Đo trên chương 138 (`重生之邻家双子初长成`, 494 s / 6,8 MB cho cả chương): bấm "Đọc từ
đây" ở đoạn 20 → request `…&from=21`, file dài **340 s**, `playbackRate` 1,5 khi
setting là 1,5×, card ở đúng đoạn 21 rồi 22 khi phát tiếp.

**Bundle thiếu đoạn đích thì đừng kẹp về đoạn cuối.** Cache của một chương chỉ có
những paragraph mà pre-render đã chạm tới (`items[-1:]` ở server, và
`items.find(i >= from) || items[last]` ở `playBundle`). Khi đoạn được hỏi nằm ngoài
phần đó — pre-render dừng trước cuối chương, hoặc một đoạn không render được (dòng
chỉ có `……`) — cả hai đầu đều kẹp về đoạn *có audio* gần nhất, và nếu quá cuối thì
đó là **đoạn cuối chương**: bấm "Đoạn sau" thỉnh thoảng ném card thẳng xuống đáy
chương và đọc lại đúng đoạn cuối. `playFrom` giờ chỉ dùng bundle khi
`meta.items[0].i === index`; lệch thì đọc bằng đường stream từng câu (đúng đoạn, và
ghi luôn vào cache nên lần sau có bundle). Test `"Đoạn sau" plays the next paragraph
even when the bundle stops short`.

Chương thiếu ≤ 12 paragraph thì engine **render nốt** trước khi trả lời
(`chapter_audio(..., fill=12)`, ~0,5 s/paragraph, một lần cho mỗi chương); thiếu
nhiều hơn thì coi như chưa pre-render và rơi về stream WAV — mà stream tự ghi vào
cache, nên **lần nghe thứ hai** của chương đó đã có bundle.

**Tạm dừng không được biến thành "đọc lại từ đầu chương".** Có hai đường dẫn tới
lỗi đó: (1) pause đủ lâu thì trình duyệt nhả media resource và element trở lại với
`currentTime = 0`, nên `play()` phát lại từ giây đầu trong khi card vẫn chạy theo
bình thường — `pause()` ghi `{src, time}`, `resume()` đặt lại `currentTime` trước khi
play nếu nguồn vẫn seekable; (2) phiên bị xoá *trong lúc pause* (media-session
`stop` của OS, đồng bộ vị trí hai thiết bị) → `stop()` xoá `currentItem` nên nút
play quay về đoạn 1 — `resumeItemRef` giữ đoạn đang đọc qua `stop()` (reset khi đổi
chương) và `play()` dùng nó, nhãn panel đổi thành "Tiếp tục".

**Trên điện thoại còn đường thứ ba: seek bị từ chối mà không báo lỗi.** Desktop
giữ playhead của element đang pause, nên `currentTime = …` sống được tới `play()`.
Android Chrome nhả media resource của element idle sau ~30 s, iOS thì khi thiếu
bộ nhớ — lúc ấy element báo `emptied`, `currentTime` về 0, và **viết `currentTime`
bị nuốt im lặng** (không throw, không seek): `play()` lại đọc từ giây đầu của file
(= đầu chương với bundle). Nên:

- `pause()` ghi cờ `droppedRef` khi thấy `emptied` lúc đang `paused` — `resume()`
  biết chắc playhead đã mất và **không seek**, mà gọi `playFrom(paragraph)` để lấy
  một virtual file *bắt đầu đúng đoạn* (`?from=<item>` — không có seek nào để thua).
- Kể cả khi không có `emptied`, seek vẫn có thể rơi: sau `play()` resolves,
  `watchRestarted()` cho seek một cửa sổ `RESUME_GRACE_MS` (1,2 s) để `currentTime`
  chạy tới vị trí đã lưu; không tới (hay chạy từ 0 lên) thì gọi `playFrom(paragraph)`
  như trên. Đây là cơ chế *verify rồi sửa* — không có cách nào đoán trước một seek
  có sống hay không.

Test
`frontend/tests/reader-tts-resume.e2e.mjs` (3 test): mock chapter-audio có hỗ trợ
HTTP Range (nguồn không seekable thì không đặt lại được playhead); test thứ ba
định nghĩa `currentTime` setter no-op ngay trên element để đóng vai Android từ chối
seek, rồi khẳng định repair phải xin `?from=<đoạn đang pause>` — bỏ nhánh repair là
fail (play chạy hết bundle rồi chuyển chương).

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
| P0 phân xử media | `frontend/src/features/mediaController.mjs`, `MusicPlayer.tsx`, `playerStore.ts` | trung bình (đụng nhạc đang chạy) | ~120 dòng + 1 e2e |
| P1 MediaSession | `frontend/src/features/reader/useReaderMediaSession.ts` (mới), `useReaderTts.ts` | thấp | ~150 dòng + 1 e2e |
| P2 gapless | `frontend/src/lib/audioQueue.ts` (mới), `useReaderTts.ts` | trung bình (highlight theo `timeupdate` phải theo element đang phát) | ~200 dòng + 1 e2e + unit |
| P2b phát MP3 bundle (Range) | ✅ `webui/tts_audio.py`, `/api/tts/chapter-audio`, `useReaderTts.playBundle` | xong | +560 dòng (backend + hook) + 9 unit + 2 e2e |
| P3 background | `useReaderTts.ts`, `ReaderPage.tsx` (prefetch chương) | trung bình (RAM, gọi API sớm) | ~120 dòng + e2e |
| P4 watchdog | `useReaderTts.ts` | thấp | ~50 dòng + unit |
| P5 controls | `useReaderMediaSession.ts` | thấp | ~40 dòng |

Ngân sách bundle: P1–P5 chỉ thêm code vào chunk `ReaderPage` (đã lazy), **không
được** tăng entry — đo lại `index-*.js` gzip sau mỗi phase (hiện 410,74 / 131,92 kB).

P0 phải xong trước P1: nếu TTS ghi `mediaSession` khi `MusicPlayer` còn sở hữu
metadata/next/prev thì notification và nút tai nghe sẽ nhấp nháy hoặc mất.

Mỗi phase = một commit xanh: `tsc`, `npm run build`, unit, e2e (mức bình thường
**43 pass / 2 fail** AudioLines), Python không đổi.

## 7. Trạng thái

Đã xong trong `6146e4f` (P0 + P1):

- `mediaController.mjs`: `claimMediaOwner(id, payload)` / `releaseMediaOwner(id)` /
  `setMediaOwnerPlaybackState(id, state)` / `mediaOwner()`; ưu tiên `tts 20 > bgm 10`,
  người thắng ghi metadata + `next/previoustrack/seek/stop` + `playbackState`,
  người thua nhận lại ngay khi người thắng release.
- `MusicPlayer.tsx`: không còn ghi `navigator.mediaSession` trực tiếp; claim `"bgm"`.
  Volume ra = `volume` (đúng slider người dùng) — không còn ducking khi TTS đọc.
- `useReaderTts.ts`: claim `"tts"` suốt thời gian có phiên đọc (playing/loading/paused),
  metadata `"12. <tên sách>"` + `artist` = tác giả, key `next/prev` → chương ±1,
  `seek` → đoạn ±1, `stop` → dừng đọc. `playbackState` cập nhật riêng để pause không
  làm mất notification.
- `ReaderPage.tsx`: `jumpChapter(±1)` dùng chung cho auto-advance và phím khoá màn hình;
  `setMusicDucked(tts.state !== "idle")` (có cleanup khi unmount).
- Test: 4 test mới trong `frontend/tests/media-controller.test.mjs`; kiểm tra thật
  bằng Playwright với session giả (metadata/playbackState/5 handler, `stop` từ khoá
  màn hình → metadata về `null`).

Đo lại: frontend unit **85 pass**, e2e **43 pass / 2 fail** (AudioLines), Python
**602 OK (1 skip)**, entry gzip **131,91 kB** (không tăng), `ReaderPage` chunk
83,24 kB. Đã kiểm: claim/release chạy trong page thật. **Chưa kiểm**: tắt màn
hình trên máy thật (Android Chrome/Firefox) — vẫn cần checklist thủ công §5, và
P2–P4 mới là phần chống freeze.

## 7b. Trong app Android: phát bằng service của hệ thống (**xong**, APK 1.9)

Trình duyệt giữ tab sống vì audio đang phát; **WebView trong app thì không** — màn
hình tắt là trang bị freeze, timer đứng, và code "hết chương → nạp chương sau"
không bao giờ chạy. Đó là lý do "đọc aloud tắt màn hình" chỉ hỏng trên APK.

Cách sửa giống app nghe nhạc: **phát bằng `MediaPlayer` trong một foreground
service**, không phát bằng thẻ `<audio>` của trang.

| Thành phần | Vai trò |
|---|---|
| `PlaybackService.java` | `MediaPlayer` + `setWakeMode(PARTIAL_WAKE_LOCK)` + `startForeground(…FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK)` + `MediaSessionCompat` + notification (Trước / Tạm dừng / Dừng) |
| `PlayerBridge.java` (`window.PytbAudio`) | `play(url,title,sub,ch,rate,start)`, `pause/resume/stop/seek/setRate`, `state()` trả JSON |
| `frontend/src/features/reader/audio/nativeAudio.ts` | Adapter **thay thế `<audio>`**: cùng API mà `playBundle` đang dùng (`src`, `currentTime`, `duration`, `addEventListener("loadedmetadata"/"timeupdate"/"ended")`), nên card, "đọc từ đây", resume giữa câu vẫn chạy nguyên |
| `useReaderTts.ts` | `pause/resume/stop/setRate` gọi thêm native (`pauseNativeAt` / `resumeNative` / `nativeStop` / `nativeSetRate`) |

Đo trên emulator (API 35, chương 673 của `重生之邻家双子初长成`, giọng Ngọc Huyền):

| | |
|---|---|
| trước khi tắt màn hình | `position 2,489 s`, `playing true` |
| sau **60 s** `mWakefulness=Asleep` | `position 67,134 s`, `playing true` |
| lượt khác (chương 674, ngắn) | hết chương khi đang ngủ → `ended true` |
| `dumpsys audio` khi đang ngủ | có player `state:started` |
| `node tools/android/screenoff_probe.mjs --seconds 35` | `ok: playback continued with the screen off` |

Ba lỗi đã phải sửa, mỗi cái đều "trông như đang chạy":

1. **`typeof bridge.state === "function"` sai trong WebView.** Object từ
   `addJavascriptInterface` có method, nhưng engine báo `typeof` là `object`, nên
   phép dò tắt luôn đường native — app vẫn đọc (bằng thẻ `<audio>`), chỉ hỏng khi
   tắt màn hình. Phải **gọi thử** rồi bắt lỗi.
2. **`MediaPlayer` trả `Error (-38,0)` với chính URL của `/api/tts/chapter-audio`.**
   Cùng URL đó gọi tay thì phát được, mà đi qua `play()` của trang thì không —
   file là **một virtual file ghép hàng chục MP3**, và NuPlayer không nuốt nổi
   kiểu đó khi mở qua HTTP. Cách chữa: service **tải về file trong
   `cacheDir/chapters/`** rồi `setDataSource(path)`; giữ 2 file LRU. Đổi lại thêm
   ~1–3 s tải trước khi nghe (thông báo đã hiện trong lúc tải).
3. **Callback của player đã bị thay vẫn bắn.** Trang gọi `play()` hai lần cho cùng
   chương (re-render, bấm lần hai) → `open()` release player cũ giữa lúc
   `prepareAsync` → `onError` của player cũ gọi `stopSelf()`, giết luôn phiên mới.
   Sửa: `release()` detach listener trước khi release, mọi callback kiểm
   `mp != player`, và `open()` bỏ qua khi URL trùng với phiên đang chuẩn bị.

### 7e. Bấm "Chương sau" liên tục bị **chồng tiếng** (APK 1.12)

Triệu chứng: đang đọc, bấm next vài lần thì có **nhiều giọng đọc cùng lúc**. Hai
con đường dẫn tới đó, cả hai đều là "một engine không được tắt":

1. **Trang và service cùng phát.** `playBundle` chọn engine theo URL, nhưng khi
   chuyển từ đường stream (`<audio>` của trang, hoặc pack `blob:`) sang đường
   native, thẻ `<audio>` cũ **không** bị pause — nó tiếp tục blob của chương
   trước. Luật giờ nằm ở `audio/playEngine.mjs` (`planPlayback`): engine không
   được chọn **phải bị dừng**, và `blob:` luôn thuộc về trang.
2. **Một lượt tải xong muộn mở thêm trình phát.** `PlaybackService.open()` tải
   chương rồi mới `prepare`; bấm next giữa lúc tải thì luồng cũ vẫn chạy tiếp và
   `prepare` một `MediaPlayer` **thứ hai** cho chương đã bỏ. Thêm `sessionToken`:
   mỗi `open()` tăng số, luồng tải/`prepare` cầm số của mình và bỏ qua khi đã cũ.

Đo (`node tools/android/tts_nav_probe.mjs --chapter 673 --presses 4`, trần 90 s,
chạy ~45 s): bấm next 4 lần + previous 2 lần → `service chapter` 673 → 674 → 673,
**page players 0** ở mọi điểm đo, `dumpsys audio` chỉ một player started.

### 7f. Bấm "Đoạn sau"/"Đoạn trước" liên tục mới là ca nặng nhất (APK 1.13)

Người dùng báo lại chính xác hơn 7e: không phải "Chương sau" mà **"Đoạn sau"**,
bấm vài lần liền thì tiếng chồng lên nhau "một lúc nhiều luồng". Đo được 4
`MediaPlayer` cùng `state:started` trong **cùng một process** sau 4 lần bấm.

Ba nguyên nhân, cả ba đều là "không ai tắt cái đang chạy":

1. **`release()` chỉ tắt `player` của *instance* đang giữ nó.** Bấm đổi đoạn thì
   trang gửi STOP rồi PLAY; STOP đến muộn hơn (hoặc rơi vào một instance mới
   vừa được `startService` tạo ra, `player == null`) nên nó `release()` **không
   gì cả**, còn player cũ vẫn phát. Sửa: `LIVE` — một danh sách **static** giữ
   mọi `MediaPlayer` chưa release; `prepare()` đưa player mới vào rồi **tắt hết
   những cái khác** trước khi `start()`, và `release()` tắt cả danh sách. Như
   vậy "chỉ một giọng" đúng theo cấu trúc, không phụ thuộc instance/token nào.
2. **`startForeground()` gọi quá muộn ⇒ app tự chết.** `open()` chỉ lên
   foreground *sau khi tải xong* chương (LAN ~2 s, nhưng chương lạnh thì lâu
   hơn 5 s). Quá hạn 5 s, Android ném
   `ForegroundServiceDidNotStartInTimeException` và **giết cả process** — mất vị
   trí đọc, và lần bấm sau lại tạo player mới. Sửa: `onStartCommand` gọi
   `startForegroundCompat()` **trước mọi action**. Đo sau khi sửa: `FATAL
   EXCEPTION` 0 trong logcat của cả lượt.
3. **Đường stream từng câu không tắt service.** `playBlob` gán `audio.src` và
   phát bằng thẻ của trang, không đụng tới service, nên khi một lần bấm rơi vào
   đường stream thì chương vẫn đọc dưới dạng native + blob cùng lúc. Sửa:
   `playBlob` gọi `nativeStop()` + `audio.pause()` trước khi gán `src`.

Đo (`node tools/android/tts_nav_probe.mjs --chapter 673 --presses 4`): trước khi
sửa **2 rồi 4** player started; sau khi sửa **1** ở mọi điểm đo, và 0 player còn
lại sau khi dừng. Probe giờ bấm cả "Đoạn sau" (4 lần) và "Đoạn trước" (2 lần)
trước khi bấm chương, đo **hai lần** cách nhau 1,2 s (một player đang wind-down
vẫn báo `started` một nhịp, nên đếm một lần là báo động giả).

**Nợ còn lại (biết, chưa sửa):** khi chương/đoạn vừa được render xong, thỉnh
thoảng một `tts.stop()` từ effect của reader (`ReaderPage` `[chapter]` →
`tts.stop()`) đến *sau* khi phiên mới đã `start()`, nên giọng tắt thay vì đọc
tiếp. Probe ghi chú chứ không fail (`--strict-continuity` để bắt buộc), vì nó
không phải "hai giọng" mà là "một giọng bị tắt". Chi tiết + stack: logcat
`Capacitor/Console` `[tts] stop`.

### 7h. Bản 1.14 "theo" xong thì **mất tiếng** — đừng dừng cái đang chạy (APK 1.15)

Người dùng thử 1.14 trên máy: hết chương thì giọng đọc tiếp sang chương mới được
vài từ, ~1 s sau giao diện nhảy sang chương đó, **rồi âm thanh tắt hẳn**.

Nguyên nhân: bản 1.14 "theo" bằng cách `nativeStop()` rồi `playFrom(đoạn)` —
tức là giết phiên đang đọc đúng chỗ, để rồi chờ server trả lại file. Trên máy
thật bước đó không về kịp (và nếu chương chưa render thì không về luôn). Giọng
đang đọc đúng chỗ rồi thì **không được dừng nó**: chỉ cần đưa chữ, thẻ và
highlight xuống dưới nó.

Cách làm hiện tại (`audio/useServiceAdopt.ts`): không `nativeStop`, không phát
lại. Một pump 250 ms đọc `nativeState().position`, đổi ra đoạn bằng `adoptIndex`
trên manifest của chương đó, rồi tự tô (`highlightParagraph`) và cập nhật thẻ;
quyền tô kiểm mỗi tick (`run !== tokenRef.current` thì thôi), `stop()`/`pause()`
thì `stopPainting()`.

Đo trên emulator, **đúng bản release 1.15** đang ở Dropbox
(`node tools/android/follow_probe.mjs`, service bị đẩy sang chương kế bằng
`PytbAudio.play` để mô phỏng queue advance):

| | 1.14 | 1.15 |
|---|---|---|
| trang theo sang chương kế | có | có (`n=674`) |
| highlight | chương cũ | đúng đoạn, **và chạy theo** (`band` đổi theo giây) |
| playhead sau khi theo | 0 (dừng) | **1,3 → 9,3 s** (vẫn đọc) |
| số player started | – | 1 |

Cạm bẫy khi đo (đã mất cả buổi vì nó): `gradlew assembleDebug` **không copy lại
asset** khi chỉ đổi file trong `frontend/` (mergeAssets thấy "up-to-date"), nên
APK mới vẫn chứa bundle cũ — trang báo hash `ReaderPage-whaniFHt.js` trong khi
bản build là `ReaderPage-CoZpeth8.js`, và mọi kết luận về code mới là sai. Phải
`./gradlew clean assembleDebug`. Ngoài ra Android **restore dữ liệu app khi cài
lại** (`allowBackup`) nên WebView có thể quay lại với shell cũ trong cache của
service worker — xem log `[follow]` (tạm thời) hoặc hash asset để biết mình đang
đo bản nào.

### 7i. Theo chương xong thì **mất highlight câu**, chỉ còn highlight đoạn (APK 1.16)

Người dùng báo tiếp: "highlight para đã fix nhưng sau khi qua chapter mới
highlight segment bị mất chỉ còn highlight para".

Đúng như mô tả: pump của `audio/useServiceAdopt.ts` chỉ vẽ **band** đoạn
(`highlightParagraph`). Tô câu là một bước riêng, và trong `playBundle` nó đi qua
`itemProgress` + `partAt` trên `item.parts` của manifest (`[startChar, endChar,
samples]` mỗi câu) rồi `highlightSentence`. Bản follow thiếu đúng bước đó.

Nay pump làm y hệt `playBundle`: mỗi tick đổi đoạn thì vẽ band; rồi tính
`part = partAt(item, itemProgress({item, seconds}))` (chỉ đổi khi `part` đổi),
gọi `setCurrentPart(part)` và `highlightSentence(doc, element, span[0], span[1])`.
Đoạn nào không có `parts` thì bỏ qua (band vẫn đúng).

Đo trên emulator với bản 1.16 (`node tools/android/follow_probe.mjs`):
`sentence marks: 8/8 samples`, câu cuối đo được
`"mong mọi người ủng hộ thật nhiều,"`, band chạy theo giọng, playhead 1,7 → 8,9 s.
E2E (`reader-follows-service.e2e.mjs`) đòi `.rd-tts-sent` xuất hiện **và đổi**
khi playhead đi từ 1/3 sang 2/3 đoạn; thử phá (bỏ đúng hai dòng tô câu) → test đỏ.

### 7j. Đọc vài chương thì **tự dừng** — hàng đợi cạn (APK 1.17)

Người dùng báo: "đọc một vài chapter thì read aloud tự dừng, không đọc nữa".

`PlaybackService` chỉ được trao **queue 2 chương** lúc `play()` (đủ cho một lần
vượt ranh giới khi màn hình tắt). Nhưng khi trang *theo* giọng đọc (mục 7g/I),
trang không sở hữu phiên nên **không ai nạp thêm**: đọc hết 2 chương đó thì
`setOnCompletionListener` thấy queue rỗng → `stopSelf()` → im.

Nay mỗi lần trang theo một chương mới, nó nạp thêm 2 chương kế vào **phiên đang
chạy**:

* Java: `ACTION_QUEUE` + `PlaybackService.appendQueue(context, json)` →
  `appendTracks()` (bỏ chương trùng, bỏ chính chương đang đọc).
* Bridge: `PytbAudio.queue(json)`.
* TS: `nativeExtendQueue(tracks)` + `queueAfter(chapter, total)` (dừng ở cuối
  sách) gọi từ `audio/useServiceAdopt.ts` mỗi lần adopt.

Test: `frontend/tests/follow-service.test.mjs` (12 test đơn vị: refill 2 chương,
dừng ở cuối sách, số rác) và `reader-follows-service.e2e.mjs` (5 test) — ca mới
đòi `queue` được gọi với `[3, 4]` sau khi theo sang chương 2 và không vượt quá
sách 5 chương. Thử phá (bỏ đúng lời gọi `nativeExtendQueue`) → test đỏ.

### 7g. Giọng đọc sang chương sau mà **chữ và highlight vẫn ở chương cũ** (APK 1.14)

Triệu chứng người dùng báo: "read aloud đã đọc qua chương tiếp theo nhưng giao
diện, highlight para, highlight segment vẫn còn ở chương cũ".

Nguyên nhân không phải highlight: `PlaybackService` mang **queue 2 chương kế**
(đó là cách duy nhất để đọc tiếp khi WebView bị freeze), nên nó tự vượt ranh giới
chương trong khi trang vẫn đứng ở chương người dùng bấm. Trang chỉ *theo* service
qua `visibilitychange` — mà màn hình đang bật thì sự kiện đó không xảy ra, nên
tiếng ở chương N+1, chữ/card/highlight ở chương N.

Sửa (thay hẳn `visibilitychange`-only):
* `hooks/useNativeChapterCatchUp.ts` hỏi `nativeState()` mỗi **1 s** khi trang
  visible; quyết định nằm ở `audio/followService.mjs` (`followTarget` — chỉ theo
  khi service đang `active && playing`, chương là số nguyên trong sách, và nhảy
  ≤ **2** chương vì queue chỉ sâu 2; quá thế là sách khác hoặc số rác).
* `hooks/useServiceFollow.ts` giữ chương + vị trí cần theo; `ReaderPage` đặt
  `autoPlayRef` để effect `[chapter]` **không** gọi `stop()` (nếu không, giọng
  tắt ngay lúc vừa sang chương mới).
* `audio/useServiceAdopt.ts` + `adoptIndex()`: đọc manifest của chương mới và
  chuyển vị trí giây của service thành **đoạn** (`{i, start, dur}`), rồi phát lại
  từ đúng đoạn đó — không quay về đoạn 1 của chương.

Test: `frontend/tests/follow-service.test.mjs` (9 test đơn vị cho `followTarget`,
`serviceSeconds`, `adoptIndex`) và `frontend/tests/reader-follows-service.e2e.mjs`
(3 test Playwright với `window.PytbAudio` giả lập service): trang đi theo sang
chương 2, xin audio `n=2&from=3` (đúng đoạn đang đọc), và service đã dừng thì
**không** kéo trang đi. Đã thử phá: bỏ polling (chỉ còn `visibilitychange`) → 2
test đỏ.

### 7d. Chương chưa có audio: **chờ render**, không đọc từng câu (APK 1.11)

Đường stream từng câu (`/api/tts/stream`, một blob mỗi câu) là thứ *đã bị thay*
bởi bundle từ P2b, nhưng nó vẫn là **mặc định cho mọi chương chưa cache** — tức
mọi chương lần đầu được đọc. Nó hỏng khi tắt màn hình (cần JS giữa các câu) và cần
một fetch cho mỗi câu. Nay:

* `ensureChapterSource()` (`audio/chapterSource.ts`): pack/bundle có sẵn ⇒ trả
  ngay; chưa có ⇒ **báo máy chủ render chương đó** rồi chờ, hiện dòng
  "Đang tạo audio cho chương này… N%" trong panel;
* `POST /api/tts/cache/start` bị **503 "tts not ready (state=loading)"** khi model
  chưa nạp — đúng trạng thái của một server vừa bật. Vòng retry 2 s (kèm một lần
  gọi status để kích warm-up) biến từ chối thành *chờ*, tối đa 90 s;
* mỗi lần poll phải `reload()` cache meta, nếu không 409 đầu tiên bị nhớ và vòng
  chờ hết giờ trong khi server đang render.

Đo trên server thật (chương 5 của `重生之邻家双子初长成`, 2 866 ký tự):

| bước | kết quả |
|---|---|
| `cache/start` khi model đang load | 503 sau 0 s, 503 sau 7 s, **200 sau 11 s** |
| meta 409 → 200 | **34 s** (11 đoạn, `exact: true`) |
| sau đó | phát **một** file bundle — không có request `/api/tts/stream` nào |

Stream từng câu giờ chỉ còn là đường cuối: chương không render được (không có
chữ, model lỗi) hoặc bấm "Đoạn sau" ở đoạn mà bundle không phủ.

### 7c. Hai lỗi sau khi bật native (APK 1.10)

**"Không tự cuộn, không tô sáng khi đang đọc"** — adapter native không báo gì khi
service chết giữa `prepare`/download: `loadedmetadata` không bao giờ tới, nên
`playBundle` treo và **không có bộ vẽ nào chạy** (không band, không câu, không
cuộn). Sửa hai lớp:

* watchdog 12 s trong adapter: không có `duration` ⇒ emit `error` để rơi về
  stream từng câu (đường đó vẫn tô sáng);
* `state.active === false` trước khi `loaded` ⇒ cũng `error` ngay, không chờ.

Kèm theo: **`ended` phải được xét trước `error`**. Chương cuối sách không có
chương kế, service thử URL `n=675` → server trả **400**, và adapter báo `error`
⇒ reader quay lại stream và **đọc lại chương vừa đọc xong** (người dùng thấy:
hết chương thì tô sáng biến mất và giọng đọc từ đầu). Một chương đã xong là xong.

Đo lại trên UI thật (ch674, `n=674`), mẫu mỗi 6 s:

| t | position | `.rd-tts-active` | `.rd-tts-sent` | scrollY |
|---|---|---|---|---|
| 6 s | 4 | 1 | 1 | 0 |
| 18 s | 16 | 1 | 1 | 63 |
| 30 s | 29 | 1 | 1 | 266 |
| 36 s | 35 | 1 | 1 | 266 |

**"Tắt màn hình, hết chương thì không đọc tiếp"** — service chỉ biết một chương.
`playBundle` giờ đưa trước **hai chương kế** (`chapterAudioUrl(n+1)`, `n+2`) vào
`PytbAudio.play(..., queueJson)`; service giữ một `ArrayDeque<Track>`, hết chương
thì tự mở chương kế, chương nào tải/hỏng thì **bỏ qua** chứ không chết cả phiên.
Đo: ch674 (queue ch673), tắt màn hình 50 s → `chapter: 673`, `playing: true`.

Trang vẫn phải **đuổi kịp** khi mở lại: `hooks/useNativeChapterCatchUp.ts` nghe
`visibilitychange`, nếu service đang ở chương sau thì `nativeStop()` + nhảy
chương đó và đọc tiếp từ đầu chương (trong chương đó thì không biết đang ở đoạn
nào). Không làm vậy thì có **hai playhead**: chữ ở chương cũ, tiếng ở chương mới.

Còn lại: `resume()`/`pause()` đi qua native chỉ khi `nativeActive()` đúng; đường
**stream từng câu** (chương chưa cache) vẫn là thẻ `<audio>` — chương lạnh vẫn
dừng khi tắt màn hình, đúng giới hạn đã biết (đường bundle/pack mới sống).

## 8. Pin: cái gì tốn, cái gì không

- **MediaSession (metadata + handler)**: ~0. Không poll, không timer; chỉ là
  vài event handler. `setPositionState` cũng chỉ gọi khi đổi trạng thái.
- **Ducking nhạc**: ~0 thêm. Nhân gain trên graph có sẵn; nhạc vẫn giải mã y như
  khi nghe nhạc một mình. Phần thêm duy nhất là giải mã giọng đọc (vài % một core).
- **Nghe khi tắt màn hình rẻ hơn nhiều so với để màn hình sáng**: màn hình thường
  là thứ ngốn pin nhất (≈10–20 %/giờ), audio + radio ≈2–5 %/giờ.
- **Chỗ tốn thật**: dữ liệu truyền. WAV 96 kB/s ≈ 345 MB/giờ so với MP3 bundle
  ≈99 MB/giờ (3,5×) — xem P2b.
- **Chỗ tốn trên máy chủ, không phải điện thoại**: synthesize TTS khi chương
  chưa cache (VieNeu ONNX), và pre-render nền. Điện thoại chỉ giải mã.
- **P3 buffer sâu**: thêm RAM (WAV ~19 MB cho 3,3 phút) và một ít GC — không
  đáng kể về pin, nhưng nên giới hạn theo cửa sổ.
- **Không làm**: Wake Lock (giữ màn hình sáng — tốn nhất), silent keep-alive
  (Chrome phạt "inaudible media"), `setInterval` cập nhật position.

Chưa đo trên máy thật (máy này không có điện thoại): cách đo khi cần là
`adb shell dumpsys batterystats --reset`, nghe 30 phút tắt màn hình, so với
30 phút chỉ nghe nhạc và 30 phút đọc màn hình sáng.

## Tô sáng không được "xoá trước, vẽ sau"

Ba đường có thể lấy mất dấu tô sáng rồi không đặt lại gì — trên điện thoại người
dùng thấy đúng hiện tượng "background lúc hiện lúc không":

1. `highlightParagraph()` (band `--tts-active`) xoá **mọi** `.rd-tts-active` rồi
   mới `if (!element) return`. Thiếu element ⇒ band mất cho tới đoạn kế tiếp.
2. `highlightSentence()` xoá `.rd-tts-sent` rồi mới dựng range. `rangeForSpan()`
   trả `null` (offset của bundle cũ so với text mới) ⇒ dấu câu biến mất.
3. `playBlob()` gắn `timeupdate` cho từng blob và chỉ gỡ khi blob kết thúc. Blob
   bị bỏ rơi (đổi phiên, element mất `src` trong lúc pause) không bao giờ nhận
   `ended` ⇒ listener cũ vẫn vẽ, xen kẽ với listener mới.

Luật hiện tại: **không dựng được đích thì giữ nguyên dấu cũ**; và **chỉ một bộ vẽ
sống tại một thời điểm** (`painterRef` + `takeOverPainting` trong
`useChapterBundle.ts`, bỏ qua khi `pausedRef` hoặc token đã đổi).

Đo trên emulator (`sample` mỗi frame, 24 s): 0 khung mất dấu, 0 lần band đổi
trạng thái, 11 câu đi đúng thứ tự. Test giữ luật:
`frontend/tests/reader-tts-highlight-flicker.e2e.mjs`.

### Vì sao thẻ nhảy lùi / dấu câu nhảy qua lại (đo trên emulator)

Đo bằng `?ttsdebug=1` (dòng `from= i= t= dur meta scale rate st`) + lấy mẫu DOM
mỗi 180 ms trên chương 399 của `都重生了谁谈恋爱啊`:

| | trước | sau |
|---|---|---|
| thẻ lùi bước | 2 (43 → 41) | 0 |
| dấu câu quay lại câu cũ | 2 | 0 |
| dòng debug còn cập nhật khi đã stream | có (`i=2` trong khi thẻ ở 1…4) | không (đứng yên = phiên chết) |

Nguyên nhân: pump của bundle sống sót qua phiên, và `pump()` tự lên lịch lại sau
khi `onTime()` đã kết thúc phiên (`stopPump` huỷ id cũ, `frame` được gán id mới).
Sửa: quyền vẽ kiểm ở **mỗi tick** (`painterRef.current === cleanup`) và cờ
`stopped` chặn việc lên lịch lại; `startPump` không hồi sinh phiên đã dừng.
