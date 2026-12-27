# Rà soát bảo mật trước khi publish WebUI

Phạm vi: toàn bộ bề mặt HTTP của `webui/app.py` + `webui/music.py` (76 route), đọc
source và kiểm chứng bằng `app.test_client()` cục bộ (không gọi mạng, không dùng
secret thật, file đọc được là file dummy). Ngày: 2026-11-18. Commit: `a09b4fa`.

Kết luận ngắn: **đừng publish nguyên trạng**. Hai lỗi đầu tiên đủ để lộ toàn bộ
API key và cho người lạ điều khiển app.

## F1 — Không có xác thực, chỉ có kiểm tra IP nội bộ

`webui/app.py:103 _lan_only()` chỉ cho `remote_addr` là private/loopback/link-local
đi qua. Không có token, không có mật khẩu, không có session.

```
GET /api/jobs  từ 8.8.8.8      -> 403
GET /api/jobs  từ 172.17.0.1   -> 200   (địa chỉ cầu Docker)
GET /api/jobs  từ 127.0.0.1    -> 200   (reverse proxy / tunnel)
```

Mọi cách publish thông thường đều làm `remote_addr` thành địa chỉ private:
Cloudflare Tunnel, ngrok, `nginx`/Caddy reverse proxy cùng máy, `docker -p`,
Tailscale funnel. Khi đó cổng bảo vệ duy nhất biến mất và **toàn bộ 76 route mở
cho Internet**: đọc/ghi config, tạo job (đốt API key), xoá file, đọc mọi EPUB.
`WEBUI_PUBLIC=1` còn tắt hẳn lớp kiểm tra này.

Sửa: thêm token (`PYTB_WEBUI_TOKEN`) kiểm tra trong `before_request` cho mọi
`/api/*` + `/download` + `/images/*`, so sánh bằng `hmac.compare_digest`; giữ
kiểm tra IP làm lớp thứ hai chứ không phải lớp duy nhất.

## F2 — Đọc file bất kỳ, kể cả `config.yaml` (có API key)

Hai route nối chuỗi rồi kiểm tra tiền tố trên chuỗi **chưa chuẩn hoá**:

- `webui/app.py:1161 serve_image` — `os.path.join(img_dir, filename)` rồi
  `path.startswith(img_dir)`.
- `webui/app.py:1177 download` — `path.startswith(PROJECT_ROOT)`, không có
  `normpath`, không giới hạn đuôi file.

Vì `PROJECT_ROOT` trên Windows dùng `\`, chỉ cần gửi `\` và `..\`:

```
GET /images/..\..\config.yaml                     -> 200  (nguyên config.yaml)
GET /images/..\..\..\..\..\Users\me\any.file      -> 200  (ngoài cả ổ đĩa dự án)
GET /download?path=<PROJECT_ROOT>\..\x.txt        -> 200
```

Đã kiểm chứng: `/images/..\..\config.yaml` trả về `api_key` thật của provider.
Hệ quả: lộ khoá OpenAI/Gemini/Groq, webhook Discord, và bất kỳ file nào tiến
trình đọc được (`mitmproxy-ca-cert.p12` nằm ngay gốc dự án).

Sửa: `realpath` + `os.path.commonpath([root, target]) == root`, giới hạn đuôi
(`/images` chỉ ảnh, `/download` chỉ file output do app tạo), dùng
`send_from_directory`. Không dùng `startswith` trên chuỗi chưa chuẩn hoá.

## F3 — Xoá file bất kỳ đuôi `.json` / `.log`

`webui/jobs.py:74 _meta_path(jid) = job_dir + jid + ".json"` dùng `job_id` lấy
thẳng từ URL, không kiểm tra ký tự.

```
DELETE /api/jobs/..\probe_del      -> 200 {"deleted": "..\\probe_del"}   (file đã mất)
GET    /api/jobs/<id>/stream       -> đọc tuỳ ý file .log
```

Đã kiểm chứng trên một file dummy: xoá thành công. Hệ quả: xoá bất kỳ `.json`/
`.log` nào trên máy (`settings.json` của app khác, `package.json`, checkpoint…).

Sửa: một chỗ duy nhất — `re.fullmatch(r"[A-Za-z0-9_-]{1,64}", jid)` trong
`JobRegistry` (mọi đường dẫn file của job đi qua đó), trả 400 nếu sai.

## F4 — Không có CSRF: POST rỗng vẫn chạy

Không route nào kiểm tra `Origin`, `Sec-Fetch-Site` hay token. Endpoint không cần
body nên một form cross-site là đủ:

```
POST /api/tts/cache/stop      (body rỗng)  -> 200
POST /api/jobs/<id>/stop      (body rỗng)  -> 404 "job not found" (không có cổng chặn)
```

Trang web bất kỳ người dùng mở có thể tự submit form tới
`http://192.168.1.96:5000/api/tts/cache/clear` (xoá 19,5 GB audio đã render) hoặc
dừng job, kể cả khi app chỉ chạy trong LAN.

Sửa: với mọi method ghi, từ chối nếu `Sec-Fetch-Site` không phải `same-origin`
(và `Origin` không khớp host); hoặc bắt buộc `Content-Type: application/json` +
kiểm tra token của F1.

## F5 — Job nhận đường dẫn tuỳ ý (ghi đè file)

`POST /api/jobs` (`webui/app.py:1354`) không kiểm tra `input`, `output`,
`config_path`, `global_rules_path`; `output` chính là đường dẫn worker ghi EPUB,
checkpoint và file `.bak`.

Sửa: `input`/`output` phải `realpath` nằm trong `PROJECT_ROOT` và có đuôi `.epub`;
`config_path` chỉ được là `DEFAULT_CONFIG_PATH`; `global_rules_path` phải nằm
trong dự án. (Chưa dựng lại được cảnh ghi file thật vì cần engine chạy — phần
"ghi đè" là suy ra từ source, cần xác nhận khi sửa.)

## F6 — SSRF qua `base_url` của provider và webhook Discord

`POST /api/config/keys/providers` nhận `base_url` bất kỳ; `GET /api/config/models`
sau đó để **server** gọi `http://<base_url>/models`. Đã kiểm chứng: lưu được
`http://169.254.169.254/latest` (đã xoá lại cấu hình sau khi thử). Tương tự,
`PUT /api/config` đổi `discord.webhook_url` rồi `POST /api/config/test-discord`
là một POST mù tới URL bất kỳ.

Sửa: từ chối `base_url`/webhook trỏ tới loopback, link-local (`169.254.*`),
`10.*`, `172.16-31.*`, `192.168.*`, `.internal`; hoặc chỉ cho phép đặt trong
`config.yaml` sửa tay.

## F7 — Tốn CPU (low) — ĐÃ ĐÓNG

`/api/library/scan`, `/api/library/search?q=`, `/api/tts/cache/start`,
`/api/tts/stream`, upload 64 MB: không giới hạn tần suất. Khi đã có token (F1) và
LAN-only thì rủi ro thấp; nếu publish thì cần rate limit.

Đã thêm `webui/rate_limit.py` (cửa sổ trượt trong RAM, một process):

| Rule | Trần | Khoá theo |
|---|---|---|
| `login` | 5 lần / 5 phút | IP (`remote_addr`) |
| `write` | 120 lần / 60 giây | IP, chỉ request ghi từ ngoài LAN |
| `tts` | 180 lần / 60 giây | IP, `POST /api/tts` và `/api/tts/stream` từ ngoài LAN |

IP là `remote_addr`, hoặc địa chỉ trong `X-Forwarded-For` khi `PYTB_TRUST_PROXY=1` (nếu
không mọi khách sau proxy dùng chung một bộ đếm). `write` và `tts` được áp trong
`guards._rate_gate`. Request GET nặng (`/api/library/search`) **chưa** bị giới hạn.

`POST /api/auth/login` trả **429 + `Retry-After`**; lần bị từ chối **vẫn được ghi**
nên spam tiếp tục bị khoá, còn đăng nhập thành công thì xoá bộ đếm của IP đó.
Test: `tests/test_auth.py::test_six_attempts_are_too_many`.

## Đã kiểm tra và không thấy lỗi

- `/<path:path>` (SPA): `realpath` + tiền tố thư mục, `..\` và `../` đều không lọt.
- Các route EPUB (`/api/reader/*`, `/api/books/*`, `/api/tts/cache/*`): `normpath`
  + tiền tố + đuôi `.epub` + `isfile` → thử `C:\Windows\win.ini` trả 400.
- `/api/reader/doc`: CSP `script-src 'none'`, nên HTML sách không chạy script.
- Music: tên file upload được sanitize bằng regex, URL import phải là YouTube.
- `GET /api/config`, `/api/config/keys`: `api_key` đã mask (`********`).
- Không có `debug=True`, không session cookie (nên không có lỗi `secret_key`).
- Không có `shell=True`; `subprocess` chỉ dùng cho ffprobe và lệnh ngủ hệ thống.
- `config.yaml`, `*.p12` đã nằm trong `.gitignore` và **không** có trong lịch sử
  git (`git log -- config.yaml` rỗng) → không lộ khoá qua repo.

## Trạng thái sau khi sửa (F1–F6)

Đã vá, kèm `tests/test_security_paths.py` (19 test, mỗi test đặt tên cho đúng
cuộc tấn công nó chặn):

| Mục | Cách sửa | Kiểm chứng |
|---|---|---|
| F1 | `PYTB_WEBUI_TOKEN` (tuỳ chọn, mặc định tắt) — nhận header `X-WebUI-Token`, `?token=`, hoặc cookie do `?token=` để lại (HttpOnly, SameSite=Lax); `/health` và `/assets/*` miễn | không token → 401, có token → 200, `/?token=` → `Set-Cookie` |
| F2 | `_safe_path()` dùng `realpath` + `os.path.commonpath`; `/images` chỉ ảnh trong `images/generated`, `/download` chỉ `.epub` | `..\..\config.yaml` → 404/400, ảnh thật vẫn 200 |
| F3 | `_JOB_ID_RE` ở `before_request` **và** `valid_job_id()` trong `JobRegistry` (mọi đường dẫn meta/log/stop) | `DELETE /api/jobs/..\x` → 400, file còn nguyên |
| F4 | `_same_origin_only()`: method ghi có `Sec-Fetch-Site` khác `same-origin`/`none`, hoặc `Origin` khác `Host` → 403 | cross-site → 403, UI thật → 200 |
| F5 | `_job_paths_error()` cho tạo job và PATCH: `input` phải là `.epub` có thật, `output` phải là `.epub` trong thư mục cho phép (`PROJECT_ROOT`, temp, `PYTB_JOB_ROOTS`), `config_path` là `.yaml`, rules là `.json` | input `win.ini` → 400, output `C:\Windows\evil.epub` → 400, job thường → 201 |
| F6 | `_guard_endpoints()` chạy trước mọi lần lưu config: link-local/metadata luôn bị chặn; loopback/RFC1918 chỉ được giữ nếu **đã** có trong config (Ollama/webai), thêm mới thì bị từ chối trừ khi `PYTB_ALLOW_PRIVATE_ENDPOINTS=1` | `169.254.169.254` → 400, `10.1.2.3` mới → 400, `127.0.0.1:8080` đang dùng → 200 |

F6 còn chặn các cách viết khác của cùng địa chỉ: IP dạng số nguyên/rút gọn
(`http://2852039166/`, `127.1`), dấu chấm cuối, IPv4 bọc trong IPv6, và tên miền kiểu
`10.0.0.1.nip.io`. Tên miền khác **không** được phân giải: một tên do kẻ tấn công quản lý
trỏ về địa chỉ nội bộ vẫn lọt.

F7 (rate limit) đã đóng bằng `webui/rate_limit.py` (xem trên).

Kiểm chứng trên server thật sau khi vá: `images traversal 404`, `download config
400`, `job id delete 400`, `cross-site post 403`, trong khi thư viện/reader/job
page vẫn 200 và `PUT /api/reader/state` + `POST /api/reading/sync` từ UI thật
vẫn 200. Toàn bộ suite Python: 566 test OK.

Lưu ý còn lại: nếu bạn dùng reverse proxy, nó phải giữ header `Host`, nếu không
request ghi của chính UI sẽ bị `Origin`/`Host` từ chối. Và token chỉ có tác dụng
khi đặt biến môi trường — mặc định app vẫn như cũ để không phá workflow LAN.

## Thứ tự sửa đề xuất

1. F2 + F3 + F5 (đường dẫn): một helper `safe_path()` dùng chung, ba route dùng nó.
2. F1 (token) + F4 (`Sec-Fetch-Site`): cùng một `before_request`.
3. F6 (chặn SSRF) — danh sách địa chỉ nội bộ.
4. F7 đã đóng (`webui/rate_limit.py`). Còn lại: đăng nhập nhiều người —
   xem `docs/login-plan.md` (§ đã thực hiện: LAN = chủ, ngoài LAN = reader).

Sau khi sửa: xoay lại (rotate) các API key trong `config.yaml` nếu app từng được
mở ra ngoài loopback trước bản vá.
