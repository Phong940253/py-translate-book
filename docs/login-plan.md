# Kế hoạch: đăng nhập cho WebUI

Mục tiêu: mở app ra ngoài LAN/anh em dùng chung mà không lộ toàn bộ thư viện,
job dịch và 19 GB cache TTS. Hiện auth là **opt-in** qua `PYTB_WEBUI_TOKEN`
(`webui/guards.py`), nghĩa là chỉ có một token dùng chung, không có khái niệm
người dùng, không đăng xuất, và hành vi mặc định (LAN mở) không được đổi.

## 1. Phạm vi

Trong phạm vi: nhiều người dùng, đăng nhập bằng mật khẩu, phiên có hạn, đăng
xuất, phân quyền tối thiểu (chủ / khách), rate limit đăng nhập.
Ngoài phạm vi: đăng ký tự do, email xác thực, OAuth bên thứ ba, quên mật khẩu
qua email (máy này không có SMTP).

## 2. Mô hình dữ liệu (một file, một nguồn sự thật)

`var/cache/users.json` (0600), atomic write qua `epub_utils.replace_with_retry`:

```json
{
  "version": 1,
  "users": {
    "chủ": {
      "id": "u_ab12", "name": "chủ", "role": "owner",
      "pw": {"algo": "scrypt", "salt": "…", "hash": "…", "n": 16384},
      "created_at": 1795000000, "last_login": 1795100000
    }
  },
  "sessions": {
    "sha256(cookie)": {"user": "u_ab12", "created": 1795100000, "expires": 1795276800, "ua": "…"}
  }
}
```

- Mật khẩu: `hashlib.scrypt` (`n=2**14, r=8, p=1`), salt 16 byte ngẫu nhiên.
  Không lưu plaintext, không log mật khẩu.
- Cookie phiên: giá trị ngẫu nhiên 32 byte (`secrets.token_urlsafe`), **chỉ** lưu
  `sha256` trong file → file bị đọc cũng không mạo danh được.
- Cookie: `HttpOnly; SameSite=Lax; Path=/; Secure` khi request là HTTPS,
  `Max-Age=30 ngày` (đổi được bằng `PYTB_SESSION_DAYS`).

## 3. Điểm cuối HTTP

| Method | Path | Việc |
|---|---|---|
| POST | `/api/auth/login` | `{name, password}` → set cookie, trả `{user:{id,name,role}}` |
| POST | `/api/auth/logout` | xoá session + cookie |
| GET | `/api/auth/me` | người dùng hiện tại hoặc `{"user": null}` |
| POST | `/api/auth/password` | đổi mật khẩu của chính mình (yêu cầu mật khẩu cũ) |
| GET/POST | `/api/admin/users` | chủ: liệt kê / tạo / xoá / đổi role |

Tất cả phải khai trong `webui/links.py` (nếu không `tests/test_links.py` fail) và
có test trong `tests/test_auth.py`.

## 4. Chặn ở đâu

`webui/guards.py` đã là chỗ duy nhất mọi request đi qua. Thêm một lớp **trước**
`PYTB_WEBUI_TOKEN`:

1. Path công khai: `/health`, `/api/auth/login`, `/sw.js`, `/manifest.webmanifest`,
   `/assets/*`, `/icon-*`, `/favicon.svg` (không có static thì không hiện được
   trang đăng nhập).
2. Có `users.json` → mọi thứ khác cần session hợp lệ; không có session thì
   API trả 401 JSON, trang trả shell để React mở `/login`.
3. Không có `users.json` → hành vi **y như hiện nay** (opt-in, LAN mở). Đây là
   điều kiện không được phá: người đang dùng không bị chặn sau khi update.

Phân quyền: `role: "guest"` chỉ GET `/api/library`, `/api/reader/*`, `/api/tts/*`
(đọc + nghe). Mọi POST/PUT/DELETE (job, crawl, config, xoá cache) là `owner`.
Kiểm tra ở decorator `@requires("owner")` thay vì rải `if` trong route.

## 5. Rate limit (gộp luôn F7 đang treo)

`webui/rate_limit.py`: cửa sổ trượt trong RAM theo `(ip, route)`.
- `POST /api/auth/login`: 5 lần / 5 phút / IP, sai liên tiếp thì 429 + `Retry-After`.
- Route nặng (`/api/jobs` POST, `/api/tts/*`): 120 lần / phút / phiên.
- Khoá theo IP lấy từ `request.remote_addr`; **không** tin `X-Forwarded-For`
  trừ khi có `PYTB_TRUST_PROXY=1`.

## 6. Frontend

- `frontend/src/features/auth/LoginPage.tsx` + `useSession()` (query `/api/auth/me`,
  `staleTime: 60_000`), route `/login` ngoài `AppShell`.
- `lib/api/http.ts`: nhận 401 → xoá cache query, `navigate("/login")` một lần
  (không retry vòng lặp).
- Ẩn/disable nút thuộc `owner` khi `role === "guest"`; vẫn phải chặn ở server.
- Trang `/settings` thêm: tên người dùng, đổi mật khẩu, đăng xuất, (owner) quản lý user.

## 7. Thứ tự thực hiện (mỗi bước một commit, move-only ở bước 1)

1. `pytb/users.py` (đọc/ghi, hash, session CRUD) + `tests/test_users.py`, chưa nối route.
2. `webui/auth.py` (blueprint 5 route) + `links.py` + `tests/test_auth.py`.
3. `guards.py`: session trước token, danh sách path công khai, role; test hồi quy
   "không có users.json thì không chặn gì" (`tests/test_security_paths.py` giữ nguyên xanh).
4. `rate_limit.py` + 429 ở login (đóng F7).
5. Frontend: login page, 401 handler, quyền ở UI. `tsc` + `node --test` + e2e mới
   `auth-login.e2e.mjs` (đăng nhập, sai mật khẩu, 401 → về /login, logout).
6. Docs: `docs/security-review.md` (F7 đóng), `README` mục "Bật đăng nhập",
   `AGENTS.md` §9 cạm bẫy: cookie phải `HttpOnly`, session phải hash, path công
   khai phải đủ để trang login render được.

## 8. Kiểm chứng & tiêu chí xong

- `python -m unittest`: thêm ≥ 20 test (hash, hết hạn, xoá session, role, 429, path công khai).
- Không có `users.json` → 0 thay đổi hành vi (test cũ xanh, không sửa test để pass).
- Có `users.json` → `curl` không cookie trả 401 JSON; 6 lần sai mật khẩu → 429.
- Cookie sống qua restart server (session trong file, không trong RAM).
- e2e: 3 kịch bản như §7.5; đăng xuất xong back button không vào lại được.
