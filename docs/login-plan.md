# Kế hoạch: đăng nhập cho WebUI

Mục tiêu: mở app ra ngoài LAN/anh em dùng chung mà không lộ toàn bộ thư viện,
job dịch và 19 GB cache TTS. Hiện auth là **opt-in** qua `PYTB_WEBUI_TOKEN`
(`webui/guards.py`), nghĩa là chỉ có một token dùng chung, không có khái niệm
người dùng, không đăng xuất, và hành vi mặc định (LAN mở) không được đổi.

## 1. Phạm vi

Trong phạm vi: **hai loại người dùng** — chủ (LAN, không cần đăng nhập) và người
đọc (ngoài LAN, mặc định chỉ đọc) — cộng mật khẩu cho chủ khi ở ngoài LAN, phiên
có hạn, đăng xuất, rate limit đăng nhập.

Nguyên tắc do chủ máy chốt: **LAN là chủ**. Mọi request từ dải mạng nội bộ được coi
là chính chủ (một người, nhiều thiết bị), không bắt đăng nhập — điện thoại, tablet,
laptop trong nhà mở là vào thẳng. Người ngoài (4G, internet) mặc định **chỉ đọc**;
muốn làm gì đó cần quyền ghi thì phải đăng nhập.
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

## 4. Vai trò và cách nhận diện

| Nguồn request | Vai trò | Cách nhận | Đăng nhập |
|---|---|---|---|
| LAN (`127.0.0.1`, `10/8`, `172.16/12`, `192.168/16`, `::1`, `fe80::/10`) | `owner` | tự động | không |
| Ngoài LAN, chưa đăng nhập | `reader` | mặc định | không bắt buộc |
| Ngoài LAN, đã đăng nhập | `reader` (hoặc `owner` nếu là chủ) | cookie phiên | có |

Nhận diện LAN bằng `request.remote_addr` qua `ipaddress.ip_address(...).is_private`
— **không bao giờ** tin `X-Forwarded-For` trừ khi `PYTB_TRUST_PROXY=1` (nếu không,
ai gửi header `X-Forwarded-For: 192.168.1.5` là thành chủ).

Ma trận quyền:

| Việc | `reader` | `owner` |
|---|---|---|
| Đọc thư viện, chương, mục lục, ảnh, tìm trong sách | ✓ | ✓ |
| Nghe TTS, xem thống kê của chính thiết bị | ✓ | ✓ |
| Lưu vị trí đọc, ghi chú/highlight, thống kê (`PUT /api/reader/state`, `/api/reader/annotations`, `/api/reading/sync`) | ✓ khi đã đăng nhập, 401 khi ẩn danh | ✓ |
| Tạo/sửa/xoá job dịch, crawl, config, xoá cache, thêm sách | ✗ 403 | ✓ |
| Quản lý user, đổi mật khẩu người khác | ✗ | ✓ |

Vì sao `reader` vẫn được ghi vị trí + ghi chú: người đọc phải nhớ mình đang ở đâu
và highlight của họ là dữ liệu của họ, không phải quyền quản trị.

Dữ liệu đó nằm **riêng cho từng tài khoản** trong `var/cache/readers/<user id>/`, không
chung file `<sách>.reader.json` / `<sách>.ann.json` cạnh sách (của chủ). Trước đây dùng
chung nên khách, kể cả ẩn danh, dời được chỗ đọc và xoá được highlight của chủ. Khách ẩn
danh không có chỗ lưu trên server: đọc được sách, thấy danh sách ghi chú trống, còn vị trí
đọc chỉ nằm trong trình duyệt của họ. Muốn ghim hoặc ghi chú thì đăng nhập.

Cookie phiên chỉ dành cho chủ khi ở ngoài LAN (điện thoại 4G) — nó phát cookie,
và mọi thiết bị LAN vẫn vào thẳng nên "lười đăng nhập" vẫn đúng.

## 4b. Chặn ở đâu

`webui/guards.py` đã là chỗ duy nhất mọi request đi qua. Thêm một lớp **trước**
`PYTB_WEBUI_TOKEN`:

1. Gán vai trò **trước** mọi thứ khác: `g.user = lan_owner or session_user or
   reader`. Không có `users.json` thì vẫn là `reader` ngoài LAN / `owner` trong LAN
   (hành vi mặc định, không cần thiết lập gì).
2. Path công khai (không cần vai trò): `/health`, `/api/auth/*`, `/sw.js`,
   `/manifest.webmanifest`, `/assets/*`, `/icon-*`, `/favicon.svg` — thiếu static
   thì không hiện nổi trang đăng nhập.
3. Còn lại: `reader` thì chỉ nhận các route trong bảng quyền ở §4; route ghi trả
   **403 JSON** (`{"error": "cần quyền quản trị"}`), không phải 401 — 401 chỉ dùng
   khi chủ ở ngoài LAN chưa đăng nhập mà gọi API quản trị (để UI mở `/login`).
4. Kiểm tra bằng decorator `@requires("owner")` (mặc định route là `reader`), không
   rải `if` trong từng route; `guards.py` là chỗ duy nhất quyết định.

UI: React đọc `GET /api/auth/me` → `{user: {role: "owner"|"reader"}, lan: true}`,
ẩn nút quản trị khi `reader`. Server vẫn là nơi chặn thật.

## 5. Rate limit (gộp luôn F7 đang treo)

`webui/rate_limit.py`: cửa sổ trượt trong RAM theo `(ip, route)`.
- `POST /api/auth/login`: 5 lần / 5 phút / IP, sai liên tiếp thì 429 + `Retry-After`.
- Request ghi từ ngoài LAN: 120 lần / phút / IP; đọc thành tiếng (`/api/tts`,
  `/api/tts/stream`): 180 lần / phút / IP. LAN là chủ nên không giới hạn.
- Khoá theo IP lấy từ `request.remote_addr`; **không** tin `X-Forwarded-For`
  trừ khi có `PYTB_TRUST_PROXY=1`.

## 6. Frontend

- `/login` chỉ để chủ đăng nhập khi đang ở ngoài LAN (4G); trong LAN app vào thẳng,
  header hiện "Chủ (LAN)" chứ không có form.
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
6. Docs: `docs/security-review.md` (F7 đóng), `README` mục "Ai được làm gì"
   (LAN = chủ, ngoài LAN = chỉ đọc, đổi bằng `PYTB_TRUST_PROXY`/`PYTB_LAN_RANGES`),
   `AGENTS.md` §9 cạm bẫy: cookie phải `HttpOnly`, session phải hash, path công khai
   phải đủ để trang login render được, và **không tin `X-Forwarded-For`**.

## 9. Rủi ro phải nói rõ

LAN = chủ nghĩa là ai vào được WiFi nhà (khách, hàng xóm biết mật khẩu WiFi, thiết
bị IoT bị chiếm) cũng là chủ. Chủ máy đã chấp nhận đánh đổi này để khỏi đăng nhập
trên nhiều thiết bị; ghi lại để sau này không ai ngạc nhiên. Giảm nhẹ nếu cần:
`PYTB_LAN_RANGES=192.168.1.0/24` giới hạn đúng dải nhà, và WiFi khách dùng VLAN
riêng là đủ.

## 8. Kiểm chứng & tiêu chí xong

- `python -m unittest`: thêm ≥ 20 test (hash, hết hạn, xoá session, role, 429, path công khai).
- **Test LAN/ngoài LAN** (quan trọng nhất): request với `remote_addr=127.0.0.1`,
  `192.168.1.20`, `10.0.0.5`, `::1` → `owner` và `POST /api/jobs` được phép;
  `remote_addr=203.0.113.9` không cookie → `reader`, `POST /api/jobs` = 403,
  `GET /api/reader/doc` = 200, `PUT /api/reader/state` = 401 (200 khi đã đăng nhập).
- `X-Forwarded-For: 192.168.1.5` từ IP công cộng **không** thành `owner`
  (và thành `owner` khi đặt `PYTB_TRUST_PROXY=1`).
- Không có `users.json` → không chặn gì trong LAN (test cũ xanh, không sửa test để pass).
- 6 lần sai mật khẩu → 429.
- Cookie sống qua restart server (session trong file, không trong RAM).
- e2e: 3 kịch bản như §7.5; đăng xuất xong back button không vào lại được.

## 10. Trạng thái thực hiện

Đã xong (commit `2e3ce07` + bản này): `pytb/users.py`, `webui/auth.py`,
`webui/rate_limit.py`, vai trò trong `guards.py`, `/login`, `useSession()`,
lọc nav theo vai trò, khối "Tài khoản" trong `/settings` (tạo owner đầu tiên,
tạo/xoá reader, đổi mật khẩu, đăng xuất), test `tests/test_users.py` (8),
`tests/test_auth.py` (10), e2e `frontend/tests/auth-roles.e2e.mjs` (3).

**Remote là opt-in**: có account **không** tự mở cổng ra internet (config.yaml giữ
API key của provider; scanner vẫn gõ cửa). Muốn truy cập từ ngoài LAN phải bật
`PYTB_ALLOW_REMOTE=1` (hoặc `WEBUI_PUBLIC=1` như cũ). Không bật thì mọi request
ngoài LAN trả 403 như trước, kể cả `/health`.

Còn lại: `README` mục "Ai được làm gì" cho người dùng cuối; nếu muốn siết thêm thì
`PYTB_LAN_RANGES` + VLAN cho WiFi khách (xem §9).
