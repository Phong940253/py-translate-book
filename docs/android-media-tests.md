# Test đọc aloud, nhạc nền và nút tai nghe trên Android

Tài liệu này là danh sách **case kiểm được** cho ba thứ hay bị coi là "hỏng trên
Android": đọc aloud (TTS), nhạc nền (BGM), và nút bấm trên tai nghe / trên thông
báo. Mỗi case ghi rõ cách làm, cách đo và kết quả mong đợi — để lần sau ai sửa
phần audio cũng biết mình vừa làm hỏng cái gì.

## 0. Ba thứ đã từng chặn tiếng, và vì sao

Đọc và nhạc trên app **đã từng im lặng hoàn toàn** dù mọi request nhìn vẫn ổn.
Ba nguyên nhân, cả ba đều đo được và đã sửa:

| Triệu chứng | Nguyên nhân thật | Sửa ở đâu |
|---|---|---|
| Bấm "Đọc chương" không có tiếng, panel không báo gì | Bundle app chạy ở `https://localhost`, API ở `http://<lan>:5000` → trình duyệt gắn `Sec-Fetch-Site: cross-site`, `guards._same_origin_only` trả **403** cho `POST /api/tts/stream` (mọi GET vẫn 200 nên app trông bình thường) | `webui/guards.py` nhận đúng origin của app (`cors.APP_ORIGINS`) |
| Nhạc nền có thanh phát nhưng không ra tiếng | `<audio src="http://...">` trong trang `https://` bị Chrome **chặn hẳn** → `MediaError 4` (`SRC_NOT_SUPPORTED`); `allowMixedContent` của Capacitor không cứu được media | `MusicPlayer` tải file rồi phát `blob:` (`loadTrackSrc`) |
| Bấm nút mà không có tiếng (khi test tự động) | `node.click()` qua DevTools **không phải user gesture**, `play()` bị từ chối | test phải `adb shell input tap` |

Ngoài ra, WebView **không có** `navigator.mediaSession` và **luôn trả 0** cho
`env(safe-area-inset-*)`, nên app có cầu nối native (`MainActivity` +
`lib/androidBridge.mjs`): `MediaSessionCompat` nhận nút tai nghe →
`window.__pytbMediaKey(action)`, trang đẩy trạng thái sang bằng
`PytbMedia.setState(json)`; inset thật ghi vào `--safe-top` / `--safe-bottom`.

## 1. Chuẩn bị

```bash
source /f/android/env.sh          # adb, ANDROID_HOME, JDK 21
python -m webui.app               # server ở :5000 (hoặc WEBUI_PORT=5066)
adb devices                       # phải thấy emulator-5554

# cài bản mới nhất rồi mở app
adb install -r frontend/android/app/build/outputs/apk/debug/app-debug.apk
adb shell am force-stop com.pytb.reader
adb shell am start -n com.pytb.reader/.MainActivity
```

Trong app: **Cài đặt → Máy chủ** = `10.0.2.2:5000` (emulator trỏ host bằng
`10.0.2.2`; IP LAN như `192.168.1.96:5000` chỉ dùng trên điện thoại thật).

Điều kiện để đọc aloud nghe được: chương đó **đã có bundle trong cache** (đã
pre-render) **và** engine TTS còn ấm. Nếu chưa có, app rơi về đường stream từng
câu — vẫn là case đáng kiểm (case 8).

Chuẩn bị một chương có cache, ví dụ `都重生了谁谈恋爱啊` chương 356.

## 2. Case đọc aloud

| # | Làm | Mong đợi |
|---|---|---|
| 1 | Mở reader → bấm nút tai nghe ở header ("Đọc aloud / TTS") → bấm **Đọc chương** | Giọng đọc bắt đầu trong ~2 s; panel hiện **Tạm dừng**; thanh đọc dưới đáy hiện tiến độ |
| 2 | Chờ 20 s | Đoạn đang đọc được tô sáng và **chạy theo giọng**, không nhảy cóc, không đứng im |
| 3 | Bấm **Tạm dừng**, chờ 5 s, bấm **Tiếp tục** | Tiếp tục **đúng đoạn đang đọc**, không quay về đầu chương |
| 4 | Bấm **Dừng** rồi **Đọc chương** | Đọc lại từ đầu chương (nút đổi nhãn Đọc chương) |
| 5 | Bấm **Đoạn sau** / **Đoạn trước** | Nhảy đúng một đoạn, audio đổi theo (không đọc tiếp đoạn cũ) |
| 6 | Để chạy hết chương | Tự sang chương sau và đọc tiếp; tiêu đề trên reader đổi theo |
| 7 | Đang đọc, khoá màn hình (phím nguồn) chờ 30 s rồi mở lại | Giọng **vẫn đọc tiếp** trong lúc khoá máy; mở lên vẫn đúng đoạn |
| 8 | Chọn chương **chưa** có cache rồi Đọc | Có tiếng trong ~5–15 s (đường stream từng câu); không có lỗi "not ready" |
| 9 | Đang đọc, chuyển sang app khác (Recents) 20 s rồi quay lại | Vẫn đọc; vị trí đoạn không nhảy |
| 10 | Đang đọc, bấm **Tắt chế độ phát nền tương thích** trong panel | Hành vi đổi theo nút (ghi lại để biết chế độ nào đang bật) |

## 3. Case nút tai nghe / thông báo

Nút tai nghe giả lập bằng phím media của Android:

```bash
adb shell input keyevent 85   # PLAY/PAUSE (tai nghe 1 nút cũng gửi mã này)
adb shell input keyevent 87   # NEXT
adb shell input keyevent 88   # PREVIOUS
adb shell input keyevent 86   # STOP
```

| # | Làm | Mong đợi |
|---|---|---|
| 11 | Đang đọc aloud → `keyevent 85` | Tạm dừng; bấm lần nữa đọc tiếp đúng đoạn |
| 12 | Đang đọc → `keyevent 87` | Sang chương sau và đọc tiếp |
| 13 | Đang đọc → `keyevent 88` | Về chương trước |
| 14 | Đang đọc → `keyevent 86` | Dừng hẳn (nút trong panel trở về "Đọc chương") |
| 15 | Đang đọc → mở thông báo hệ thống / màn hình khoá | Thấy tiêu đề chương + nút play/pause; tiêu đề **không** trống |
| 16 | Bấm play/pause **trên thông báo** | Giống case 11 |
| 17 | Không có gì đang phát → `keyevent 85` | Không có gì xảy ra (app không được chiếm nút khi rảnh) |
| 18 | Đang nghe nhạc nền → `keyevent 85` | Nhạc dừng; bấm lại phát tiếp |

Metadata trên thông báo lấy từ `PytbMedia.setState` — kiểm nhanh mà không cần
nhìn màn hình:

```bash
node tools/android/media_probe.mjs --port 9333        # in ra state gần nhất
```

## 4. Case nhạc nền (BGM)

| # | Làm | Mong đợi |
|---|---|---|
| 19 | Vào **Nhạc nền** → bấm play một bài | Có tiếng trong ~1 s; thanh nhạc dưới đáy hiện tên bài |
| 20 | Bấm play/pause trên thanh nhạc | Dừng/phát đúng, không mất vị trí bài |
| 21 | Đổi bài (next) trên thanh nhạc | Sang bài kế, tiêu đề đổi |
| 22 | **Đang đọc aloud**, bật nhạc nền | Cả hai cùng phát; nhạc **không tự nhỏ đi** (quyết định của user, xem `AGENTS.md`) |
| 23 | Đang đọc aloud + nhạc, bấm `keyevent 85` | Cả hai dừng; bấm lại cả hai tiếp tục |
| 24 | Khoá màn hình khi đang nghe nhạc | Nhạc vẫn phát, thông báo hiện tên bài |
| 25 | Vào reader khi nhạc đang phát | Nhạc không bị dừng, thanh nhạc vẫn ở đáy |

## 5. Phần tự động: `tools/android/media_probe.mjs`

Chạy được 6 case, mỗi case in `PASS/FAIL/SKIP` kèm số đo, exit 0 chỉ khi không
có FAIL. Mất **~40 s**; mọi lệnh adb/evaluate đều có deadline nên không bao giờ
treo.

```bash
source /f/android/env.sh          # để có adb
nohup node tools/android/media_probe.mjs   --base http://10.0.2.2:5066   --book "F:/learning/py-translate-book/var/books/都重生了谁谈恋爱啊.epub.translated.epub"   --chapter 340 </dev/null >/f/android/tmp/probe.log 2>&1 & disown
sleep 40; grep -E "^(PASS|FAIL|SKIP)|passed" /f/android/tmp/probe.log
```

| Case | Đo cái gì |
|---|---|
| the chapter opens in the reader | iframe có > 5 đoạn, in ra tiêu đề chương |
| read aloud makes sound from a real tap | mở panel, **chạm thật** vào nút play, chờ `currentTime > 1` |
| pause and resume keep reading the same paragraph | tạm dừng → audio dừng hẳn → tiếp tục → chạy lại |
| background music makes sound from a real tap | chạm thật vào nút Phát của một bài, chờ `currentTime > 1` |
| background music follows the headset key | `keyevent 85` → dừng, `85` → phát tiếp |
| the lock screen learns what is playing | `window.__pytbLastState` có tiêu đề + `playing` |

Cách script nhìn thấy audio: reader tạo phần tử bằng `new Audio()` nên nó không
nằm trong DOM — script cài spy qua `Page.addScriptToEvaluateOnNewDocument` trước
khi trang nạp, rồi đọc cả spy lẫn `<audio>` trong DOM.

**Đừng chạy hai lượt cùng lúc** (hai tiến trình cùng bấm lên một máy): chúng giành
nút của nhau và case pause/resume fail giả.

Còn lại phải làm tay: khoá màn hình (case 7), tua/nhảy đoạn, tự sang chương,
thông báo hệ thống — vì WebView đóng băng khi tắt màn hình nên CDP không trả lời.

## 5b. Case tắt màn hình: `tools/android/screenoff_probe.mjs`

```bash
node tools/android/screenoff_probe.mjs --seconds 60
```

Bấm "Đọc chương" **qua giao diện**, tắt màn hình bằng phím nguồn, chờ, mở lại và
so vị trí phát của native. Kỳ vọng: playhead tiến ~N giây, hoặc chương kết thúc
(`ended: true`) — cả hai đều là "vẫn phát khi màn hình tắt". Cờ `playing` một mình
không nói gì: một trang bị freeze vẫn báo `playing`.

## 5c. Case chuyển chương khi đang đọc: `tools/android/tts_nav_probe.mjs`

```bash
node tools/android/tts_nav_probe.mjs --chapter 673 --presses 4   # ~45 s, trần 90 s
```

Mở chương, dừng phiên cũ, bấm "Đọc chương", **bấm "Đoạn sau" 4 lần** (300 ms
một lần) rồi "Đoạn trước" 2 lần, sau đó **bấm "Chương sau" liên tiếp** (250 ms
một lần) và "Chương trước"; sau đó khẳng định:

* chương của service tiến/lùi đúng, không nhảy qua chương trống;
* **chỉ một giọng đọc**: số phần tử `<audio>` của trang đang phát ≤ 1 (spy gắn
  vào `window.Audio` trước khi trang nạp — phần tử của reader không nằm trong DOM
  nên `querySelector` không thấy) và `dumpsys audio` chỉ có một player started.

Đếm player phải **lấy hai mẫu cách nhau 1,2 s** và chỉ tin mẫu thứ hai: một
player vừa bị thay vẫn báo `state:started` thêm một nhịp, nên đếm một lần cho ra
"2 giọng" trong khi thực tế chỉ có một (báo động giả đã gặp). Ca "bấm đoạn" là ca
nặng nhất — trước bản 1.13, 4 lần bấm "Đoạn sau" để lại **4 player** cùng
`started`; xem `docs/read-aloud-background.md` §7f.

Cờ `--strict-continuity` biến ghi chú "giọng bị tắt thay vì đọc tiếp" (nợ đã
biết, do effect `[chapter]` của reader gửi `tts.stop()` muộn) thành lỗi. Mặc
định nó chỉ là ghi chú, vì lỗi đó không phải "hai giọng".

Bài học về thời gian chạy: probe **phải có watchdog** (ở đây 90 s cho toàn bộ
case) và mọi vòng chờ đều có trần. Lượt test mobile trước đó chạy cả tiếng rồi
treo GUI, vì vòng chờ không có trần: một trang bị freeze không bao giờ trả lời.
Đừng dùng Playwright cho việc này — CDP qua `webview_devtools_remote` nhanh hơn
và không cần browser.

Mỗi lệnh CDP có **timeout riêng** (`Promise.race`, 8 s): một `Runtime.evaluate`
vào WebView đang điều hướng không bao giờ trả lời, và promise treo chính là thứ
làm lượt chạy trước treo cả tiếng. Watchdog của probe **không được `unref()`** —
unref rồi thì process thoát trước khi watchdog kịp bắn, và triệu chứng là
`Detected unsettled top-level await` thay vì một dòng FAILED rõ ràng.

### Mobile MCP (điều khiển máy thật/emulator bằng tool)

Đã thêm vào `~/.free-pi/agent/mcp.json`:

```json
{ "mcpServers": { "mobile": { "command": "npx", "args": ["-y", "@mobilenext/mobile-mcp@1.0.20"] } } }
```

`/reload` trong phiên (hoặc khởi động lại free-pi) rồi `/mcp` để thấy các tool
`mcp__mobile__*` (liệt kê thiết bị, tap, swipe, gõ, chụp màn hình, đọc cây view).
Vẫn giữ nguyên luật cũ: không chạy hai lượt song song trên cùng một máy, và mọi
thao tác phải có timeout.

## 6. Nếu fail thì đọc ở đâu

```bash
adb logcat -d | grep -iE "Capacitor/Console|AndroidRuntime" | tail -30
node tools/android/media_probe.mjs --port 9333   # state cuối cùng trang gửi cho shell
```

- Không có `window.PytbMedia` → `MainActivity.onStart` chưa chạy
  (`bridge.getWebView()` null) hoặc app đang chạy bản APK cũ.
- `--android-insets` rỗng → chưa có listener inset / chưa `requestApplyInsets`.
- Nút tai nghe không ăn nhưng trong app bấm được → session native chưa active
  (`setState` không được gọi: kiểm `installAndroidBridge` đã chạy trong `boot()`).
