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

## 5. Kết luận

- Con số 50–91× là **CUDA-only**; muốn nó thì phải có NVIDIA + torch CUDA, máy
  này không có và không giả lập được.
- Trên RX 6700 XT, DirectML là **đường chậm hơn**, không phải đường nhanh hơn:
  đừng bật `onnxruntime-directml` cho TTS.
- Đòn tăng tốc thực tế: **nhiều worker process** (gần tuyến tính tới 3 process
  đo được) và có thể thử `precision="int8"` (vieneu: nhanh ~3×/frame nhưng cần
  CPU VNNI để không méo tiếng) — chưa đo, chưa bật.
