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

## 7. Vì sao `commit` lớn hơn tổng private của mọi process

"Commit" của Windows là **mọi trang đã `MEM_COMMIT` trên toàn hệ thống**, không
phải tổng RAM các app đang dùng. Nó gồm: private bytes của process + paged/nonpaged
pool + kernel stack & page table + session space + **section có backing pagefile**
(mmap/`shared_memory` còn handle) + các cấp phát của driver (kể cả aperture GPU).

Số đo hai thời điểm trên máy này:

| | trước restart | sau restart |
|---|---|---|
| commit đã dùng / trần | **61 389 / 65 277 MB (94 %)** | **33 364 / 65 277 MB (51 %)** |
| tổng private các process | 21 443 MB | 22 956 MB |
| kernel pool (nonpaged + paged) | 2 863 MB | 1 718 MB |
| **không thuộc process nào** | **≈ 37 000 MB** | **≈ 10 400 MB** |
| pagefile đang dùng | 540 MB (đỉnh 1 467) | — |

Tổng private **tăng** sau restart (có job TTS mới) mà commit **giảm 28 GB**, nên
28 GB đó không nằm trong process nào đang sống: đó là charge còn treo ở kernel/
driver/section và chỉ khởi động lại mới trả lại. Ứng viên khớp với lịch sử máy này:

- các lần chạy TTS **bị kill giữa lúc nạp model** (`bad allocation` vì hết commit,
  job bị dừng, script thử nghiệm bị ngắt) — section backing pagefile chỉ được giải
  phóng khi handle cuối cùng đóng, nên một process chết không trả lại ngay;
- driver GPU (card 12 GB) giữ aperture/shared segment;
- pagefile chỉ dùng 0,54 GB trong khi commit 61 GB ⇒ phần lớn charge **chưa bao giờ
  ghi ra đĩa** — đúng kiểu "đặt chỗ nhưng không dùng", nên máy vẫn chạy nhưng
  không cấp thêm được 1,5 GB liền mạch cho ONNX.

Đo lại bất cứ lúc nào:

```bash
$PY tools/qa/mem_report.py          # commit, pool, tổng private, phần không thuộc process, top 10
$PY tools/qa/mem_report.py --top 20
```

Lưu ý khi đọc: process được bảo vệ (System, một phần service/AV) không cho
`PROCESS_VM_READ` nên không nằm trong danh sách và trong tổng — dòng
"unattributed" vì thế luôn cao hơn phần kernel thật một chút.

## 8. Một app khác trên máy cũng ăn commit: SignalRGB 2.5.86

Câu hỏi "vì sao một app quản lý RGB lại ngốn commit" có câu trả lời đo được, và nó
**không phải** do webui của repo này:

```bash
$PY tools/qa/mem_report.py --top 3 --pid 25484
```

| chỉ số của `SignalRgb.exe` (pid 25484, 2.5.86) | giá trị |
|---|---|
| commit (private bytes) | **13 817 MB** |
| working set (thực sự nằm trong RAM) | **880 MB** — tức **6 %** của commit |
| private region | 13 743 MB / 23 278 vùng, **6 379 cấp phát** rời (lớn nhất 199 MB) |
| mapped / image | 790 MB / 764 MB |
| pagefile toàn máy đang dùng | 1 164 MB (4 %) — trong khi commit 56,9 GB |
| uptime process | **30,7 h** (start 2026-11-25 04:07) |

Đọc ra ba điều:

1. **Đây là commit, không phải RAM.** 13,8 GB được *đặt chỗ*; 12,9 GB trong đó
   chưa từng bị ghi (pagefile chỉ 4 %, working set 880 MB). Nhưng Windows vẫn
   tính nó vào trần `RAM + pagefile` = 65,3 GB trên máy này, nên **hệ thống hết
   commit trước khi hết RAM** — đúng lúc RAM còn 11 GB trống.
2. **Nó tăng dần, không phải một pool cố định.** Lấy 6 mẫu cách nhau 60 s:
   14 513 → 14 546 MB ⇒ **~7 MB/phút** (0,4 GB/giờ, từng mẫu dao động 6–11
   MB/phút); 13,8 GB sau 30,7 h khớp đúng mức đó. Đây là **rò rỉ đã được báo cho
   đúng bản 2.5.86** (`Private Bytes` tăng ~6–7 MB/phút, working set phẳng,
   restart trả lại hết — forum.signalrgb.com thread 10388; bản 2.5.72 thread 9937
   từng lên 48 GB và làm `dwm.exe` chết với `STATUS_COMMITMENT_LIMIT`).
3. **Vì thế nó là ứng viên số một khi ONNX ném `bad allocation`** dù RAM còn
   nhiều: `SignalRgb.exe` (13,8 GB) + `python.exe` webui (10,4 GB) đã là 24 GB
   trong 56,9 GB commit; thêm một worker pre-render nữa là chạm trần.

Cách xử lý, theo thứ tự đã kiểm:

- **Restart SignalRGB** (menu tray → Quit → mở lại): trả lại toàn bộ phần đã rò,
  giữ được vài chục giờ (cả hai thread đều xác nhận restart là cách duy nhất
  lấy lại; **chưa restart trong lượt đo này** vì app đang chạy trên máy user).
- Trước khi chạy job pre-render nặng thì thoát nó — rẻ hơn tăng pagefile.
- Nếu cần chạy lâu: tăng pagefile (F: còn 304 GB) hoặc cập nhật bản mới/báo lỗi
  kèm log ở `%localappdata%/VortxEngine/app-<ver>/Signal-x64/Logs/`.
- **Đừng** kết luận "webui rò rỉ" từ con số commit: so working set (880 MB) với
  commit (13,8 GB) trước, rồi mới tới `--pid`.

`--pid` in thêm phần "untouched"; ngưỡng im lặng là 256 MB để process nhỏ không
bị một dòng thừa.
