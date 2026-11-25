# Bản release của app Android

APK để dùng thật (không phải bản debug). Bản đầu tiên: **1.0**, ký bằng khoá
riêng, cài được lên điện thoại và cập nhật được về sau.

## Đường dẫn

```
frontend/android/app/build/outputs/apk/release/app-release.apk
```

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
adb install -r frontend/android/app/build/outputs/apk/release/app-release.apk
# đổi từ bản debug sang release thì phải gỡ trước (khác chữ ký):
adb uninstall com.pytb.reader && adb install frontend/android/app/build/outputs/apk/release/app-release.apk
```

Trên điện thoại: copy APK sang máy, mở bằng trình quản lý file, cho phép "Cài từ
nguồn không xác định" một lần.

## Sau khi cài

1. Mở app → **Cài đặt → Máy chủ**: mặc định là `http://192.168.1.96:5000`
   (máy chủ ở nhà). Đổi nếu router cấp IP khác.
2. **Server phải chạy code hiện tại.** Bản cũ trả 403 cho `POST /api/tts/stream`
   (đọc aloud im tiếng) — khởi động lại server sau khi cập nhật.
3. Kiểm nhanh đọc aloud + nhạc nền bằng `tools/android/media_probe.mjs`
   (xem `docs/android-media-tests.md`).

## Đã kiểm trên bản release (emulator, Android 15)

- Mở chương: 106 đoạn, tiêu đề đúng.
- Đọc aloud: bấm thật → phát (readyState 4), tạm dừng/tiếp tục đúng đoạn.
- Nhạc nền: bấm thật → phát; nút tai nghe (`85`) dừng/phát tiếp.
- Màn hình khoá biết đang phát gì (`PytbMedia.setState`).
- Nhấn giữ một đoạn → hiện thanh "Đọc từ đây".
- Chỉ **một** thanh tiến trình ở mobile (dưới tên chương).
