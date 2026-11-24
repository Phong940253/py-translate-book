# Vì sao webui tốn 10 GB RAM (và cách trả lại)

> Đo trên máy này (32 GB RAM, pagefile 32 GB, trần commit 63,7 GB) khi server
> `webui.app` **không ai dùng** mà vẫn giữ **9,7 GB private**. Kết luận: không phải
> rò rỉ của Flask, mà là **engine TTS**: mỗi worker pre-render là **một bản sao đầy
> đủ của model**, và trước bản vá này chúng sống mãi sau khi job xong.

## 1. Số đo

Script: `.tmp/measure_release.py` (scratch, không commit) — chạy đúng đường sản
xuất: `ENGINE` thật, `Vieneu` thật, một worker thật qua `synth_slots`.

| giai đoạn | RSS | private (commit) |
|---|---|---|
| python + `import pytb.tts` | 15 MB | 6 MB |
| + engine ấm (`Vieneu()`, load 17–19 s) | 1 125 MB | **1 448 MB** |
| + **1 worker** (`synth_slots(2)`, load 28 s) | 3 112 MB | **3 747 MB** |
| sau `release_slots()` | 1 193 MB | **1 518 MB** |

⇒ engine ấm ≈ **1,4 GB**; mỗi worker thêm ≈ **+1,9 GB RSS / +2,2 GB commit**;
`release_slots()` trả lại **~1,9 GB RSS / ~2,2 GB commit** và **giữ engine ấm**
(lần đọc sau không phải nạp lại).

Vì sao worker đắt hơn engine đầu: bản đầu còn chia sẻ trang weight đã đọc từ HF
cache, bản thứ hai có session ONNX riêng (prefill + decode + acoustic + codec) với
arena riêng, và arena của ORT **co theo câu dài nhất đã tổng hợp** rồi không trả.

## 2. Bằng chứng trên máy đang chạy

Lúc điều tra, server ở cổng 5000 giữ **9,7 GB private** và **không ai đang đọc**.
`GET /api/tts/cache/status` cho biết lý do:

```json
{"job": {"state": "running", "ch_from": 183, "chapters": 586,
         "workers": 3, "max_workers": 3, "ch_done": 0, "eta": 216398},
 "disk": {"bytes": 4156121042, "files": 1192}}
```

Một job pre-render 3 worker ⇒ **engine ấm + 3 worker = 4 bản model** ≈ 1,4 + 3×2,2
≈ **8 GB**, cộng Flask + sqlite + LRU âm thanh (64 MB) ⇒ 9,7 GB là khớp.

## 3. Bản vá

`TTSEngine.release_slots()` bỏ hết slot worker (danh sách `_slots` là nơi giữ tham
chiếu mạnh duy nhất) rồi `gc.collect()`; `TTSCacheJob.run()` gọi nó trong `finally`,
tức là **mọi** kết cục (done / stopped / lỗi) đều trả bộ nhớ:

```python
finally:
    self.finished = time.time()
    released = eng.release_slots()
    if released:
        logging.info("TTS pre-render: released %d worker engine(s), ~%.1f GB", ...)
```

An toàn vì:

- `_extra_slot()` build engine **bên trong** `_slot_lock`, nên `release_slots()`
  lấy khoá là đợi luôn engine đang load dở (không có chuyện vừa xoá vừa nạp).
- Chỉ job pre-render mới giữ slot; đọc aloud dùng engine ấm (`self._lock`) nên
  không bao giờ bị giải phóng giữa câu.
- Job sau dựng lại worker **lazily trong lúc render chương 1**
  (`_prebuild_workers`), nên không phải chờ ở thao tác của người dùng.

Đánh đổi: job kế tiếp trả lại ~28 s load cho mỗi worker. Đổi lại: server rảnh
không giữ 6,7 GB.

## 4. Test canh

`tests/test_tts_prerender.py::TestWorkerEngineRelease`

| test | canh |
|---|---|
| `test_releasing_drops_every_extra_engine_and_keeps_the_warm_one` | `_slots` rỗng sau release, engine ấm còn, `synth_slots(1)` **không** nạp lại |
| `test_releasing_an_empty_pool_is_a_no_op` | release khi không có worker → 0, không lỗi |
| `test_a_finished_job_releases_its_workers` | `run()` thật gọi release đúng 1 lần khi job kết thúc |

Chứng minh test bắt được lỗi: bỏ `eng.release_slots()` trong `finally` ⇒ test 3 đỏ;
bỏ `self._slots = []` trong `release_slots` ⇒ test 1 và 3 đỏ.

(`_FollowCase._engine` cũng được sửa để trỏ `paths.VOICES_DIR` vào thư mục tạm —
trước đó test đọc `var/voices` thật, nên số test đổi theo việc người dùng đã clone
giọng nào.)

## 5. Phần bộ nhớ còn lại (không phải rò rỉ)

- **Flask + sqlite + index thư viện**: vài chục MB; store TTS 19 GB nằm trên đĩa,
  manifest chỉ là chỉ mục.
- **LRU tổng hợp** (`_CACHE_MAX_BYTES = 64 MB`, `_CACHE_MAX_ENTRIES = 64`) — có trần.
- **ORT arena**: sau khi giải phóng worker, private còn ~1,5 GB (engine ấm + arena
  của nó). Muốn về 0 thì phải tắt server.
- Nếu `commit` vẫn cao trong khi tổng private của mọi process thấp (đã thấy: 61 GB
  commit vs 21 GB private), phần chênh là commit của kernel/driver không thuộc
  process nào — chỉ khởi động lại Windows mới trả lại.

## 6. Cách kiểm lại trên máy

```bash
# 1. start một job pre-render (panel cache trong reader) rồi xem dung lượng
curl -s localhost:5000/api/tts/cache/status | python -c "import json,sys; print(json.load(sys.stdin)['job'])"
# 2. khi job xong, dòng log sau phải xuất hiện trong var/jobs/*.log hoặc stderr:
#    TTS pre-render: released N worker engine(s), ~X GB returned
# 3. và private memory của process server phải tụt ~2,2 GB mỗi worker
tasklist //FI "IMAGENAME eq python.exe" //FO CSV
```
