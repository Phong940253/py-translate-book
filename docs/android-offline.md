# Đọc offline trên Android: các phương án build frontend

Mục tiêu: ngồi trên xe/không có Wi-Fi vẫn mở được app và đọc sách đã tải.

## 0. Vì sao `http://<IP-LAN>:5000` **không** đọc offline được

Toàn bộ phần offline nằm ở service worker (`frontend/public/sw.js` → phục vụ tại
`/sw.js`). Trình duyệt chỉ cho service worker chạy trên **secure origin**:
`https://…` hoặc `http://localhost`. Điện thoại mở `http://192.168.1.96:5000`
là *không bảo mật* → **không có worker** → không precache shell, không cache
chương, nút "Tải về offline" trong thư viện không để được gì. Trang vẫn chạy khi
có mạng, nhưng mất mạng là trắng hoặc lỗi JSON 503.

Vì thế "build frontend lên Android" thực chất là **làm sao cho origin thành
HTTPS** (hoặc nhét asset vào một app có origin an toàn), rồi mới tính tới APK.

## 1. HTTPS trên LAN + cài PWA (không cần APK) — đã làm trong repo

```bash
# 1. tạo CA + chứng chỉ cho mọi địa chỉ LAN của máy này (chạy lại khi IP đổi)
python tools/qa/make_lan_cert.py --force

# 2. chạy server với TLS (mặc định vẫn là http, đây là opt-in)
WEBUI_TLS=1 python -m webui.app
```

Trên điện thoại:

1. Chép `var/tls/lan-ca.crt` sang máy, cài **một lần**: Settings → Security →
   Encryption & credentials → Install a certificate → **CA certificate**
   (Android 14 giấu mục này dưới "Install certificate").
2. Mở `https://<lan-ip>:5000` bằng Chrome → menu → **Add to Home screen**.
3. Vào Thư viện → nút **Tải về offline** cho từng sách muốn đọc.
4. Bật chế độ máy bay, mở app từ icon → đọc được.

**Ưu điểm**

- Không cần Android SDK/Gradle/APK; mọi thứ đã có: `sw.js` cache shell + font +
  sách (`pytb-v2-offline`) + audio đã nghe (`pytb-tts-v1`), có test canh
  (`frontend/tests/swOffline.test.mjs`).
- Cập nhật chỉ là reload trang; không có bước phát hành app.
- Chạy trên mọi điện thoại, kể cả iPhone (Safari: Add to Home Screen).

**Nhược điểm**

- Phải tin cậy CA một lần trên điện thoại; Android 14 hơi khó tìm mục cài.
- IP LAN đổi (đổi Wi-Fi, DHCP cấp lại) → chạy lại `make_lan_cert.py --force`;
  nên đặt IP tĩnh cho PC trong router.
- Sách **mới** vẫn cần PC bật + cùng mạng để tải; đọc offline thì không cần.
- Những gì **không** offline được: tra cứu AI, dịch chương mới, TTS chương chưa
  render (chỉ nghe lại được audio đã nghe một lần).

## 2. APK bằng Capacitor — **đã dựng được trong repo này**

APK debug đã build thật trên máy (7,4 MB, `frontend/android/app/build/outputs/apk/debug/app-debug.apk`).
Đường đi cụ thể, kèm ba cái bẫy đã mất thời gian:

### 2a. Toolchain nằm trên ổ F (ổ C chỉ còn ~7 GB)

```bash
/f/android/env.sh      # source file này ở MỌI shell build apk
```

File đó đặt `ANDROID_HOME=/f/android/sdk` (593 MB), `GRADLE_USER_HOME=/f/android/gradle`
(866 MB sau lần build đầu), `ANDROID_USER_HOME`, và `TMP*` → `/f/android/tmp`.
Cài SDK:

```bash
source /f/android/env.sh
yes | sdkmanager.bat --licenses
sdkmanager.bat "platform-tools" "platforms;android-35" "build-tools;35.0.0"
```

Bẫy: **`JAVA_HOME` của máy là JDK 19** → Gradle báo `error: invalid source release: 21`
(vì Capacitor 7 build với Java 21). `env.sh` ghim `JAVA_HOME=/c/Program Files/Java/jdk-21.0.10`.

### 2b. Cấu hình app

`frontend/capacitor.config.json` (JSON, **không** phải `.ts` — xem bẫy bên dưới):

```json
{ "appId": "com.pytb.reader", "appName": "py-translate-book",
  "webDir": "../webui/static/app",
  "server": { "androidScheme": "https" },
  "android": { "allowMixedContent": true } }
```

- `webDir` phải trỏ `../webui/static/app` vì `vite.config.ts` ghi build vào
  `webui/static/app` (không phải `dist`); để mặc định thì `cap sync` báo
  `Could not find the web assets directory: .\dist`.
- `androidScheme: "https"` ⇒ origin `https://localhost` (secure context, service
  worker chạy) — nếu để `http` thì `sw.js` không đăng ký được, mất offline.
- `allowMixedContent: true` vì API LAN là `http://<ip>:5000`.

Bẫy: `capacitor.config.ts` làm CLI chết `TypeError: Cannot read properties of
undefined (reading 'CommonJS')` — loader TS của Capacitor 7 không hợp với
TypeScript 7 (repo này dùng `typescript ^7.0.2`). Dùng file JSON là xong.

### 2c. Server ở đâu — cấu hình lúc chạy, không nhúng vào bundle

App đóng gói asset nên *cùng origin* không còn nghĩa gì: mọi request sẽ gọi vào
chính điện thoại. Vì thế:

- `frontend/src/lib/apiBase.mjs` (`apiBase`, `apiUrl`, `saveApiBase`) là **nơi duy
  nhất** ghép base URL; `lib/api/http.ts`, `lib/api/tts.ts`, `lib/offline.ts`,
  `lib/offlineUrls.mjs` và `EventSource` ở `JobPage` đều đi qua `apiUrl()`.
  Không cấu hình ⇒ trả về path y như cũ, nên **bản web không đổi hành vi**.
- Người dùng nhập địa chỉ ở **Cài đặt → Máy chủ** (`features/settings/ServerCard.tsx`),
  lưu trong `localStorage["pytb.apiBase"]`; lần mở đầu tiên trong app,
  `ServerGate` đưa thẳng tới Cài đặt thay vì một trang toàn request hỏng.
- `webui/cors.py` trả `Access-Control-Allow-Origin` **chỉ** cho
  `https://localhost` và `capacitor://localhost`, và trả lời preflight `OPTIONS`
  204 *trước* `guards` (preflight không mang phiên nào nên nếu để guards xử lý sẽ
  bị 403). Không đổi gì cho bản web (test `tests/test_webui_cors.py`).
- Đừng nhúng `VITE_SERVER_URL` vào build chung: `webui/static/app` cũng là bản
  web, nhúng IP LAN vào đó thì trình duyệt trên máy cũng gọi IP thay vì cùng origin.

### 2d. Build

```bash
source /f/android/env.sh
cd frontend
npx vite build                 # → ../webui/static/app
npx cap sync android           # copy asset vào android/app/src/main/assets/public
cd android && ./gradlew.bat assembleDebug
# → app/build/outputs/apk/debug/app-debug.apk   (đo: 7,4 MB, lần đầu ~2 phút,
#    sau đó 42 s; gradle cache ở /f/android/gradle)
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

Lần đầu mở app: nhập `192.168.1.x:5000` ở Cài đặt → Máy chủ → thư viện hiện ra.
Muốn đọc offline thì vẫn phải bấm "Tải về offline" cho từng sách (asset đóng gói
trong app chỉ là *shell*, sách và audio nằm ở cache của WebView).

### 2e. Ba chỗ app Android khác bản web — đã sửa trong code

1. **Cleartext.** Android 9+ chặn `http://` (`net::ERR_CLEARTEXT_NOT_PERMITTED`),
   và `allowMixedContent` **không** cứu được: nó chỉ nói về mixed content, còn
   cleartext là chính sách của manifest. Phải thêm
   `android:usesCleartextTraffic="true"` vào `<application>` của
   `android/app/src/main/AndroidManifest.xml` (đã làm; file manifest giờ được
   commit chứ không còn sinh lại mỗi lần `cap add`).
2. **CORS.** WebView gửi `Origin: https://localhost`, nên `webui/cors.py` phải trả
   header cho origin đó (và 204 cho preflight **trước** guards).
3. **Iframe khác origin thì không đụng được.** Đây là chỗ tốn thời gian nhất:
   reader đọc `iframe.contentDocument`/`contentWindow` để lưu vị trí cuộn, bắt
   phím, lấy vùng bôi đen, tô highlight, đổi theme — khác origin là
   `DOMException: Blocked a frame ... from accessing a cross-origin frame`, cả
   trang reader trắng. Vì thế chương **không còn được `src=` thẳng** vào URL của
   server: `lib/readerDoc.mjs` fetch tài liệu (URL tuyệt đối, CORS cho phép) rồi
   render bằng `srcdoc` — frame `about:srcdoc` **cùng origin với trang**, nên mọi
   thứ chạm được như cũ; `<base href="<server>/">` lo cho CSS/ảnh/font của chương.
   Offline vẫn đọc được vì `loadDocHtml` fallback sang `caches.match(url)` (URL mà
   "Tải về offline" đã lưu chính là URL tuyệt đối đó).
   Đã thử đường khác trước đó — để service worker forward `/api/*` sang server:
   **không dùng được**, worker không fetch được `http://` từ origin `https://`
   (`sw fetch failed: Failed to fetch`), còn page thì fetch được (WebView cho
   phép). Đừng quay lại hướng đó trừ khi API chuyển sang HTTPS.

4. **Offline cần thêm một fallback nữa cho API.** Trên web, service worker
   trả lời `/api/*` khi mất mạng; trong app API là **host khác** nên worker
   không chen vào được (`fetch` cross-origin không đi qua worker), và mọi lệnh
   gọi API trong trang sẽ `Failed to fetch`. Vì vậy `lib/api/http.ts` (và
   `getChapterAudioMeta`) bắt lỗi mạng rồi đọc **bản đã tải**:
   `cachedJson(url)` trong `lib/offlineFallback.mjs` — Cache API lưu đúng URL mà
   `apiUrl()` sinh ra, nên tra cùng chuỗi là ra bản offline. Đây là chỗ ăn tiền:
   thiếu nó thì sách đã "Tải về offline" vẫn mở ra trang lỗi.

### 2f. Emulator (kiểm không cần điện thoại)

```bash
source /f/android/env.sh
sdkmanager.bat "emulator" "system-images;android-35;google_apis;x86_64"
echo no | avdmanager.bat create avd -n pytb -k "system-images;android-35;google_apis;x86_64" -d pixel_6
/f/android/sdk/emulator/emulator.exe -avd pytb -no-window -no-audio -no-boot-anim     -gpu swiftshader_indirect -camera-back none -camera-front none &
adb install -r app/build/outputs/apk/debug/app-debug.apk
adb shell am start -n com.pytb.reader/.MainActivity
```

Bỏ `-no-window` để thấy màn hình (thêm `-no-snapshot-save` cho lần boot sạch).
AVD nằm ở `/f/android/avd` (`ANDROID_AVD_HOME`), boot lạnh ~37 s trên WHPX
(`HypervisorPresent: True`; `VirtualizationFirmwareEnabled: False` chỉ là hệ quả
của Hyper-V đang bật, không phải lỗi).

Bên trong emulator, server của máy là **`10.0.2.2`** (không phải `127.0.0.1`, cũng
không phải IP LAN). Kiểm app mà không cần nhìn màn hình: bật DevTools của WebView
rồi nói chuyện CDP (Node ≥ 22 có `WebSocket` sẵn):

```bash
adb forward tcp:9333 localabstract:webview_devtools_remote_<pid từ /proc/net/unix>
curl -s http://127.0.0.1:9333/json      # page + service_worker target
```
`Runtime.evaluate` trong target `page` đọc được `location.href`, `localStorage`,
`iframe.contentDocument`; target `service_worker` là chỗ chứng minh "worker có
fetch được server hay không".

5. **Địa chỉ máy chủ mặc định nằm trong bundle app.** Máy này đã có IP tĩnh
   (`192.168.1.96`, server ở cổng 5000) nên `apiBase.mjs` xuất
   `NATIVE_DEFAULT_BASE = "http://192.168.1.96:5000"`; cài mới là app vào thẳng
   thư viện, **không** còn màn "chọn máy chủ" (`ServerGate` thành lưới an toàn,
   không chạy). Địa chỉ lưu trong Settings vẫn thắng, nút "Mặc định" xoá địa chỉ
   đã lưu và quay về giá trị này. Mặc định **chỉ áp dụng trong app**
   (`isNative()`), bản web vẫn same-origin — nếu bake vào cả bundle web thì một
   laptop mở bản LAN sẽ đi vòng qua IP này. Test: `frontend/tests/api-base.test.mjs`
   ("the app shell falls back to the home server").

6. **Phải có *đường vào* khi không có mạng.** Bản đầu tiên chỉ có cache: lưới
   thư viện gọi `/api/library/items?…` (URL có query, **không** nằm trong bản
   tải về — downloader chỉ lưu `/api/library` cũ) nên mất mạng là lưới **rỗng**,
   còn hộp "Bản ngoại tuyến" chỉ có nút Xoá. Người dùng thấy đúng như vậy:
   "tải xong tắt wifi thì không thấy chỗ để đọc". Nay: khi query lỗi, thư viện
   hiện **kệ sách đã tải** (`data-testid="offline-shelf"`, mỗi thẻ có nút Đọc →
   `readerHrefFor(path)`), và mỗi dòng trong hộp ngoại tuyến cũng có nút Đọc.
   Không lưu URL danh sách vào cache: query/filter/trang đổi thì khoá đổi theo.
   Test: `frontend/tests/library-offline-shelf.e2e.mjs` (2).

**Đã kiểm offline thật trong emulator**: bật máy bay (`adb shell svc wifi disable;
svc data disable`, `ping 10.0.2.2` → *Network is unreachable*), tắt hẳn server, rồi
mở lại app → thư viện hiện kệ "Đọc sách đã tải" (2 sách), bấm **Đọc** ở thẻ thì
reader mở chương đang đọc dở (89/89) với **82 đoạn** trong frame `srcdoc`; hộp
"Bản ngoại tuyến" cũng có nút Đọc cho từng sách. Cache sau một lần tải sách 768 chương:
`pytb-v2-offline` **1 542 entry**, `pytb-app-v2` 123.

**Trạng thái**: APK build + cài + chạy trong emulator; đã kiểm bằng CDP: app vào
`/settings` lần đầu (`ServerGate`), lưu `http://10.0.2.2:5062`, thư viện gọi API
thật, reader mở chương 342 với **81 đoạn** trong frame `about:srcdoc` và
`contentDocument` truy cập được (`scrollHeight` 13 509). Chưa thử trên điện thoại
thật.

## 3. TWA/Bubblewrap (bọc PWA thành APK)

`npx @bubblewrap/cli init --manifest https://<host>/manifest.webmanifest` rồi build.
Cần **HTTPS** (mục 1) **và** `/.well-known/assetlinks.json` trên server, cộng SDK
Android.

**Ưu điểm**: gần như không sửa code, APK mở bằng Chrome thật (engine cập nhật).

**Nhược điểm**: chỉ thêm cái icon; vẫn phụ thuộc chứng chỉ HTTPS y như mục 1; phải
sinh `assetlinks.json` theo keystore và giữ khớp khi ký lại. Không giải quyết vấn
đề nào mà mục 1 chưa giải quyết.

## 4. Tauri v2 mobile / React Native

Viết lại lớp đọc (iframe chương, `@font-face`, service worker đều không dùng
được nguyên trạng), cần Rust/NDK hoặc RN toolchain. Chỉ hợp lý nếu muốn bỏ hẳn
server Python — không phải mục tiêu hiện tại.

## So sánh

| | Cần gì | Offline thật | Công sức | Bảo trì |
|---|---|---|---|---|
| **PWA + HTTPS LAN** | cert LAN, cài CA 1 lần | Có (sách đã tải, audio đã nghe) | ~0 (đã làm) | reload là xong |
| **Capacitor APK** | SDK 1,5 GB trên F:, Gradle, mixed-content | Có | Vừa (đã dựng sẵn) | build lại mỗi lần đổi UI |
| **TWA APK** | HTTPS + assetlinks + SDK | Có | Vừa | ký/assetlinks |
| **Tauri/RN** | Rust/NDK hoặc RN | Có | Rất lớn | viết lại UI |

Khuyến nghị: **mục 1** — nó dùng đúng phần offline đã có và test sẵn, và không
khoá đường sang APK về sau (Capacitor/TWA đều cần HTTPS cho API/assetlinks).

## Kiểm sau khi làm

```bash
# server phục vụ HTTPS và chứng chỉ khớp CA (điện thoại sẽ tin sau khi cài CA)
curl -s --cacert var/tls/lan-ca.crt -o /dev/null -w '%{http_code}\n' https://<lan-ip>:5000/health
curl -sk -o /dev/null -w '%{http_code} %{content_type}\n' https://<lan-ip>:5000/sw.js
```

Trên điện thoại: airplane mode → mở app → mở một sách đã "Tải về offline" →
phải hiện chữ (và giữ đúng font đã chọn, vì `/fonts/` nằm trong precache).
