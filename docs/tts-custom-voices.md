# Giọng đọc tự tạo (voice cloning)

> Tính năng: tab **Giọng đọc** (`/voices`) — tải lên một đoạn thu ngắn, VieNeu-TTS
> học giọng từ đoạn đó, giọng mới xuất hiện trong danh sách giọng của trình đọc.

## 1. Người dùng thấy gì

1. Vào tab **Giọng đọc** trên thanh điều hướng (chỉ chủ máy thấy tab này).
2. Chọn file audio (WAV/MP3/FLAC/OGG/M4A, ≤ 25 MB), đặt tên, bấm **Tạo giọng**.
3. Dòng mới hiện trong danh sách: tên, độ dài đoạn mẫu, ngày tạo, nút **Nghe thử**
   (đọc một câu mẫu bằng chính giọng đó) và nút xoá.
4. Mở trình đọc → panel TTS → danh sách giọng đã có giọng mới; chọn là đọc được.

Giới hạn: đoạn thu **2–30 s** (model chỉ đọc 8 s đầu của reference —
`_MAX_REF_SECONDS` trong vieneu), phải có tiếng (không im lặng), dạng mono sau khi
chuẩn hoá.

## 2. Vì sao mã giọng chứa digest của đoạn thu

`voice_id = custom-<slug-tên>-<blake2b(wav)[:8]>`.

Cache audio của trình đọc được key theo **mã giọng** (`cache/tts/...` + bảng
`chapter/para` trong `cache.sqlite3`), nên:

- tạo lại cùng tên với **đoạn thu khác** ⇒ mã mới ⇒ không bao giờ phát lại audio
  của giọng cũ (nếu ghi đè cùng mã, chương đã cache sẽ đọc bằng giọng cũ — im lặng
  và sai);
- tạo lại cùng tên với **cùng đoạn thu** ⇒ cùng mã ⇒ không sinh bản trùng.

Tên cũ bị thay sẽ bị gỡ khỏi model và xoá khỏi đĩa, chỉ giữ một giọng cho một tên.

## 3. Lưu ở đâu

```
cache/voices/voices.json                 # manifest: version + voices{id: {...}}
cache/voices/<voice_id>/ref.wav          # đoạn thu đã chuẩn hoá (mono, PCM 16)
```

`paths.VOICES_DIR` (env `PYTB_VOICES_DIR`) — **cố ý nằm ngoài `cache/tts/`**: xoá
cache âm thanh (19 GB) không được xoá giọng người dùng đã tạo.

Manifest ghi bằng file tạm + `os.replace` (không bao giờ có manifest nửa vời).
`voice_path()` kiểm `realpath` + `commonpath` trước khi trả đường dẫn, nên mã giọng
từ URL không thể trỏ ra ngoài thư mục.

## 4. API

| method | path | việc |
|---|---|---|
| GET | `/api/tts/voices/custom` | danh sách giọng đã tạo (đọc từ manifest, không cần model) |
| POST | `/api/tts/voices/custom` | `multipart`: `file` (audio) + `name` → 201 `{voice}`; 400 lỗi clip/tên; 503 model chưa sẵn sàng |
| DELETE | `/api/tts/voices/custom/<voice_id>` | gỡ giọng (200 `{removed}` / 404) |

`GET /api/tts/voices` (danh sách cho trình đọc) giờ trả thêm cờ `custom: true` và
`seconds` cho giọng tự tạo; giọng preset có `custom: false`.

Quyền: POST/DELETE là hành động của chủ máy (`guards.READER_WRITES` không chứa
chúng), GET thì người đọc từ xa vẫn xem được để chọn giọng.

## 5. Luồng trong code

```
webui/voices.py            blueprint /api/tts/voices/custom (HTTP → ENGINE)
  └ pytb/tts/voicestore.py  chuẩn hoá clip, id, manifest, xoá/thay  (KHÔNG cần model)
      └ pytb/tts/voices.py  CustomVoiceMixin: enrol trên model ấm, thêm/xoá trong voices[]
          └ pytb/tts/engine.py  TTSEngine(CustomVoiceMixin)
```

- Enrol chạy dưới `self._lock` (cùng model với lúc tổng hợp) — không có giọng
  "nửa enrol" nào chạy đua với một lần render.
- `_load()` enrol mọi giọng đã lưu ngay khi model ấm; clip hỏng bị **bỏ qua kèm
  warning**, không làm chết cả engine.
- `_extra_slot()` (worker pre-render) cũng enrol lại danh sách: engine phụ là
  instance mới, không biết giọng tự tạo thì pre-render bằng giọng đó sẽ lỗi.
- Xoá giọng **không** xoá audio đã render (đó là hành động riêng, theo khoảng
  chương: `POST /api/tts/cache/delete-range`). Nếu giọng đang là mặc định, mặc
  định quay về preset `PREFERRED_VOICE`.

## 6. Test

| file | canh cái gì |
|---|---|
| `tests/test_tts_voicestore.py` (15) | id/digest, thay thế, giới hạn 2–30 s, im lặng, file rác, `../` trong tên, manifest atomic, wiring `add_custom_voice`/`synth_slots`/`_load` |
| `tests/test_webui_tts_voices.py` (8) | 201/400/404/503, không lộ đường dẫn, xoá, reader từ xa bị 403 khi tạo nhưng vẫn xem được danh sách |
| `frontend/tests/voices-clip.test.mjs` (7) | luật clip phía client, định dạng "6,4 s" / "09/11/2025", sắp xếp theo tên |
| `tests/test_links.py` | 2 route mới đã khai trong `webui/links.py` |

**Chứng minh test bắt được lỗi** (đã làm): bỏ `self.voices.append(...)` trong
`add_custom_voice` ⇒ `test_the_new_voice_is_selectable_without_reloading_the_engine`
đỏ (`_session` rơi về giọng mặc định); bỏ `self._custom_voice_entries(tts)` trong
`_extra_slot` ⇒ test worker đỏ.

## 7. Cái gì **chưa** kiểm được trên máy này

Tạo giọng thật (chạy ONNX) **chưa** chạy end-to-end: máy hết commit memory.
Đo lúc thử: commit trống **1,1 GiB / 63,7 GiB** (RAM trống 15 GiB); engine nạp và
chết ngay:

```
RuntimeException: [ONNXRuntimeError] : 6 : RUNTIME_EXCEPTION :
Exception during initialization: bad allocation
```

Đã kiểm được ở mức thật: route sống (`GET /api/tts/voices/custom` → `{"voices":[]}`
trên server 5062), SPA `/voices` trả trang, chunk `VoicesPage-*.js` được phục vụ,
và toàn bộ luật clip/id/manifest/quyền chạy qua test với model giả.

Khi máy đủ bộ nhớ, cách kiểm cuối (5 phút):

```bash
# 1. server mới ở cổng khác (đừng đụng process đang phục vụ user)
WEBUI_HOST=127.0.0.1 WEBUI_PORT=5062 $PY -m webui.app &
# 2. đợi engine ấm
curl -s localhost:5062/api/tts/voices | python -c "import json,sys;print(json.load(sys.stdin)['state'])"
# 3. tạo giọng từ một đoạn thu thật (5–15 s, một người nói)
curl -s -X POST localhost:5062/api/tts/voices/custom \
     -F 'name=Giọng thử' -F 'file=@doan-thu.wav' | head -c 300
# 4. nghe thử bằng chính nó
curl -s -X POST localhost:5062/api/tts \
     -H 'Content-Type: application/json' \
     -d '{"text":"Xin chào","voice":"custom-giong-thu-xxxxxxxx"}' -o /tmp/x.wav
# 5. xoá
curl -s -X DELETE localhost:5062/api/tts/voices/custom/custom-giong-thu-xxxxxxxx
```

## 8. Việc còn lại (không chặn tính năng)

- Nút "xoá audio đã đọc bằng giọng này" trên trang (hiện phải dùng panel cache
  trong trình đọc, chọn đúng khoảng chương).
- Nếu người dùng đổi tên file mà nội dung giống hệt: hiện tạo id mới (digest chỉ
  theo nội dung, slug theo tên) — chấp nhận được, một giọng một tên.
- Chưa có "nghe thử đoạn thu" trước khi tạo (chỉ nghe sau khi tạo).
