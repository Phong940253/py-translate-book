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

## 2. APK bằng Capacitor (frontend đóng gói trong app)

Việc phải làm:

```bash
npm i -D @capacitor/cli && npm i @capacitor/core @capacitor/android
cd frontend && npm run build
npx cap add android && npx cap sync
npx cap open android          # hoặc: cd android && ./gradlew assembleDebug
```

- `capacitor.config.ts`: `server.androidScheme = "https"` để origin là
  `https://localhost` (secure context → service worker chạy được), và
  `android.allowMixedContent = true` để WebView gọi API `http://<lan-ip>:5000`
  (hoặc dùng HTTPS cho server như mục 1 thì không cần nới).
- Cần **Android SDK** (~1,5 GB: `sdkmanager "platform-tools" "platforms;android-35"
  "build-tools;35.0.0"`) + Gradle (wrapper tự tải) + JDK 17+ (máy này có JDK 21).
  Hiện máy **chưa** có SDK — `ANDROID_HOME` trỏ vào thư mục không tồn tại.
- Cần thêm pipeline vào repo (build apk, version, ký debug) — chi phí bảo trì
  thật, và mỗi lần đổi UI phải build lại app mới có bản mới.

**Ưu điểm**: icon/app riêng, asset nằm sẵn trong app nên shell mở được dù chưa
vào mạng lần nào; không phải cài CA.

**Nhược điểm**: 1,5 GB toolchain + Gradle lần đầu rất chậm; mixed-content phải
nới hoặc vẫn cần HTTPS; hai đường phát hành (web + app) phải giữ khớp; WebView
trên máy tàu không cập nhật Chrome có thể thiếu API (đã gặp: `AudioLines`,
`structuredClone`).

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
| **Capacitor APK** | SDK 1,5 GB, Gradle, mixed-content | Có | Vừa–lớn | build lại mỗi lần đổi UI |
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
