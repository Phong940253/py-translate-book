# Log theo từng chương (chaplog)

## Vì sao có

`var/jobs/<id>.log` trả lời "job này đã làm gì", nhưng **không** trả lời được
"chương 371 đã làm gì":

- các dòng log **không mang số chương**, nên không lọc được theo chương;
- file bị cắt còn `MAX_DISK_LOG_LINES = 4000` dòng mới nhất
  (`pytb/registry._truncate_log`). Đo trên `重生之邻家双子初长成` (job `e4190cee`,
  670 chương, 6,2 h, 1770 call API): log còn lại chỉ phủ **03:46 → 06:14**, và chỉ
  **15/669 chương** còn dấu vết text. Chương 371: **0/101 đoạn** — mất hẳn.

## Nó là gì

`pytb/chaplog.py`: một `logging.Handler` của job được **tee** sang file của chương
đang dịch.

```
var/jobs/<job_id>.ch/0371.log
```

- `ChapterLog.select(n, title)` chạy ở event `chapter_start` (runner gọi trong
  `progress_cb`), ghi dòng đầu `--- chapter N: <title> ---`;
- `ChapterLog.clear()` chạy ở `chapter_done` và ở `finally` của worker, nên dòng
  sau khi chương đóng không rơi vào file của nó;
- trần `MAX_LINES = 4000`, cắt còn `KEEP_LINES = 3000`; API đọc tối đa
  `MAX_READ_BYTES = 512 kB`;
- mọi lỗi I/O trong module này bị nuốt (đây là file chẩn đoán — không được làm
  chết bản dịch);
- `chapter_path()` validate **job_id** lẫn số chương, vì tên job thành tên folder
  (`../../x` không dựng được path).

Chỉ job chạy **từ bản có chaplog trở đi** mới có file; job cũ không hồi tố được.

## Model I/O: prompt và câu trả lời của model

File cảnh báo trả lời "chương này bị gì". Muốn biết **vì sao** — model có dịch
sai, bỏ đoạn, hay do prompt — cần đúng thứ model đã nhận và đã trả:

```
var/jobs/<job_id>.ch/0371.io.log
```

- `pytb/logging_utils.py` có `set_text_sink(sink)`; worker cài
  `ChapterLog.write_io` vào đó (`runner._run`), và **xoá lại ở `finally`** —
  không thì job sau ghi sang file của job trước.
- Mọi chỗ gọi `log_text(...)` (mọi engine: `OPENAI_SYSTEM_PROMPT`,
  `OPENAI_USER_INPUT`, `OPENAI_OUTPUT`, `GEMINI_*`, `WEBAI_*`, `AI_RESPONSE`,
  `INPUT_CHUNK`…) tự động chuyển **nguyên văn, không cắt** sang file này. Không
  phải sửa từng engine.
- Định dạng: mỗi khối là `=== <LABEL> (<n> chars) ===` rồi nội dung, nên đọc
  được theo từng request (yêu cầu → trả lời) và theo từng lần retry.
- **Không** vào global log: `log_text` vẫn chỉ `logging.info` một bản preview
  ≤1000 ký tự, mà root logger của web đứng ở WARNING nên bản đó không tới
  `var/jobs/<id>.log`. File I/O chỉ tồn tại theo chương.
- Trần `MAX_IO_BYTES = 4 MB` / giữ `KEEP_IO_BYTES = 3 MB` (cắt theo ranh giới
  khối, có dòng `=== [older requests dropped …] ===`), để một vòng retry bệnh
  hoạn không ăn đĩa.
- Chương không dịch (cached / chưa tới) thì không có file. Job chạy **trước**
  bản này thì không hồi tố được.

## Đọc ở đâu

| nơi | gì |
|---|---|
| UI | trang job → bảng chương → nút log (icon `ScrollText`) mở panel ngay dưới dòng, có 2 tab **Cảnh báo** / **Model I/O** |
| API | `GET /api/jobs/<job_id>/chapters/<int:n>/log` → `{job, chapter, part, present, lines, chars, text}` |
| API (model I/O) | `GET …/log?part=io` → cùng shape, `part: "io"`; `part` lạ → 400 |
| file | `var/jobs/<job_id>.ch/<nnnn>.log` (cảnh báo) · `<nnnn>.io.log` (model I/O) |

`present: false` là **câu trả lời bình thường** (chương dịch sạch, hoặc job cũ),
không phải lỗi 404 — nên route trả 200 và UI nói "chương này không có log riêng"
thay vì báo đỏ. Danh sách chương (`GET /api/jobs/<id>/chapters`) có thêm
`has_log` cho từng dòng.

Xoá job (`JobRegistry.delete`) xoá luôn folder `<job_id>.ch` — log là một phần
của record, còn sách/checkpoint/rules thì không.

## Test

| test | giữ điều gì |
|---|---|
| `tests/test_chaplog.py::TestChapterLogFiles` | ghi đúng file của chương đang chọn, `clear()` ngừng ghi, từ chối số chương/job id không thành tên file, cắt còn `KEEP_LINES` |
| `tests/test_chaplog.py::TestJobLogHandlerTee` | handler của job tee sang chương đang mở và vẫn ghi job log |
| `tests/test_chaplog.py::TestChapterLogAPI` | route trả text + `lines`, chương không có log vẫn 200, job lạ 404, `has_log` trong danh sách chương |
| `frontend/tests/job-chapter-log.e2e.mjs` | bấm nút thì panel hiện đúng text, bấm lại thì đóng, chương không có log hiện câu giải thích và **không** render `<pre>` |
| `tests/test_chaplog.py::TestChapterModelIO` | sink nhận **nguyên văn** (dài hơn preview 1000), chỉ ghi cho chương đang mở, file `.io.log` đi theo job khi xoá, API trả `part=io` và `part` lạ bị 400 |
| `tests/test_chaplog.py::TestWorkerWiresTheIOSink` | chạy `_run` thật với engine có gọi `log_text` → sinh `<nnnn>.io.log` đúng nội dung, chương không dịch thì không có file, sink được gỡ sau khi job xong |
| `frontend/tests/job-chapter-log.e2e.mjs` | thêm test bấm tab **Model I/O** → gọi `?part=io` và hiện prompt + câu trả lời |
| `tests/test_links.py` | route mới phải có trong `webui/links.py` và frontend phải gọi đúng path |
