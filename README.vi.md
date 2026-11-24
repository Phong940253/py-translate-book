# py-translate-book

Công cụ dịch EPUB tiếng Việt (hoặc ngôn ngữ bất kỳ) chạy local, dùng các LLM
(OpenAI / Google Gemini / WebAI local proxy). Kèm **web UI quản lý** (Flask,
local-only) để theo dõi tiến trình realtime, quản lý thư viện sách, resume /
checkpoint, sửa `config.yaml` và xem ảnh minh họa.

> Mọi thứ chạy **trên máy bạn**. Web UI chỉ bind `127.0.0.1:5000`, không có
> login. Đừng đưa ra mạng công cộng nếu không tự chịu trách nhiệm bảo mật.

English version: see [README.md](README.md).

---

## Tính năng

- **Dịch EPUB** mà **không gửi HTML cho model**: chương được cắt thành các
  đoạn text có số thứ tự (`**1** đoạn thứ nhất`, `**2** đoạn thứ hai`) rồi chèn
  lại vào đúng chỗ trong HTML gốc theo id. Thiếu / thừa / trùng id đều được
  phát hiện và retry, nên không thể làm hỏng cấu trúc chương một cách âm thầm.
  Đặt `translation.segment_translation.enabled: false` để dùng lại cách cũ
  (gửi nguyên chunk HTML).
- **Nhiều engine**: `openai`, `gemini`, `webai` (proxy local), cộng **mọi provider
  OpenAI-compatible** (Groq, DeepSeek, OpenRouter, Ollama, …) chỉ cần khai báo
  `type: openai_compatible` trong config.
- **Ghi đè model mỗi job**: ô `Model` tuỳ chọn trên form tạo job (để trống = mặc
  định engine). Dropdown **lấy danh sách model trực tiếp từ provider** (kèm ô
  nhập "model tuỳ chỉnh" + nút làm mới); nếu provider offline thì dùng lại danh
  sách `models:` trong config.
- **Trang API Keys** (`/config/keys`): dán/sửa key từng provider qua form (kèm
  base URL + model) — không cần sửa `config.yaml` bằng tay. Trang còn quản lý
  danh sách `models:` (textarea, 1 dòng/model) với nút **"Lấy danh sách từ nguồn"**,
  và cho phép **thêm / xoá** provider OpenAI-compatible ngay trên giao diện.
- **Trang Cài đặt** (`/config/settings`): chỉnh các thông số dịch / chế độ
  segment / minh họa / consistency / Discord bằng form (GUI) — API key vẫn nằm
  riêng ở trang API Keys.
- **Checkpoint / resume**: dịch dở có thể tiếp tục từ chương cuối cùng thành công.
- **Consistency**: trích quy tắc dịch (cách xưng hô, **quan hệ giữa các nhân
  vật** — bố con, vợ chồng, hàng xóm, bạn thân, thanh mai trúc mã, người yêu…,
  và tên riêng) để nhất quán xuyên chương. Lưu ở `*.rules.json`, sửa tay được.
- **Illustration** (tùy chọn): sinh ảnh minh họa vào `images/generated`.
- **Discord notify**: báo khi xong job (+ thống kê chunk/file).
- **Web UI**: dashboard, tạo job, log realtime (SSE), thư viện sách, preview chương,
  resume, editor `config.yaml` (che API key), test Discord, gallery ảnh.
- **Offline tests**: suite `unittest` không tốn token AI.

---

## Một chương được dịch thế nào (chế độ segment)

Model **không bao giờ nhận HTML**. Chương được cắt thành các **đoạn text có số
thứ tự** và gửi dạng danh sách đánh số:

```
**1** đoạn text thứ nhất
**2** đoạn text thứ hai
```

Model phải trả lại đúng danh sách đó: đúng số dòng, đúng số thứ tự. Dạng JSON
(`{"segments":[{"id":1,"text":"..."}]}`) vẫn được chấp nhận, nhưng danh sách
đánh số là thứ model tái tạo ổn định nhất — ngắn hơn, và mất dòng là thấy ngay.
Mọi câu trả lời đều được kiểm tra trước khi ghi:

- **thiếu số, hoặc ít dòng hơn yêu cầu** → chỉ những đoạn đó được gửi lại
- **thừa / trùng / đánh số lại** → báo trong log, không bao giờ ghi vào sách
- **giá trị rỗng hoặc có HTML** → đoạn đó được gửi lại
- pinyin và calque Hán-Việt từng chữ vẫn bị chặn **theo từng đoạn** (giữ nguyên
  guard cũ), retry chỉ đúng tên/marker sai
- đoạn nào vẫn còn **hơn 20 % chữ Hán** (tính trên chính đoạn đó, không phải cả
  chương hay cả request) sẽ bị loại và gửi lại — đây là trường hợp model dịch
  nửa đầu đoạn rồi để nguyên phần sau bằng tiếng Trung, lượng chữ Hán còn lại ít
  so với đoạn nguồn dài nên guard cũ bỏ qua. Vài ký tự giữ nguyên (tên sách,
  `第250章`) nằm dưới ngưỡng tối thiểu 4 chữ nên không bị retry vô hạn

Sau đó text đã dịch được chèn lại vào markup đã lưu, nên tag, attribute,
`koboSpan` id, hình minh họa và `<script>`/`<style>` không thể bị sửa. Mỗi
request mặc định tối đa **2000 ký tự nguồn** và 80 đoạn
(`translation.segment_translation`, và chỉnh được cho từng job ngay trên form
tạo job — ô *Kích thước mỗi request (ký tự)*). Đoạn nào fail mãi (hoặc model
liên tục làm mất số thứ tự) sẽ được chuyển sang pipeline chunk cũ để retry dạng
plain text — job không bao giờ bị treo, và số lần retry cho mỗi đoạn là có hạn
(không lặp vô tận).

Chế độ segment **không** sinh ảnh minh họa (đặt
`translation.segment_translation.enabled: false` nếu cần).

---

## Yêu cầu

- **Python >= 3.10**
- pip packages trong `requirements.txt`

---

## Cài đặt

```bat
# 1) (khuyên dùng) tạo env
conda create -n translate-book python=3.11 -y
conda activate translate-book

# hoặc venv:
python -m venv .venv
.venv\Scripts\activate

# 2) cài dependency
pip install -r requirements.txt
```

## Cấu hình

File `config.yaml` bị **git-ignore** (chứa API key). Tạo nó từ mẫu:

```bat
cp config.example.yaml config.yaml
```

**Cách dễ nhất để điền key — form trên web:**

```bat
python -m webui.app     # mở http://127.0.0.1:5000 → tab "API Keys"
```

Trang **API Keys** hiện 1 thẻ cho mỗi provider (openai, gemini, webai, groq,
deepseek, openrouter, ollama, …). Dán key rồi bấm Lưu — ô để trống giữ nguyên
key cũ, tự động backup `.bak`. Không bao giờ phải sửa YAML tay.

### Schema provider

```yaml
openai:
  api_key: "sk-..."        # bắt buộc
  model: gpt-5.4-mini      # model mặc định (tuỳ chọn)
  models: [gpt-5.5, gpt-5.4-mini, ...]   # gợi ý dropdown (tuỳ chọn)
gemini:
  api_key: "AIza..."
  model: gemini-3.5-flash-lite
  analysis_model: gemini-3.5-flash-lite
  models: [...]
webai:
  base_url: "http://localhost:6969"   # proxy local
  model: "gemini-flash"               # forward nguyên văn lên server của bạn
# Provider OpenAI-compatible — thêm section nào cũng được, chỉ cần type
groq:
  type: openai_compatible
  base_url: https://api.groq.com/openai/v1
  model: openai/gpt-oss-120b
  api_key: "gsk_..."
deepseek:
  type: openai_compatible
  base_url: https://api.deepseek.com
  model: deepseek-v4-flash
  api_key: ""
ollama:
  type: openai_compatible
  base_url: http://localhost:11434/v1    # local, không cần key
  model: qwen3:14b
  api_key: ""
```

- `models:` là tuỳ chọn — chỉ để gợi ý dropdown; bạn có thể gõ tên model bất kỳ
  (để trống = mặc định của engine).
- Provider local (webai, Ollama) không cần key; provider cloud thiếu key sẽ hiện
  "⛔ chưa có key" ở trang API Keys và được cảnh báo trên form tạo job.

> **Lưu ý model (Gemini / WebAI):** các tên `gemini-3.*` và `gemini-2.*` cũ đã
> bị gỡ. Dùng `gemini-flash` / `gemini-pro` / `gemini-flash-lite`. Engine `webai`
> forward thẳng `webai.model` lên server local, nên đặt đúng tên server chấp nhận.

---

## Dùng qua CLI (`main.py`)

```bat
# Xem help
python main.py --help

# Dịch chapter 1..10 bằng WebAI
python main.py --engine webai --input book.epub --output book.dich.epub \
               --from-chapter 1 --to-chapter 10 --from-lang EN --to-lang VI

# Dùng model Groq (engine = tên section trong config)
python main.py --engine groq --input book.epub --output book.dich.epub

# Ghi đè model cho riêng job này
python main.py --engine groq --model openai/gpt-oss-20b \
               --input book.epub --output book.dich.epub

# Dùng Ollama local (không cần key)
python main.py --engine ollama --input book.epub --output book.dich.epub

# Preview nội dung 1 chương (không dịch)
python main.py --input book.epub --preview-chapter 3 --preview-chars 4000

# Test Discord webhook
python main.py --test-discord-webhook --config config.yaml

# Resume: bỏ qua checkpoint cũ và chạy lại từ đầu
python main.py --engine webai --input book.epub --output book.dich.epub --reset-checkpoint

# Tắt resume (luôn dịch từ đầu, không đọc checkpoint)
python main.py --engine webai --input book.epub --output book.dich.epub --disable-resume
```

Output: `<output>.epub` + `<output>.checkpoint.json` (lưu chương đã xong).

---

## Dùng qua Web UI (`webui/`)

```bat
# Cách chuẩn (khuyên dùng):
python -m webui.app

# Hoặc chạy trực tiếp file (vẫn được, code đã tự thêm project root vào sys.path):
python webui/app.py
```

Mở **http://127.0.0.1:5000**.

| Trang | Chức năng |
|-------|-----------|
| `/` | Dashboard: jobs gần đây + thư viện EPUB (nhóm theo tựa sách, badge trạng thái) |
| `/jobs/new` | Tạo job (engine + model tuỳ chọn, input/output, chapter range, lang, …). Dropdown Model hiện model *live* của provider, kèm ô **nhập model tuỳ chỉnh** + nút làm mới; fallback = `models:` trong config. |
| `/jobs/<id>` | Theo dõi log realtime (SSE) + thanh progress + nút Dừng |
| `/books` | Thư viện gom nhóm: nguồn + các bản dịch cùng tựa, badge ✅/⏳/❓/📖, lọc `?filter=done|partial|assumed|untranslated`, preview chương |
| `/config/keys` | **API Keys**: key + base URL + model mặc định; danh sách `models:` (1 dòng/model) với nút **Lấy từ nguồn**; **thêm/xoá** provider OpenAI-compatible |
| `/config/settings` | **Cài đặt (GUI)**: dịch / minh họa / consistency / Discord dạng form (YAML nâng cao vẫn ở `/config`) |
| `/config` | Sửa `config.yaml` (API key bị che, backup `.bak`), test Discord |
| `/illustrations` | Gallery ảnh minh họa đã sinh |

**Sách để ở đâu:** `var/books/` (`PYTB_BOOKS_DIR` để đổi). Sidecar
(`.checkpoint.json`, `.reader.json`, `.ann.json`, `.rules.json`) nằm cạnh sách và
đi theo sách khi bạn chuyển thư mục — nhưng checkpoint nhớ **đường dẫn tuyệt đối**
của `input`/`output`, nên chuyển sách kèm checkpoint thì phải sửa hai trường đó,
nếu không job resume sẽ coi là job mới và dịch lại từ chương 1. Một EPUB còn sót
ở thư mục code vẫn được thư viện quét (không bị ẩn đi).

**Pre-render song song với lúc dịch:** tick *TTS disk cache* ở job không còn đợi
dịch xong cả sách. Job dịch bật luôn một pool pre-render: một số engine cố định
(3) cùng rút từ một hàng đợi đoạn văn chung, và chương nào dịch xong là được đưa
vào hàng đợi ngay. Pool quét chương theo thứ tự và dừng ở chương đầu tiên chưa
dịch, nên không bao giờ chạy trước bản dịch; vì mọi engine rút chung một hàng
đợi, không engine nào ngồi chờ "chương của mình" trong khi chương khác đã dịch
xong. Resume (hoặc khởi động lại rồi resume) sẽ tạo lại pool và bỏ qua các chương
đã có trong cache, nên nó tiếp tục đúng chỗ đã dừng. Panel reader liệt kê các
chương đã cache và cho xoá từng chương.

**Dừng job:** nút Dừng dừng an toàn tại **ranh giới chương** (không ngắt giữa một
chunk đang gọi API).

**Tiếp tục job khi worker đã chết:** file trạng thái do chính worker ghi, nên khi
worker bị giết (crash, `Ctrl+C`, hoặc một tiến trình server thứ hai dùng chung
`webui/jobs`) file có thể còn "running" mà không còn gì chạy phía sau — bấm Tiếp
tục khi đó chỉ nhận *"cannot resume a running job"* mãi. Bây giờ file ghi PID của
worker, và được coi là job chết khi tiến trình đó không còn **và** cả file trạng
thái lẫn log đều im lặng quá `PYTB_JOB_STALE` giây (mặc định 180, để một lần gọi
API chậm không bị hiểu nhầm là crash); khi đó Tiếp tục sẽ tiếp quản job. Job đang
chạy thật vẫn bị từ chối, và phản hồi từ chối kèm trạng thái hiện tại để trang nào
đang giữ snapshot cũ tự cập nhật thay vì bấm lại. Trang job cũng tiếp tục poll sau
khi job kết thúc (4 s, và 15 s khi tab đang rảnh) nên job được resume từ tab khác
sẽ hiện ra.

---

## WebUI (React, cổng 5000)

Giao diện là app React/Vite/Tailwind trong `frontend/`, do Flask phục vụ trên
**cổng chính thức 5000**. Flask chỉ trả JSON (`/api/…`), file của sách và app
shell — không còn trang nào render bằng template.

```bat
cd frontend
npm install
npm run build
cd ..

python -m webui.app
```

Mở **http://127.0.0.1:5000/**.

- Có dashboard, thư viện sách, thư viện BGM, cài đặt và reader.
- Reader dùng iframe renderer hiện có, TTS/đọc aloud chạy trong React
  (preload audio `/api/tts/stream` sẵn vài đoạn phía trước), kèm tìm kiếm,
  ghi chú và cài đặt đọc.
- **Tốc độ TTS** (đo trên i5-12400, ONNX fp32): một engine đạt ~39 ký tự/giây dù
  cấp 3, 6 hay 12 thread (chênh <3% — vòng decode bị nghẽn độ trễ), nên job tạo
  trước chạy **2 engine song song** (`PYTB_TTS_WORKERS`, mặc định 2; 3 engine chỉ
  thêm ~10% mà tốn thêm ~0.7 GB RAM mỗi engine). Việc chia nằm **trong một chương** (engine A và B render các đoạn khác nhau của
  cùng chương), nên một chương cũng đã lợi: chương 2156 ký tự 99,7 s → 54,8 s
  (1,8×). Dải 2 chương: 78 s → 62 s (lần đo đó có một chương ngắn dưới ngưỡng
  1200 ký tự). Phát trực tiếp vẫn dùng một engine ấm.
  Muốn nhanh hơn nữa: `Vieneu(precision="int8")` (thư viện ghi ~3x, cần CPU có
  VNNI và phải copy thư mục `onnx_int8` ra đĩa) và `Vieneu(mode="v3nano")`
  (24 kHz, model nhỏ hơn nhiều, phát âm kém hơn).
- **Tạo trước cache giọng đọc** (Pre-render) **không kiểm tra gì khi bấm nút**: job
  nhận đủ dải chương, rồi ngay trước khi render từng chương mới xem chương đó đã
  dịch xong chưa — nếu chưa thì **chờ** job dịch chạy tới (theo dõi qua
  `<sách>.checkpoint.json`) và render tiếp. Chỉ bỏ qua chương khi đã chờ
  `PYTB_TTS_WAIT` giây mà không có tiến độ (mặc định 900). Nhờ vậy bấm render
  1→100 lúc dịch mới tới 26 vẫn đúng: render 1–26, rồi 27–100 khi bản dịch tới.
- **Manifest của cache** (`cache/tts/cache.sqlite3`): các file audio/index giữ
  nguyên (`cache/tts/<xx>/<sha1>.mp3` + `.json`, mỗi chương một cặp, đọc theo
  byte range), thêm một file sqlite làm chỉ mục. Mọi truy vấn thành một lần tra
  index thay vì quét store: tra một đoạn là một khóa `(voice, sha1)`, liệt kê
  chương là một khóa `(book, voice, chapter)`, xoá một chương là một range
  delete, còn số file/dung lượng là một dòng — nên panel mở tức thì và nút xoá
  trả lời ~3 ms thay vì ~10 s trên store 19 GB. Store tạo trước khi có manifest
  được migrate **một lần** từ các file `.json`, chạy nền (~22 s với 19 GB, chồng
  lên lúc load engine); dấu schema được ghi sau cùng nên lần chạy dở sẽ làm lại.
  Hai tiến trình server dùng chung store an toàn (WAL) — không còn chu kỳ
  refresh index 20 s hay TTL 30 s của listing.
- BGM hỗ trợ phát local, lưu âm lượng/loop, tên dài và import YouTube bằng
  `yt-dlp` + `ffmpeg` (`bestaudio`, MP3 192 kbps).
- Build output `webui/static/app/` bị git-ignore; chạy lại `npm run build` sau khi
  sửa frontend. Chi tiết dev ở `frontend/README.md`.

### Nhìn được app đang làm gì

- **Toast.** Mọi lần lưu, xoá, tiếp tục hay request lỗi đều báo kết quả trong
  một chồng toast duy nhất (`lib/toast.tsx`): góc phải dưới trên desktop, giữa
  dưới trên điện thoại. Lỗi ở lại 9 s, thành công 4 s — cái lỗi trước đây nằm
  dưới đáy form (hoặc không hiện gì) nay luôn ở trong tầm mắt.
- **Pill job đang chạy.** `components/JobPill.tsx` dùng chung query `["jobs"]`,
  hiện `tên sách · 42 %` cạnh chip offline ở **mọi trang** và bấm vào là mở job.
  Tiêu đề tab cũng mang phần trăm đó (`42 % · tên sách — Translate Book
  Manager`), nên một tab nền tự nó là đồng hồ tiến độ.
- **Thông báo desktop.** Lần đầu có job chạy, pill hiện nút chuông; sau khi cấp
  quyền, `lib/jobWatch.tsx` bắn notification khi job tới `done`, `error` hoặc
  `interrupted`, bấm vào là mở đúng job đó. Quyền được hỏi đúng một lần, ngay
  trong cú click "Bắt đầu dịch".
- **Bảng từng chương.** `GET /api/jobs/<id>/chapters` liệt kê mọi chương kèm
  tiêu đề, số ký tự, đã dịch chưa (theo checkpoint) và đã có bao nhiêu audio
  trong cache. Trang job mở thẳng vào tab này; mỗi dòng có nút **đọc chương**
  hoặc **dịch lại từ đây**.
- **Dịch từ thư viện.** Thẻ sách nguồn có nút **Dịch**
  (`/jobs/new?input=…`), và với bản dịch dở có thêm **Tiếp chương N**
  (`&output=…&from=N`) — không phải gõ lại đường dẫn tuyệt đối.

### Đưa ra ngoài LAN

App không có đăng nhập riêng; nó giả định một người dùng tin cậy trong một mạng.
Trước khi mở ra ngoài, đọc `docs/security-review.md` và đặt token:

```bash
PYTB_WEBUI_TOKEN="$(python -c "import secrets;print(secrets.token_urlsafe(24))")"   python -m webui.app
```

- Khi đó mọi request cần token. Mở `http://<host>:5000/?token=<token>` **một lần**:
  cookie để lại giữ cho SPA chạy bình thường, còn client API gửi
  `X-WebUI-Token: <token>`.
- Không đặt `PYTB_WEBUI_TOKEN` thì app vẫn từ chối client ngoài LAN (lớp bảo vệ duy
  nhất), nhưng tunnel/reverse proxy vô hiệu hoá nó vì `remote_addr` thành
  `127.0.0.1` hoặc địa chỉ cầu Docker. Nếu dùng nginx/Caddy, giữ header `Host`
  (`proxy_set_header Host $host`) để request ghi vẫn được nhận là same-origin;
  và nhớ `WEBUI_PUBLIC=1` tắt hẳn kiểm tra LAN.
- Request ghi từ site khác bị từ chối (`Sec-Fetch-Site` / `Origin`), job id được
  kiểm tra đúng định dạng id, `/images` và `/download` phân giải đường dẫn thật và
  chứng minh nó nằm trong thư mục được phép, đường dẫn job phải nằm trong dự án
  (hoặc `PYTB_JOB_ROOTS`), và `base_url`/webhook Discord không được trỏ tới địa chỉ
  link-local hay cloud-metadata (`PYTB_ALLOW_PRIVATE_ENDPOINTS=1` để bỏ qua luật
  địa chỉ nội bộ).

### Thư viện trả lời ngay

Trước đây trang thư viện tự dựng lại từ đĩa: parse từng EPUB, đếm chương, đọc
mọi checkpoint và file job rồi gom nhóm trong RAM. Với 94 file sách, lần đầu mất
**33 s**; và vì khóa cache gồm mtime của mọi `*.checkpoint.json`, một job đang
dịch xong một chương là lần vào thư viện kế tiếp lại trả giá đủ.

Nay `webui/library_db.py` giữ đúng những thông tin đó trong
`cache/library.sqlite3` (WAL, cạnh manifest TTS), theo đúng các nguyên tắc cache
TTS đã chứng minh:

- **File là sự thật, index dùng được thì dùng.** Xoá database là lần quét sau
  dựng lại; không có gì trong đó là chuẩn.
- **Quét tăng dần.** Một file chỉ được đọc lại khi `(mtime_ns, size)` đổi, nên
  cập nhật checkpoint tốn một lần đọc JSON thay vì một lần parse EPUB. File
  không đổi thì không bao giờ bị parse lại (`tests/test_library_index.py` fail
  nếu điều đó xảy ra).
- **Không request nào bị chặn.** `POST /api/library/scan` bật một thread nền rồi
  trả về ngay; khi index còn rỗng, `GET /api/library/items` trả `indexing: true`
  và trang tự poll thay vì đợi.
- **Sách không mất khi đổi tên.** `content_key` (sha1 của size + 1 MB đầu) nhận
  ra cùng một sách sau khi move, và hai file cùng nội dung được đánh dấu *Trùng*
  trên cả hai thẻ.

### Đọc trên điện thoại và máy tính cùng lúc

Vị trí đọc vốn đã lưu theo từng sách (`<book>.reader.json`, ghi qua
`PUT /api/reader/state`), nhưng mỗi trang chỉ đọc nó **một lần** rồi tiếp tục
lưu bản copy cũ: máy tính đứng ở chương 3 trong khi điện thoại đọc tới chương 9,
và lần lưu kế tiếp của máy tính (dựng từ bản copy mở từ sáng) kéo điện thoại về 3.

- **Mỗi lần ghi chỉ mang phần mình sở hữu.** `PUT` gửi `pos` và `settings`, còn
  `reader.update_state()` đọc file mới rồi merge — nên một tab mở từ sáng không
  thể xoá thứ điện thoại vừa lưu.
- **`GET /api/reader/state` trả thêm `rev`** (mtime của sidecar); reader poll mỗi
  8 s và hỏi ngay khi tab được focus lại. Revision mới với chương **xa hơn** thì
  máy này nhảy tới và báo (`Đã đồng bộ vị trí đọc từ thiết bị khác: chương 9`).
  Không bao giờ lùi theo thiết bị kia (sẽ giật lại trang vừa mở), và không áp
  dụng nếu máy này vừa được chạm trong 30 s — đang đọc dở thì không bị cắt.
- **"Đọc tiếp chương N" là vị trí đọc**, không phải chương mà bản dịch đã tới:
  thẻ sách và drawer mở đúng file reader đang đứng, đúng chương đó. Tiến độ dịch
  vẫn hiện riêng là **Tiếp chương N** (tiếp tục dịch, không phải đọc).
- Thư viện tự quét lại vị trí ở nền, tối đa 15 s một lần
  (`LibraryIndex.maybe_refresh`), nên kệ "Tiếp tục đọc" và các thẻ bám theo điện
  thoại mà không cần restart server.

Nhờ đó trang có: lọc, sắp xếp và phân trang ở server
(`GET /api/library/items?q=&status=&sort=&page=&per_page=`) với trạng thái nằm
trong URL — lọc xong bookmark được, back vẫn đúng; bấm thẻ mở drawer có danh
sách chương (`GET /api/library/books/<book_id>`) kèm link đọc từng chương;
**Tiếp tục đọc** (`/api/library/continue`) lấy từ sidecar của reader; bộ sưu tập
(`/api/library/collections`) gom sách qua nhiều trang, chọn nhiều và thêm một
request; và `GET /api/library/search?q=` tìm trong *nội dung* mọi sách bằng job
nền có báo tiến độ. Bulk dịch / bulk pre-cache cố ý không có: mỗi lượt tốn một
engine RAM.

---

## Quy tắc dịch toàn cầu — `*.rules.json`

Mỗi job có một file **rules.json** sống cạnh file output:

```
book.epub.translated.epub          ← bản dịch
book.epub.translated.rules.json    ← quy tắc: xưng hô + quan hệ + tên riêng
```

Đường dẫn tính bằng `os.path.splitext(output)[0] + ".rules.json"`
(`translator/job.py`), hoặc chỉ định thẳng qua ô **Global rules path** khi tạo
job — nhiều job / bản dịch có thể **dùng chung một rules.json** để giữ nhất
quản xuyên sách. File này **không** bị git-ignore (chỉ `*.rules.json.bak-*` bị
ignore), nên bạn có thể commit rules của một bộ sách.

### Luồng trích xuất — rules đi vào prompt dịch thế nào

1. **Phân tích chương** — trước khi dịch mỗi chương, engine gọi
   `chapter_consistency_prompt()` (`translator/engines/base.py`) yêu cầu LLM
   trả về đúng 5 mục, theo thứ tự:

   | Mục | Nội dung |
   |-----|----------|
   | `1) Characters:` | tên nhân vật (`Hán tự=Việt`), biệt danh |
   | `2) Address rules:` | xưng hô theo cặp: `A -> B: xưng/gọi` |
   | `3) Narration:` | đại từ ngôi 1/2 khi chưa rõ người nói |
   | `4) Default fallback:` | mặc định cho trường hợp mơ hồ |
   | `5) Relationships:` | quan hệ: `A -> B: bố con / vợ chồng / hàng xóm / bạn thân / thanh mai trúc mã / người yêu / đồng nghiệp / sư phụ - đồ đệ` |

2. **Merge** — `GlobalRulesManager.merge_from_analysis()` parse từng mục và ghi
   vào state. Merge **chỉ thêm, không ghi đè**: giá trị đầu tiên luôn thắng,
   giá trị sau bị bỏ qua và chỉ ghi log conflict.
3. **Lưu** — `save()` ghi lại file (UTF-8, `indent=2`); `_chapter_analyses` +
   `_analysis_hashes` giữ output thô + sha1 của từng chương, nên job restart
   tái sử dụng phân tích cũ (không tốn token phân tích lại).
4. **Inject** — `to_prompt_text(only=<nhân vật của chương>, budget=<rules_prompt_max_chars>)`
   dựng khối `<CHAPTER_RULES>`: danh sách tên → **xưng hô** → **quan hệ** →
   narration/fallback (luôn được giữ chỗ trong budget). Nhờ `only=` + `budget=`,
   sách dài tích lũy hàng chục nghìn nhân vật vẫn cho prompt gọn.

**Tên không có trong chương thì không bao giờ thành nhân vật.** Prompt phân
tích chương có một cặp ví dụ để cố định *hình thức* đầu ra, và LLM rất hay
copy nguyên ví dụ đó. Trước đây ví dụ là một cặp tên thật
(`白清夏=Bạch Thanh Hạ, 陆远秋=Lục Viễn Thu`), nên nó chui vào glossary của
**mọi** sách dịch từ đó về sau — mà glossary lại được đưa ngược vào prompt như
"nhân vật đã có", thành ra nhân vật của sách này cứ xuất hiện trong rules của
sách khác. Ba lớp chặn, đồng thời tự chữa các file cũ:

* ví dụ trong prompt giờ là placeholder `王小明=Vương Tiểu Minh`, kèm câu cấm
  copy (`translator/engines/base.py`);
* `merge_from_analysis(..., source_text=<chương>)` loại mọi tên Hán không có
  trong chương, nên phân tích không thể bịa nhân vật
  (`translator/global_rules.py`);
* `load()` tự xoá hai tên cũ (`LEGACY_PROMPT_EXAMPLE_NAMES`) khỏi file đã có
  và ghi lại, nên rules.json viết từ trước tự sạch ở lần load sau.

Muốn dọn bất kỳ tên lạ nào khác:

```bat
python tools/qa/strip_foreign_names.py --names 白清夏,陆远秋 --dry-run *.rules.json
python tools/qa/strip_foreign_names.py --names 白清夏,陆远秋 book.epub.translated.rules.json
```

Nó in ra đã xoá gì ở từng mục, backup file thành
`<file>.bak-names-<timestamp>` trước khi ghi, và phải chạy khi không có job nào
đang giữ file (job đang chạy sẽ ghi đè ở lần save kế tiếp).

### Cấu trúc file

```jsonc
{
  "characters": {
    "Bùi Duật": {
      "names": [],                                  // biệt danh / cách viết khác
      "calls": { "Thẩm Lê Sơ": "anh -> em" },       // xưng hô với từng người
      "pronouns": {},                               // đại từ theo ngữ cảnh
      "relations": {                                // QUAN HỆ — gộp trong nhân vật
        "Thẩm Lê Sơ": { "type": "người yêu", "label": "người yêu: xưng anh/em" },
        "Tạ Trường Yến": { "type": "bạn thân", "label": "bạn thân" },
        "cha của Bùi Duật": { "type": "bố con", "label": "bố -> con" },
        "Vân Hạ": { "type": "thanh mai trúc mã", "label": "thanh mai trúc mã" }
      },
      "notes": "",
      "last_seen": 229                              // chương gần nhất nhắc tới
    }
  },
  "narration_defaults": { "Bùi Duật": "tôi / cậu ấy" },
  "fallback": "tôi - người khác",
  "name_glossary": [                                // nguồn sự thật của cách viết tên
    { "canonical": "Bạch Thanh Hạ", "variants": [], "cn": ["白清夏"], "pinyin": [] }
  ],
  "name_whitelist": [],                             // dạng "không phải pinyin, giữ nguyên"
  "_chapter_analyses": { "1": "1) Characters: …" },  // output thô theo chương
  "_analysis_hashes": { "1": "sha1(nội dung chương)" },
  "_pending_names": { "Bai Qing Xia": "pinyin" }     // tên chờ bước sửa
}
```

- **Quan hệ nằm ngay trong nhân vật** (`characters.<tên>.relations`), không
  phải một mục tách rời: đổi tên nhân vật thì quan hệ đi theo, `--sanitize`
  dọn target không map được, còn xưng hô (`calls`) và quan hệ là hai sự
  thật độc lập — sửa riêng từng cái.
- `type`: nhãn nhóm quan hệ — `bố con`, `mẹ con`, `vợ chồng`, `hàng xóm`,
  `bạn thân`, `thanh mai trúc mã`, `người yêu`, `đồng nghiệp`,
  `sư phụ – đồ đệ`, `anh em kết nghĩa`, `chị em`, …
- `label`: dòng mô tả tự do đưa vào prompt. Viết chuỗi thuần cũng được,
  `"Vân Hạ": "hàng xóm"` → khi đọc file hệ thống tự chuẩn hoá thành
  `{ "type": "hàng xóm", "label": "hàng xóm" }`.

### Sửa tay rules.json

`name_glossary`, `name_whitelist` và `relations` của từng nhân vật là **phần
bạn sở hữu**: trước khi `save()`, job đọc lại file trên đĩa nếu nó vừa thay đổi
(`_refresh_user_fields_from_disk`) → sửa tay không bị job ghi đè. Muốn xoá một
quan hệ/xưng hô phân tích nhầm thì xoá ngay trong file là được; thêm nhân vật
mới kèm `relations` bằng tay cũng sống sót qua lần save kế tiếp.

### API & Web UI

- `GET /api/jobs/<id>/rules` → toàn bộ; `?chapter=5` → chỉ nhân vật (kèm
  `calls`/`relations`) + analysis của chương 5 — giữ payload nhỏ cho sách dài.
- Tab **Rules** ở trang job (`/jobs/<id>`) hiện thẻ
  từng nhân vật kèm **xưng hô** và **quan hệ**.

### Công cụ bảo trì (`names_tool.py`)

```bat
python names_tool.py                # báo cáo read-only: characters, relations,
                                    # glossary, pending, tên treo (dangling)
python names_tool.py --sanitize     # gộp tên về canonical, dọn target không map
                                    # (tự back-up rules.json.bak-*)
python names_tool.py --remerge      # phát lại toàn bộ analysis đã lưu
python names_tool.py --rename "Trương Nhữ" "Trương Như"   # đổi tên ở mọi nơi,
                                    # gồm cả khoá trong relations
python names_tool.py --variant "Trương Như" "Trương Nhu"   # ghi biến thể tên
python names_tool.py --apply        # chuẩn hoá tên trong EPUB dịch
```

---

## Cấu trúc dự án

```
main.py                  CLI entry (gọi translator.job.run_translation)
translator/
  translator.py          Translator.core: split -> translate -> ghép, retry, consistency
  global_rules.py        rules.json: từ điển nhân vật (xưng hô + quan hệ),
                         glossary tên — lưu/đọc/merge/inject vào prompt
  job.py                 run_translation(): orchestration chung cho CLI & web
                         (checkpoint/resume, illustration, discord, stats, progress_cb)
  epub_utils.py          đọc/ghi EPUB, duyệt chapter, inject manifest
  html_utils.py          split/assemble HTML, normalize <br>
  model_lister.py        lấy danh sách model live (OpenAI-compatible / Gemini / Ollama / WebAI)
  illustration.py        sinh ảnh minh họa
  discord_notifier.py    gửi Discord webhook
  engines/                TranslationEngine: openai / gemini / webai / compatible (+ base)
webui/
  app.py                 Flask server: JSON API, app shell, SSE log stream
  music.py               thư viện BGM, streaming, job import YouTube
  jobs.py                JobRegistry + Job (trạng thái, log, progress; lưu webui/jobs/)
  core_runner.py         chạy run_translation trong thread, forward log/event -> SSE
  config_store.py        đọc/ghi config.yaml an toàn (mask key + backup)
  config_schema.py       metadata form cài đặt GUI (không có trường secret)
  books.py               liệt kê EPUB, preview chương, phân loại trạng thái dịch
                         (checkpoint/job/đuôi tên) và gom nhóm nguồn + bản dịch
  static/app/            bản build frontend (git-ignore)
frontend/                source React/Vite/Tailwind cho WebUI
tests/                   unittest offline (không gọi AI)
requirements.txt         dependency
config.example.yaml      mẫu cấu hình
```

---

## Chạy test (offline, không tốn tiền)

```bat
python -m unittest tests.test_html_utils tests.test_translator \
                     tests.test_epub_utils tests.test_job_core tests.test_engines \
                     tests.test_webui tests.test_music -v
```

- `test_job_core`: chạy `run_translation` với engine giả lập + EPUB nhỏ → assert ra
  output, checkpoint, stats.
- `test_engines`: factory đa provider (openai-compatible, gợi ý model, plumbing
  `model` vào `build_engine` + checkpoint).
- `test_webui`: Flask test client + job chạy thật (engine/Discord bị stub) → assert
  sinh được EPUB; kèm test trang API Keys (lưu/giữ nguyên/không rò key).

---

## Lưu ý bảo mật

- `config.yaml`, `*.checkpoint.json`, `*.p12`, `webui/jobs/` đều bị git-ignore.
- Web UI **không có xác thực**. Chỉ chạy local. Nếu cần xa, hãy qua reverse proxy
  có auth (VPN / Tailscale / Cloudflare Access) — đừng expose trần.
- API key nằm trong `config.yaml` trên máy local; đừng commit.

---

## Khắc phục nhanh

| Triệu chứng | Nguyên nhân / fix |
|-------------|------------------|
| `ModuleNotFoundError: No module named 'webui'` | chạy `python webui/app.py` sai thư mục. Dùng `python -m webui.app` từ root. |
| Dịch chạy nhưng "sai model" | `webai.model` đang là tên cũ (`gemini-3.*`). Đổi thành `gemini-flash`. |
| Job treo / retry vô hạn | do model trả về mất thẻ HTML; code đã giới hạn retry (max 30) + fallback split. |
| Web UI không hiện log | job chạy trong thread; reload trang `/jobs/<id>` sẽ tải lại từ buffer. |
