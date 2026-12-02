# Bản release của app Android

APK để dùng thật (không phải bản debug). Bản đầu tiên: **1.0**, ký bằng khoá
riêng, cài được lên điện thoại và cập nhật được về sau.

## Đường dẫn

```
frontend/android/app/build/outputs/apk/release/py-translate-book-1.0.apk
```

**Sau mỗi lần build, APK tự được copy sang `F:/Dropbox`** (`doLast` của
`assembleRelease` trong `app/build.gradle`) — đó là chỗ lấy file để cài lên điện
thoại, không cần copy tay. `assembleRelease` luôn chạy nên lần build nào cũng
copy; dùng `doLast` (không phải `finalizedBy`) để một build **thất bại** không
copy APK cũ sang Dropbox. Bản cũ không bị xoá, nên lùi phiên bản được; đổi thư
mục bằng `./gradlew assembleRelease -PapkDropboxDir=...`.

Tên file do gradle sinh (`applicationVariants.all` → `py-translate-book-<versionName>.apk`),
nên hai bản khác phiên bản không ghi đè nhau trong thư mục Download. Đổi phiên bản:
`versionName` trong `frontend/android/app/build.gradle`.

## Build lại

```bash
source /f/android/env.sh
cd frontend
npx vite build                 # bundle React → webui/static/app
npx cap sync android           # chép sang android/app/src/main/assets/public
cd android
./gradlew.bat assembleRelease --no-daemon
```

Bản release **nhỏ hơn debug** (5,6 MB so với 9,9 MB) vì không kèm dev server của
Capacitor; hành vi giống hệt.

## Tên hiển thị và icon

Tên dưới icon là **Truyện Dịch** — hai chỗ phải cùng một giá trị:
`res/values/strings.xml` (`app_name`, `title_activity_main`, dùng cho icon và
danh sách app đang mở) và `frontend/capacitor.config.json` (`appName`). Đổi tên
thì sửa cả hai rồi build lại; `npx cap sync` không ghi đè `strings.xml`.

Icon sinh từ **một** ảnh gốc 1024×1024 (`images/app-icon-*.jpg`, nền phẳng, một
glyph ở giữa) bằng script, không sửa tay từng file:

```bash
$PY tools/android/build_icons.py images/app-icon-book-translate-eac03e.jpg
```

Script ghi, cho từng mật độ (mdpi 48 → xxxhdpi 192):

| File | Dùng cho |
|---|---|
| `mipmap-*/ic_launcher.png` | launcher cũ (API < 26) và vài launcher không dùng adaptive |
| `mipmap-*/ic_launcher_round.png` | launcher xin icon tròn |
| `mipmap-*/ic_launcher_foreground.png` | lớp trước của adaptive icon (108 dp, glyph trong safe zone ~68 %) |
| `drawable*/splash.png` (11 file) | splash Capacitor, glyph 30 % cạnh ngắn, quantize 64 màu |
| `values/ic_launcher_background.xml` | màu nền lấy **đúng** từ viền ảnh gốc |

Vì sao lấy màu nền từ ảnh gốc thay vì hằng số: adaptive icon bị launcher cắt
theo hình (tròn, squircle, giọt nước). Lớp foreground được đệm bằng chính màu nền
của ảnh, nên chỗ bị cắt luôn cùng một màu — không có viền/vệt lạ. Đổi ảnh gốc thì
chạy lại script, đừng chỉ thay `ic_launcher.png`.

Kiểm nhanh sau khi build:

```bash
/f/android/sdk/build-tools/35.0.0/aapt2.exe dump badging     frontend/android/app/build/outputs/apk/release/py-translate-book-<ver>.apk   | grep -E "^package|application-label:"
```

## Ký

- Khoá: `frontend/android/keystore/pytb-release.jks`
- Mật khẩu + alias: `frontend/android/keystore.properties`
- Cả hai **đã git-ignore**; `app/build.gradle` đọc file properties nếu có, không có
  thì build ra APK chưa ký (vẫn `assembleRelease` được, chỉ không cài lên máy đã
  cài bản trước).

**Phải giữ khoá này.** Android từ chối cập nhật nếu chữ ký khác: mất khoá thì
lần sau chỉ cài được bằng cách gỡ app (mất luôn sách đã tải offline). Sao lưu
`pytb-release.jks` + `keystore.properties` ra ngoài repo (USB, password manager).

Kiểm chữ ký:

```bash
/f/android/sdk/build-tools/<ver>/apksigner.bat verify --print-certs \
  frontend/android/app/build/outputs/apk/release/app-release.apk
```

## Cài

```bash
APK=frontend/android/app/build/outputs/apk/release/py-translate-book-1.12.apk
adb install -r "$APK"
# đổi từ bản debug sang release thì phải gỡ trước (khác chữ ký):
adb uninstall com.pytb.reader && adb install "$APK"
```

> `assembleRelease` không chỉ tạo file: `doLast` copy APK sang `F:/Dropbox` **và**
> chạy `tools/android/release_manifest.py` để đặt APK + `release.json` vào
> `var/app/`, chỗ `webui/api/app_update.py` phục vụ cho tính năng tự cập nhật
> (`docs/android-auto-update.md`). Python mặc định lấy từ `PYTB_PYTHON` hoặc
> `-PpythonExe=<đường dẫn>` (máy này là conda env, `python` trên PATH không chắc
> đúng bản); không tìm thấy Python thì chỉ **warn**, build vẫn xanh — khi đó APK
> vào Dropbox nhưng app chưa thấy bản mới. `-PapkSkipPublish` để bỏ hẳn bước này.

Bản mới nhất: **1.17** (`versionCode 18`) — đọc to **không tự dừng sau vài
chương**: queue 2 chương trao lúc `play()` cạn là service `stopSelf()`, và trang
(người theo giọng đọc chứ không sở hữu phiên) không nạp thêm. Thêm
`ACTION_QUEUE`/`PytbAudio.queue` + `nativeExtendQueue(queueAfter(...))` mỗi lần
adopt. Chi tiết: `docs/read-aloud-background.md` §7j.

Bản trước: **1.16** (`versionCode 17`, 6.108.399 byte) — thêm **highlight câu**
khi trang theo giọng đọc sang chương mới (1.15 chỉ vẽ band đoạn):
`itemProgress` + `partAt` trên `parts` của manifest rồi `highlightSentence`, đúng
như đường `playBundle`. Đo trên emulator: `sentence marks: 8/8`, câu cuối
`"mong mọi người ủng hộ thật nhiều,"`.

Bản trước: **1.15** (`versionCode 16`, 6.107.733 byte) — đọc to sang chương
mới thì **trang đi theo giọng đọc mà không dừng nó**: `audio/useServiceAdopt.ts`
chỉ tô lại chữ/thẻ/highlight theo `nativeState().position` (bản 1.14 dừng phiên
rồi phát lại ⇒ trên máy thật mất tiếng sau ~1 s). Đo trên emulator với đúng bản
này: trang sang `n=674`, highlight chạy theo, playhead 1,3 → 9,3 s, một player.
Chi tiết: `docs/read-aloud-background.md` §7h.

Bản trước: **1.13** (`versionCode 14`) — sửa lỗi **chồng tiếng khi bấm
"Đoạn sau"/"Đoạn trước" liên tục** (ca nặng hơn 1.12, đo được 4 `MediaPlayer`
cùng started): danh sách `LIVE` **static** trong `PlaybackService` để `prepare()`
tắt hết player khác trước khi `start()`, `startForegroundCompat()` chạy **trước
mọi action** (trước đó tải chương lâu quá 5 s ⇒ `ForegroundServiceDidNotStart-
InTimeException` giết cả app), và `playBlob` gọi `nativeStop()` trước khi phát
bằng thẻ của trang. Số đo: 6.102.824 byte; probe "1 player started" ở mọi điểm
đo (trước: 2 rồi 4). Chi tiết: `docs/read-aloud-background.md` §7f.

Bản trước: **1.12** (`versionCode 13`, 6.102.158 byte) — một engine phát tại một
thời điểm (`audio/playEngine.mjs`) + `sessionToken`.

### Toàn màn hình (1.5)

Trình duyệt desktop ẩn status bar là xong. Trên app thì **ẩn thanh ≠ trả lại
chỗ**: `WindowInsetsController.hide(systemBars())` (nhất là với
`BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE`) làm biểu tượng biến mất nhưng cửa sổ
vẫn `fitsSystemWindows`, nên dải trên vẫn bị chừa — và framework **vẫn báo**
inset trên dù thanh đã ẩn (`dumpsys` cho `visible=false` mà `top=128`). Vì thế
`MainActivity.enableFullscreen(true)` làm thêm hai việc:

1. `WindowCompat.setDecorFitsSystemWindows(window, false)` (và
   `decor.setFitsSystemWindows(false)`) — đây mới là thứ *trả lại* không gian;
   thoát thì bật lại `true`.
2. `pushInsets(0, 0)` và listener inset bỏ qua mọi dispatch khi đang fullscreen —
   nếu không, thanh đọc dưới đáy vẫn né một thanh điều hướng không còn ở đó.

Đo bằng `node tools/android/fullscreen_probe.mjs` (máy phải đang mở một chương):
nó đọc `--safe-top/--safe-bottom`, `innerHeight` và
`window.__pytbFullscreen = "on,fits,webviewPx,displayPx"` (do
`publishFullscreenFacts` công bố) trước/sau khi bấm nút, rồi trả app về như cũ.
Kỳ vọng: `safeTop 0px / safeBottom 0px / fits=0 / webviewPx == displayPx`; thoát
ra thì về `49px / 24px / fits=1`. Trên emulator API 35 cửa sổ vốn đã
edge-to-edge nên **trước bản vá cũng không thấy dải** — số `fits` mới là thứ
phân biệt, và máy Android cũ hơn (nơi thanh thật sự bị chừa) mới thấy khác biệt
bằng mắt.

Trên điện thoại: copy APK sang máy, mở bằng trình quản lý file, cho phép "Cài từ
nguồn không xác định" một lần.

## Sau khi cài

1. Mở app → **Cài đặt → Máy chủ**: mặc định là `http://192.168.1.96:5000`
   (máy chủ ở nhà). Đổi nếu router cấp IP khác.
2. **Server phải chạy code hiện tại.** Bản cũ trả 403 cho `POST /api/tts/stream`
   (đọc aloud im tiếng) — khởi động lại server sau khi cập nhật.
3. Kiểm nhanh đọc aloud + nhạc nền bằng `tools/android/media_probe.mjs`
   (xem `docs/android-media-tests.md`).
4. **Audio offline cần server đã restart**: bản server cũ trả 404 cho
   `/api/tts/offline/*`, nên panel hiện "Chưa lấy được dung lượng." và không có
   nút tải. Sau khi restart: mở đọc aloud → mục **Audio offline** → "Tải cả
   sách" (hoặc chọn khoảng chương) → tắt Wi-Fi và bấm "Đọc chương" để kiểm
   offline thật.

## Đã kiểm trên bản release (emulator, Android 15)

- Mở chương: 106 đoạn, tiêu đề đúng.
- Đọc aloud: bấm thật → phát (readyState 4), tạm dừng/tiếp tục đúng đoạn.
- Nhạc nền: bấm thật → phát; nút tai nghe (`85`) dừng/phát tiếp.
- Màn hình khoá biết đang phát gì (`PytbMedia.setState`).
- Nhấn giữ một đoạn → hiện thanh "Đọc từ đây".
- Chỉ **một** thanh tiến trình ở mobile (dưới tên chương).

## Giữ dữ liệu khi gỡ app

`AndroidManifest.xml` có `android:hasFragileUserData="true"` (và `allowBackup="true"`).
Từ Android 10, hộp thoại gỡ cài đặt hiện thêm ô **"Keep app data"**: tick vào thì
sách đã tải offline, ghim, ghi chú, cài đặt máy chủ vẫn còn khi cài lại. Không tick
(hoặc máy Android cũ hơn) thì bị xoá như mọi app khác — dữ liệu nằm trong thư mục
riêng của app, không có chỗ nào khác để lấy lại.

Lưu ý: đây là bảo vệ **khi gỡ**, không phải sao lưu. Đổi máy thì phải tải lại sách.

## Toàn màn hình

`document.documentElement.requestFullscreen()` **không tồn tại** trong WebView của
Android — nút toàn màn hình trước đây không làm gì. Nay `ReaderPage` gọi
`applyFullscreen()` (`lib/androidBridge.mjs`): có `PytbMedia.setFullscreen` thì nhờ
native ẩn thanh trạng thái + thanh điều hướng (`WindowInsetsControllerCompat`), không
có thì dùng Fullscreen API của trình duyệt. Ẩn thanh xong native đẩy lại insets
(`--safe-bottom` 24 px → 0 px), nên thanh dưới không để lại khoảng trống.

Đã đo trên emulator: `--safe-bottom` `24px → 0px → 24px` khi bật/tắt, thao tác qua
đúng cầu `PytbMedia.setFullscreen("1"|"0")`.
