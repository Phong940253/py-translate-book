# Cập nhật app trong ứng dụng (auto update) — kế hoạch

> Mục tiêu: bấm "Cập nhật" trong app là xong, giống MoMo — không phải cắm cáp,
> không phải mở Dropbox, không phải `adb install`, dữ liệu (sách, cache TTS, vị
> trí đọc) giữ nguyên.
>
> Trạng thái: **T1 + T2 xong** (server, tools, bridge native — đã cập nhật thật
> trên emulator). T3 (sheet trong UI) + T5 (tài liệu) còn lại.

---

## 0. TL;DR — cái gì làm được, cái gì không

| Câu hỏi | Trả lời | Vì sao |
|---|---|---|
| Tự cài **không một lần bấm nào** (như Play Store)? | **Không** | Android chỉ cho app có quyền hệ thống (`UPDATE_PACKAGES_WITHOUT_USER_ACTION`, `signature\|privileged`) cài im lặng. App sideload thì hệ thống **luôn** hiện một màn hình xác nhận "Cài đặt". |
| Bấm 1 lần trong app rồi hệ thống cài? | **Được** | `PackageInstaller` session + `REQUEST_INSTALL_PACKAGES`. Đây đúng là cách MoMo/Shopee… cập nhật bản sideload. |
| Phải bật "Cài từ nguồn không xác định"? | **Chỉ lần đầu** | Quyền gắn theo *app*, không theo file. `canRequestPackageInstalls()` → mở `ACTION_MANAGE_UNKNOWN_APP_SOURCES`. |
| Có phải làm lại từ đầu mỗi lần sửa giao diện? | **Phải** (hiện tại) | UI **nằm trong APK** (`webDir = ../webui/static/app`, app nạp `https://localhost`), server chỉ trả JSON. Xem §2 — đây là lý do chính khiến auto update có giá trị. |
| Mất dữ liệu khi cập nhật? | **Không** | Cùng `applicationId` + cùng khoá ký ⇒ cài đè tại chỗ; `var/books/`, cache TTS đều nằm trên server, không nằm trong APK. |
| Hỏng giữa chừng? | Không cài được gì | APK tải về được **kiểm sha256** trước khi đưa hệ thống; APK sai khoá ký bị chính Android từ chối. |

Số đo hiện tại: APK **1.5 = 6.079.169 byte**, `versionCode 6`. Tải 6 MB trong
LAN nhà (~20–50 ms RTT, Wi-Fi 5) dự kiến 1–3 s — **cần đo lại** trên điện thoại
thật, đừng lấy số này làm KPI.

---

## 0a. Đã làm (T1) — số đo thật

`webui/api/app_update.py` + `tools/android/release_manifest.py` + hook Gradle.

| Việc | Kết quả đo |
|---|---|
| `GET /api/app/version` trên server thật (5062) | `200`, `Cache-Control: no-store`, `{"versionName":"1.5","versionCode":6,"size":6079169,...}` |
| `GET /api/app/apk/py-translate-book-1.5.apk` | tải đủ **6 079 169 byte**, sha256 trùng `release.json` |
| `Range: bytes=0-15` | `206`, `Content-Range: bytes 0-15/6079169`, 4 byte đầu `PK` |
| tên file xấu (`release.json`, `..%2Fconfig.yaml`, `.apk2`) | `404` cả ba |
| `assembleRelease` (1 lần, 43 s) | copy Dropbox **và** `published py-translate-book-1.5.apk -> var/app` + `release.json` |
| `assembleRelease -PpythonExe=definitely-not-python` | chỉ warn `publishRelease skipped …`, `BUILD SUCCESSFUL` — tool hỏng không làm chết phát hành |

Hai chỗ kế hoạch nói khác thực tế, đã chốt theo thực tế:

* **`versionCode` không suy ra được từ tên file.** APK chép tay vào `var/app/`
  vẫn được phục vụ nhưng `versionCode: null`; client so **số của versionName**
  (`1.10 > 1.9`, không so chuỗi). Sidecar `release.json` chỉ là thông tin thêm.
* **Notes nằm ở `frontend/android/changelog.md`**, không phải
  `docs/android-release.md` — file release doc dài, đọc bằng mắt; changelog là
  mục `## <version>` ngắn để hiện trên điện thoại.

## 0b. Đã làm (T2) — bridge native, đo trên emulator

`UpdateBridge.java` + quyền `REQUEST_INSTALL_PACKAGES`, đăng ký ở
`MainActivity.onStart` cạnh `PytbMedia`.

| Việc | Kết quả đo (emulator API 35, server 5062 qua `10.0.2.2`) |
|---|---|
| `PytbUpdate.info()` | `{"versionCode":7,"versionName":"1.6","canInstall":false,...}` |
| `download(url, sha256, name)` | 6 083 684 byte trong **2 111 ms**, sha256 khớp ⇒ state `ready` |
| tải tiếp sau khi huỷ | lần 1 server trả **200**, lần 2 trả **206** (`Range: bytes=<.part>-`) ⇒ resume thật |
| `install(name)` khi chưa có quyền | state `permission` + mở `ACTION_MANAGE_UNKNOWN_APP_SOURCES` |
| `appops set … REQUEST_INSTALL_PACKAGES allow` | `canInstall` thành `true` |
| `install(name)` khi đã có quyền | state `installing` → `confirm` → hộp thoại hệ thống "Do you want to update this app?" |
| bấm **Update** (`input tap 888 1368`) | `versionCode` **7 → 8**, rồi **8 → 9** ở lượt sau; sách/vị trí đọc còn nguyên |

Ba thứ đã phải làm đúng ngay từ đầu (đừng "tối giản" lại):

* sha256 kiểm **trong native**, trước khi file được đưa cho `PackageInstaller` —
  tải thiếu hay bị chèn giữa đường trên LAN HTTP thành lỗi sạch, không thành lần
  cài hỏng;
* `PendingIntent` phải `FLAG_MUTABLE` (Android 12+), không thì `commit()` ném;
* file dở giữ lại dưới `.part` và lần sau xin `Range` — đã đo đúng 200 → 206.

Chưa có UI: hiện phải gọi `window.PytbUpdate` từ devtools. Đó là T3.

## 1. Vì sao không thể "im lặng" tuyệt đối

Ba đường mới cài được im lặng, cả ba đều không dùng được ở đây:

1. **Play Store + `AppUpdateManager`** — app phải có trên Play, và bản phát hành
   phải do Play ký/duyệt. App này là sideload nội bộ.
2. **Device owner / MDM** — phải factory reset máy rồi enrol; quá tay cho một
   app đọc truyện.
3. **Quyền `INSTALL_PACKAGES`** — chỉ có ở ROM đã root / app hệ thống (cài vào
   `/system/priv-app`).

Nên mục tiêu thật là: **giảm từ 6 bước thủ công xuống 1 cú bấm + 1 nút "Cài"**,
và quan trọng hơn: *người dùng biết có bản mới* mà không phải hỏi.

Hiện tại (đo được): muốn lên 1.5 phải build trên PC → copy ra `F:/Dropbox` →
mở Dropbox trên điện thoại → tải → mở file → cài. Bốn chỗ có thể sai, và không
có gì nhắc rằng 1.5 đã ra.

---

## 2. Hai tầng "cập nhật" — và tại sao APK vẫn là bắt buộc

| Tầng | Chứa gì | Cập nhật bằng |
|---|---|---|
| **Server** (`webui/`, `src/pytb/`) | API, dịch, TTS, thư viện, EPUB | `git pull` + restart (đã có) |
| **App shell** (`frontend/` build + Java) | toàn bộ UI React, font, icon, bridge | **APK mới** |

Điểm dễ hiểu nhầm: **mọi thay đổi giao diện đều là thay đổi APK**, vì
`capacitor.config.json` không đặt `server.url` — WebView nạp bundle trong APK
(`webDir`), còn server chỉ trả JSON qua `apiBase`. Đó là cái giá của việc đọc
offline được (§của `docs/tts-offline-plan.md`, `pytb-v2-offline`), nên **giữ
nguyên** thiết kế này: đổi sang nạp UI từ server sẽ làm mất chế độ offline khi
mất Wi-Fi, đúng thứ vừa làm xong.

⇒ Auto update = auto update **APK**. Không có đường tắt.

*(Đã cân nhắc và loại: "hot patch" bundle JS bằng cách tải zip asset từ server
rồi `WebViewAssetLoader` trỏ lại — phức tạp, phá ký APK, và cache offline phải
làm lại. Nếu sau này cần sửa giao diện mà không muốn phát hành APK thì đó là
việc riêng, không nằm trong bản này.)*

---

## 3. Kiến trúc

### 3.1 Phía server

**Hai route mới** (đăng ký trong `webui/links.py`):

```
GET /api/app/version          → {"versionName","versionCode","size","sha256","notes","releasedAt","apk":"/api/app/apk/1.6"}
GET /api/app/apk/<name>       → stream file APK (Range), Content-Type application/vnd.android.package-archive
```

- File nằm ở `var/app/` (`paths.APP_DIR` mới trong `src/pytb/paths.py` — theo luật
  §3.4 AGENTS.md: `PROJECT_ROOT` chỉ định nghĩa ở đó, đường dẫn mới cũng vậy).
- `<name>` khớp regex `^py-translate-book-\d+(\.\d+)*\.apk$` rồi mới
  `realpath + commonpath` — cùng kiểu `_job_id_gate`, không `startswith`.
- `version` trả **404** khi `var/app/` trống (máy chưa từng build release) → app
  coi như "không có bản mới", không hiện gì.
- Không cần auth đặc biệt: reader (ngoài LAN) vẫn tải được — file công khai, và
  nó *phải* tải được vì đó là app của chính người đó. Route **không** nằm trong
  `_OWNER_ONLY_PREFIXES`.

**Ai ghi `var/app/`?** Không phải tay người. `tools/android/release_manifest.py`
(subcommand của script build) chạy trong `doLast` của `assembleRelease`, ngay chỗ
đang copy sang Dropbox:

1. copy APK → `var/app/py-translate-book-<versionName>.apk`
2. tính `sha256`, `size`
3. đọc `versionName/versionCode` từ `app/build.gradle` (đừng bắt gradle in ra)
4. lấy release notes: section của version đó trong
   `frontend/android/changelog.md` (file mới, mỗi version một `## 1.6`), fallback
   "Bản cập nhật mới."
5. ghi `var/app/release.json` (atomic write qua `epub_utils.replace_with_retry`,
   cùng luật mọi chỗ ghi file khác)

`var/` đã git-ignore ⇒ APK 6 MB không vào git. Hai bản cũ để lại là đủ (app chỉ
cần bản mới nhất; giữ 2 để lỡ bản mới lỗi thì vẫn cài lại được bằng tay).

### 3.2 Phía app (native)

Một class mới `UpdateBridge` + `JavascriptInterface` tên `PytbUpdate`, đăng ký
cạnh `PytbMedia` trong `MainActivity.onStart()`:

```java
String info();                       // JSON: installedVersionCode/Name, canInstall, apkDir
void download(String url, String sha256, String fileName);
void install(String filePath);        // PackageInstaller session
void cancel();                        // huỷ tải
```

- **Tải**: luồng riêng, `HttpURLConnection` → `getExternalFilesDir("apk")/<name>.part`,
  resume bằng `Range` nếu `.part` đã có (mạng nhà hay rớt khi ra khỏi nhà), báo
  tiến độ bằng `runJs("window.__pytbUpdateProgress && window.__pytbUpdateProgress(" + pct + ")")`
  (cùng kiểu `publishFullscreenFacts` đang dùng, không thêm callback interface).
- **Kiểm**: `sha256` của file == `sha256` trong manifest, sai thì xoá `.part` và
  báo lỗi — **không bao giờ** đưa file chưa kiểm cho hệ thống.
- **Cài**: `PackageInstaller` session, `MODE_FULL_INSTALL`,
  `PendingIntent.getBroadcast(..., PendingIntent.FLAG_MUTABLE)` (từ Android 12
  **bắt buộc** `FLAG_MUTABLE`, không thì `commit()` ném lỗi), lắng nghe
  `STATUS_PENDING_USER_ACTION` → mở `EXTRA_INTENT`, `STATUS_SUCCESS` → không làm
  gì (tiến trình tự chết khi cài đè), lỗi → trả message về JS để hiện.
- **Thiếu quyền**: `packageManager.canRequestPackageInstalls()` false →
  `ACTION_MANAGE_UNKNOWN_APP_SOURCES` (màn hình bật quyền của đúng app này; người
  dùng bật một lần, sau đó không thấy lại).

`AndroidManifest.xml` thêm `<uses-permission android:name="android.permission.REQUEST_INSTALL_PACKAGES"/>`
và `<queries><intent><action android:name="android.intent.action.VIEW"/><data android:mimeType="application/vnd.android.package-archive"/></intent></queries>`.

### 3.3 Phía web

`frontend/src/lib/appUpdate.ts` (typed) + `frontend/src/lib/appUpdateCore.mjs`
(logic thuần, test bằng `node --test` như `offlineAudioUrls.mjs`):

- `fetchVersion(base)` → `GET /api/app/version`, cache 6 h trong
  `localStorage["v2.app.updateCheck"]`.
- `shouldOffer({installed, remote, skipped})` → bản mới khi
  `remote.versionCode > installed.versionCode` **và** `remote.versionCode !== skipped`.
- `AppUpdateSheet.tsx` — một `MotionPanel` (đúng shell dialog hiện có), nội dung
  như MoMo: tên bản (1.6), dung lượng (5,8 MB), notes, thanh tiến độ, ba nút
  **Cập nhật** / **Để sau** / **Bỏ qua bản này**.
- Chỗ hiện: (a) một lần sau khi app khởi động và server trả lời (chậm 3 s cho
  khỏi tranh `bootstrap`), (b) lối vào thường trực "Kiểm tra cập nhật" trong
  **Cài đặt** cạnh `ServerCard` → hiện luôn "Đang dùng 1.5 (6)".

Ngoài app (trình duyệt desktop) module này **no-op**: không có `window.PytbUpdate`
thì chỉ hiện "Bạn đang dùng bản web, tự cập nhật khi tải lại trang". Không được
throw ở đó (`installAndroidBridge` giữ đúng hợp đồng no-op này).

### 3.4 Luồng đầy đủ

```
app khởi động
  └─ installAndroidBridge()  (đã có)
  └─ 3 s sau: fetchVersion(apiBase)
       ├─ 404 / lỗi mạng → im lặng (không có bản mới, hoặc đang ở ngoài LAN)
       ├─ versionCode <= installed → im lặng
       └─ có bản mới → AppUpdateSheet
            ├─ "Để sau"  → nhắc lại sau 3 ngày (localStorage, có timestamp)
            ├─ "Bỏ qua"  → không nhắc bản đó nữa (chỉ versionCode, bản sau vẫn nhắc)
            └─ "Cập nhật" → PytbUpdate.download(url, sha256, name)
                 ├─ progress 0→100  (huỷ được)
                 ├─ sha256 sai / HTTP lỗi → lỗi + nút "Thử lại"
                 └─ xong → PytbUpdate.install(path)
                      ├─ chưa có quyền → màn hình bật "Cài từ nguồn không xác định"
                      └─ hệ thống hiện "Cập nhật ứng dụng?" → Cài
                           └─ app khởi động lại ở bản mới, dữ liệu nguyên vẹn
```

---

## 4. Bảo mật (phần phải làm đúng ngay từ đầu)

| Nguy cơ | Cách chặn |
|---|---|
| APK giả trên LAN (HTTP, không TLS) | **Android tự chặn**: `PackageInstaller` từ chối nếu chữ ký khác app đang cài. Kẻ tấn công MITM chỉ làm hỏng lần cập nhật (DoS), không thay được mã. Ngoài ra `sha256` trong `release.json` bắt lỗi tải hỏng/đổi nội dung trước khi đưa cho hệ thống. |
| Cài bản cũ (downgrade) để lợi dụng lỗi đã vá | `shouldOffer` chỉ nhận `versionCode` **lớn hơn**; native cũng kiểm lại trước khi tạo session (không tin JS). |
| APK nằm sai chỗ, path traversal | regex tên file + `realpath` + `commonpath`, y như `webui/safepaths.py`. |
| Tải từ URL lạ (SSRF/redirect) | Native chỉ tải `http://<chính apiBase>/api/app/apk/…`: kiểm `Uri` host == host đã lưu, từ chối redirect sang host khác. |
| APK 6 MB trong git | `var/` đã ignore; `release.json` cũng ở `var/`. |
| Lộ gì qua route công khai | Không: APK là file phát hành, không chứa dữ liệu người dùng. |

---

## 5. Việc phải làm, theo thứ tự (mỗi bước commit được)

1. **T1 — server**: `paths.APP_DIR`; `webui/api/app.py` (`version`, `apk` với
   Range); `webui/links.py`; `tools/android/release_manifest.py`; hook vào
   `doLast` của `assembleRelease` (cạnh `copyApkToDropbox`); `frontend/android/changelog.md`.
   Test: `tests/test_webui_app_update.py` (404 khi trống, sha256 khớp file, Range
   206 trả đúng byte, tên file xấu → 404, chưa đăng ký route → `test_links` đỏ).
2. **T2 — native**: `UpdateBridge.java`, đăng ký trong `MainActivity`, manifest
   quyền + `queries`. Không có UI: chỉ `PytbUpdate.info()` để test bằng probe.
3. **T3 — web**: `appUpdateCore.mjs` + `.d.mts`, `appUpdate.ts`, `AppUpdateSheet.tsx`,
   nối vào app shell + `ServerCard`. Unit test cho `shouldOffer`/`parseVersion`/
   `notes` rỗng.
4. **T4 — đo trên emulator**: build 1.6 (`versionCode 7`) → đặt vào `var/app/` →
   cài 1.5 → mở app → thấy sheet → bấm Cập nhật → xác nhận → kiểm
   `dumpsys package com.pytb.reader | grep versionCode` = 7 và một chương vẫn mở
   được (dữ liệu còn).
5. **T5 — tài liệu**: `docs/android-release.md` (thêm bước "release là tự có bản
   mới cho điện thoại"), `docs/README.md`, `AGENTS.md` (bẫy: `FLAG_MUTABLE`,
   không tin JS khi kiểm versionCode, `var/app/` là nơi duy nhất).

Ước lượng: T1 2 h, T2 3 h, T3 3 h, T4 1 h, T5 0,5 h.

### Test bắt buộc có "sabotage proof" (bỏ fix ⇒ đỏ)

- `sha256` sai ⇒ native không tạo session (test bằng APK bị sửa 1 byte).
- `versionCode` bằng nhau ⇒ `shouldOffer` false.
- Route APK: không có `Range` ⇒ browser không resume được; test so byte 100–199.
- `webui/links.py` thiếu route ⇒ `tests/test_links.py` fail (đúng như đã xảy ra
  với `DELETE /api/reader/annotations/<id>`).

---

## 6. UX (bám MoMo)

- Sheet trượt lên từ đáy trên điện thoại, từ giữa trên desktop (đã có
  `MotionPanel` lo việc này).
- Tiêu đề: **"Có bản cập nhật 1.6"**; dòng phụ: `5,8 MB · 12/06/2026`.
- Notes: 3–6 gạch đầu dòng, lấy từ `changelog.md`, tiếng Việt như tài liệu.
- Trong lúc tải: thanh tiến độ + `%` + "Huỷ"; tải xong tự mở hộp thoại cài của
  hệ thống (không cần bấm thêm lần nữa).
- Sau khi cài: app tự khởi động lại; nếu không, sheet hiện "Đã cập nhật — mở lại
  app" (không tự `startActivity` vòng lặp).
- "Để sau" = 3 ngày; "Bỏ qua" = im tới bản sau. Không bao giờ chặn đọc truyện
  bằng modal không đóng được.

---

## 7. Phương án đã cân nhắc và loại

| Phương án | Vì sao loại |
|---|---|
| **Play Store (internal testing track)** | Phải có tài khoản dev + app phải public-ish; bản Play ký lại ⇒ mất đường cài đè bản sideload đang dùng (khác khoá ký). |
| **Obtainium / F-Droid repo tự dựng** | Bắt người dùng cài thêm một app khác để cập nhật app này. Được, nhưng "giống MoMo" thì không. |
| **Firebase App Distribution** | Cần project Firebase + tài khoản tester; phụ thuộc Internet, không dùng được LAN. |
| **`device owner` + cài im lặng** | Phải factory reset máy. Không đáng. |
| **Nạp UI từ server (`server.url`) để khỏi phát hành APK** | Mất đọc offline (đã ship), mất PWA cache; đổi một feature đang chạy tốt để tránh một cú bấm. |
| **Delta update (chỉ tải phần đổi)** | APK 6 MB, delta tiết kiệm ~1 MB; định dạng delta của Google không mở. Không đáng. |

---

## 8. Định nghĩa "xong"

1. Trên điện thoại đang cài 1.5: mở app → thấy "Có bản cập nhật 1.6" mà không
   phải làm gì.
2. Bấm **Cập nhật** → thấy tiến độ → hộp thoại hệ thống → **Cài** → app mở lại,
   `versionCode 7`, sách và vị trí đọc còn nguyên.
3. Lần đầu phải bật "Cài từ nguồn không xác định" đúng một lần (đo được: 2 bước).
4. Ở ngoài LAN (4G): không có bản mới / không tải được ⇒ **không** hiện lỗi đỏ,
   chỉ im lặng; nút trong Cài đặt hiện "Không kết nối được máy chủ".
5. `var/app/release.json` khớp `sha256` của file APK; `sha256sum` trên điện thoại
   (nếu cần) trùng.
6. Không tăng chỉ số nào của ratchet hygiene.
