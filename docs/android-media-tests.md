# Test đọc aloud, nhạc nền và nút tai nghe trên Android

Tài liệu này là danh sách **case kiểm được** cho ba thứ hay bị coi là "hỏng trên
Android": đọc aloud (TTS), nhạc nền (BGM), và nút bấm trên tai nghe / trên thông
báo. Mỗi case ghi rõ cách làm, cách đo và kết quả mong đợi — để lần sau ai sửa
phần audio cũng biết mình vừa làm hỏng cái gì.

## 0. Vì sao ba thứ này khác trên Android

Đo trên WebView của app (emulator Pixel 6, Android 15), không phải suy đoán:

| Thứ | Trên Chrome desktop | Trong WebView của app |
|---|---|---|
| `navigator.mediaSession` | có | **`undefined`** — WebView không có Media Session API |
| Nút tai nghe (play/pause/next) | Chrome chuyển vào `mediaSession` action handler | **không tới trang**, vì app không có session nào để Android gửi tới |
| `env(safe-area-inset-bottom)` | đúng inset | **luôn 0** — thanh tab/thanh đọc nằm dưới thanh điều hướng hệ thống |
| `new Audio().play()` từ JS | bị chặn nếu không có user gesture | cũng bị chặn; chỉ chạm thật mới tính là gesture |

Vì vậy app có một cầu nối native (`MainActivity` + `lib/androidBridge.mjs`):

- `MediaSessionCompat` của app giữ metadata (`PytbMedia.setState(json)` do trang
  gọi) và nhận nút tai nghe, rồi gọi `window.__pytbMediaKey(action)`.
- Inset thật của cửa sổ được đo và ghi thành `--safe-top` / `--safe-bottom`.

Nếu một case dưới đây fail, kiểm hai thứ trước: `window.PytbMedia` có tồn tại
không, và `--android-insets` có khác rỗng không (xem §4).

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

## 5. Kiểm nhanh bằng script (phần tự động được)

```bash
node tools/android/media_probe.mjs \
  --base http://10.0.2.2:5066 \
  --book "F:\learning\py-translate-book\var\books\都重生了谁谈恋爱啊.epub.translated.epub" \
  --chapter 340
```

Script in `PASS/FAIL/SKIP` cho từng case và exit 1 nếu có FAIL. Hiện nó tự kiểm
được: cầu nối native có mặt (`window.PytbMedia`), inset hệ thống đã đo
(`--android-insets`), chương mở được trong iframe, và nó **cố** bấm nút đọc bằng
một lần chạm thật (`adb shell input tap`) rồi đo `currentTime` của phần tử audio.

Giới hạn đã biết (đừng mất thời gian đoán lại):

- **Không có `navigator.mediaSession`** trong WebView, nên đừng chờ metadata qua
  đường đó — dùng `PytbMedia.setState` (script đọc hộ).
- **`node.click()` từ DevTools không phải user gesture**: audio sẽ không phát.
  Vì thế script dùng `adb shell input tap` cho nút play.
- Phần tử audio của reader do `new Audio()` tạo (không nằm trong DOM), nên script
  ghi lại constructor để đo; nhạc nền thì nằm trong DOM (`<audio>`), script đọc cả hai.
- Case 7/11–18 (khoá máy, nút tai nghe) nên **làm tay** theo bảng trên: WebView
  bị đóng băng khi tắt màn hình nên `Runtime.evaluate` treo — script có deadline
  12 s cho mỗi lần gọi.
- **Khi một case treo, đừng chạy lại cả script không giới hạn**: mọi lệnh `adb`
  và `Runtime.evaluate` đều có timeout, và script tự `SKIP` các case phụ thuộc.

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
