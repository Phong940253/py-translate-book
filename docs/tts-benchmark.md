# Đo tốc độ TTS: CPU, DirectML và "GPU batch"

Mục đích: trả lời câu hỏi *"tài liệu vieneu ghi GPU batch RTF 0,011–0,02 (50–91×
realtime), máy này được bao nhiêu?"* bằng số đo trên chính máy này, không phải số
của tài liệu.

## 1. Phần cứng quyết định câu trả lời

| | |
|---|---|
| GPU | **AMD Radeon RX 6700 XT, 12 GB** (WMI `Win32_VideoController`) |
| CUDA | **không có** (`nvidia-smi`: not found) |
| torch | `easyocr` env có `torch 2.12.0+cpu`; không env nào có torch CUDA |
| conda env dùng cho TTS | `translate-book` → `onnxruntime 1.30.0`, providers `CPUExecutionProvider` |
| env GPU | `F:/conda-envs/tts-dml` → python 3.13.1, `onnxruntime-directml 1.24.4`, providers `DmlExecutionProvider` |

Con số 50–91× trong tài liệu vieneu là **`vieneu.v3_turbo_serve`**: PyTorch +
CUDA graph, `batch_size` gộp các chunk đã sắp theo độ dài phoneme
(`v3turbo.py` → `_infer_chunks`). Trên Windows + AMD đường đó **không tồn tại**:
torch ROCm chỉ có trên Linux, và vieneu hardcode
`prov = ["CPUExecutionProvider"]` (`_v3_turbo_engine/onnx_runtime_lite.py:158`).
Vì vậy GPU trên máy này chỉ có thể là **ONNX Runtime DirectML**, và DirectML
không có batch engine — `batch_size` bị bỏ qua (đúng như docstring
`infer_batch`: "On CPU (ONNX) this runs sequentially").

## 2. Cách đo

Script (scratch, không commit): `.tmp/bench_tts_gpu.py`.

- provider được tiêm bằng cách bọc `onnxruntime.InferenceSession` — **không sửa
  package đã cài**, vì vieneu chốt cứng CPU provider.
- Đã xác nhận provider thật sự bật: `sess_pre/sess_dec/sess_ac/sess_codec_dec`
  đều trả `['DmlExecutionProvider', 'CPUExecutionProvider']`, nên số dưới đây
  là DirectML thật, không phải fallback im lặng về CPU.
- Cùng một env, cùng `onnxruntime 1.24.4`, cùng voice `Ngọc Huyền`,
  `backend="onnx"`, watermark mặc định → CPU và DML so được trực tiếp.
- Bài đo: 5 câu ngắn (một câu một lần, như đường phát), 3 đoạn ~300 ký tự
  (tự cắt chunk 256 ký tự), và `infer_batch` 10 text với `batch_size` 1 / 4 / 8.

## 3. Kết quả

| phép đo | CPU fp32 | DirectML (RX 6700 XT) |
|---|---|---|
| khởi động engine | 8,9 s | 10,5 s |
| warmup 1 câu (2,5 s audio) | 1,51 s — RTF **0,607** (1,65×) | 7,66 s — RTF **2,99** (0,33×) |
| độ trễ 1 câu ngắn (mean / median) | **0,84 / 0,65 s** | 4,67 / 3,67 s |
| 3 đoạn dài (~55 s audio) | RTF **0,513** (1,95×) | RTF **2,605** (0,38×) |
| `infer_batch` 10 text, bs=1 | RTF 0,504 (1,98×) | RTF 2,590 (0,39×) |
| `infer_batch` 10 text, bs=4 | RTF 0,488 (2,05×) | RTF 2,552 (0,39×) |
| `infer_batch` 10 text, bs=8 | RTF 0,490 (2,04×) | RTF 2,515 (0,40×) |

Đọc bảng:

1. **DirectML chậm hơn CPU ~5×** trên model này. Nguyên nhân là hình dạng
   động: mỗi frame decode là một lần đổi sequence length, DirectML phải dựng
   lại graph cho hình dạng mới, nên chi phí compile/upload lớn hơn hẳn phần
   tính toán (0,39× realtime ở mọi batch size — batch cũng không cứu được vì
   batched engine chỉ có ở đường CUDA).
2. **`batch_size` không có tác dụng trên ONNX**: 0,504 → 0,488 → 0,490 là
   nhiễu, không phải xu hướng. Đừng thêm tham số batch vào đường pre-render.
3. CPU fp32 đo được **1,6–2,0× realtime**, khớp với số cũ (0,55–0,62 RTF) —
   tức là cấu hình đang chạy hiện tại đã đúng.

## 4. "Batch" thật trên máy này là nhiều process

Vì mỗi engine ONNX chỉ dùng vài luồng và không batch được, thứ tự nhân
throughput là chạy song song nhiều process (đúng cơ chế pre-render hiện có:
`TTSEngine.synth_slots`). Đo 3 process CPU cùng lúc, mỗi process 5 câu ngắn
(9,0 s audio):

| | wall | audio | tốc độ |
|---|---|---|---|
| 1 process | 7,2 s | 9,0 s | 1,25× |
| 3 process cùng lúc | 7,2 s | **27,0 s** | **3,73×** |

Ba process giữ nguyên wall time → gần như tuyến tính (3 × 1,25 = 3,75 so với
3,73 đo được). Nghĩa là pre-render một chương 600 s audio: ~8 phút với 1
worker, ~2,7 phút với 3 worker. Muốn nhanh hơn nữa: thêm worker (pre-render đã
cho 1–4, `_AUTO_WORKERS_CAP`), không phải mua GPU AMD.

## 5. Batcher trên ONNX/DirectML: đã thử, và nó **không dùng được**

Câu hỏi đặt ra sau §4: batching 32/64 luồng *trên lý thuyết* nhanh hơn bao
nhiêu? Trả lời bằng hai bước: (a) đo chi phí một bước decode để biết bao nhiêu
phần là chi phí cố định (thứ batch chia sẻ được), (b) sửa graph cho có trục
batch rồi đo thật.

### 5a. Một bước decode đắt vì overhead, nên batch *phải* có lợi

Gọi lặp `vieneu_decode_step.onnx` với KV dài P, sau khi warm (ms/call):

| P | 16 | 64 | 256 | 512 |
|---|---|---|---|---|
| CPU | 13,0 | 13,3 | 14,7 | 17,1 |
| DirectML | 7,1 | 11,3 | 16,3 | 29,6 |

Khớp `T(P) = 12,9 ms + 8,27 µs × P`: ở P=256 **86% thời gian mỗi frame là chi
phí cố định**, chỉ ~2 ms là tính toán. Ngoại suy (overhead trả 1 lần/call):
batch 32 được ~14× ở P=64, ~9,5× ở P=128, ~6× ở P=256, ~3,7× ở P=512; batch 64
chỉ hơn batch 32 khoảng 1,1–1,3×. Tức là trần nằm ở **4–14×**, không phải 50×.

### 5b. Đo thật: prefill batch được, decode thì không

Graph export với batch **tĩnh = 1** (ORT từ chối thẳng: *"Got: 2 Expected: 1"*).
Sửa trục 0 của mọi input/output thành `'B'`, và 4 chỗ `Reshape` cứng
(`[1,1,12,64]`, `[1,1,4,64]` ×2, `[1,1,-1]`) thành `0` (ONNX quy ước: `0` =
"lấy lại dim đó từ input") thì graph chạy được với mọi batch. Đo, và **kiểm tra
tính đúng** bằng cách lặp cùng một input B lần (mọi hàng phải giống nhau và
giống kết quả B=1):

| graph | CPU B=1 → B=32 | DML B=1 → B=32 | đúng? |
|---|---|---|---|
| prefill | 43,5 → 34,1 ms/seq (**1,28×**) | 23,0 → 6,0 ms/seq (**3,86×**) | ✅ maxdiff 0 (DML 3e-6) |
| decode step | 15,2 → 2,5 ms/seq (**6,04×**) | 18,8 → 7,0 ms/seq (**2,69×**) | ❌ maxdiff **0,19** |
| acoustic step | 0,4 → 0,2 ms/seq (2,7×) | không chạy (DML `Add`: *parameter is incorrect*) | ❌ maxdiff **4,05** |

Con số 6× trên decode đúng với ngoại suy ở §5a — nhưng **nó tính sai**. Các
hàng trong batch không trộn vào nhau (spread giữa các hàng = 0), nhưng mỗi hàng
cho ra giá trị khác B=1. Truy tới tensor đầu tiên lệch: chính **mặt nạ nhân
quả** (`/Concat_5` → `/Reshape_3` → `/Where_output_0`, lệch đúng 1,0 tức 0↔1 bị
lật). Mask trong graph được dựng bằng `Shape`/`Reshape` **giả định batch = 1**,
nên khi B>1 nó so sánh sai trục và đổi cả pattern attention.

Kết luận: **không có đường tắt "sửa dim là batch được"**. Muốn batch thật phải
export lại từ model torch với batch động + **attention mask là input**, rồi
left-pad theo bucket và xử lý EOS từng hàng — đúng những gì
`v3_turbo_serve/{batched_backbone,batched_acoustic,fused}.py` làm, và chúng cần
torch/CUDA.

### 5c. Kể cả batch được thì DirectML vẫn thua

Ở B=32, decode trên DML là 7,0 ms/seq còn CPU là 2,5 ms/seq — **CPU batched
nhanh hơn DML batched 2,8×**. DML chỉ thắng ở prefill (3,86×), mà prefill là
~50 ms trên một đoạn vài chục giây audio, tức phần không đáng kể. Nên batch
không cứu được DirectML; nó chỉ xác nhận lại §3.

Ghi chú tái lập: cần gói `onnx` để sửa graph. Đã cài tạm vào env `tts-dml` rồi
**gỡ và trả `protobuf` về 5.29.6** (onnx 1.23 đòi protobuf ≥ 6.31, xung đột với
`grpcio-status` của env) — env đã về đúng trạng thái ban đầu. Script đo nằm ở
`.tmp/` (scratch, không commit): `bench_decode_step.py`, `make_batched_onnx.py`,
`patch_reshape.py`, `bench_batched_graphs2.py`, `check_rows.py`,
`find_divergence.py`.

## 6. Kết luận

- Con số 50–91× là **CUDA-only**; muốn nó thì phải có NVIDIA + torch CUDA, máy
  này không có và không giả lập được.
- Trên RX 6700 XT, DirectML là **đường chậm hơn**, không phải đường nhanh hơn:
  đừng bật `onnxruntime-directml` cho TTS.
- Batch trên ONNX **không bật được bằng sửa graph**: mask nhân quả bị nướng ở
  batch=1, sửa dim thì chạy nhưng ra số sai (và DML còn không chạy nổi graph
  acoustic batched). Trần 4,5–6× trên CPU là thật nhưng chỉ tới được bằng cách
  export lại model — không đáng so với việc thêm worker.
- Đòn tăng tốc thực tế: **nhiều worker process** (gần tuyến tính tới 3 process
  đo được) và có thể thử `precision="int8"` (vieneu: nhanh ~3×/frame nhưng cần
  CPU VNNI để không méo tiếng) — chưa đo, chưa bật.
