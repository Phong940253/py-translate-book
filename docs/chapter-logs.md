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

## Đọc ở đâu

| nơi | gì |
|---|---|
| UI | trang job → bảng chương → nút log (icon `ScrollText`) mở panel ngay dưới dòng |
| API | `GET /api/jobs/<job_id>/chapters/<int:n>/log` → `{job, chapter, present, lines, text}` |
| file | `var/jobs/<job_id>.ch/<nnnn>.log` |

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
| `tests/test_links.py` | route mới phải có trong `webui/links.py` và frontend phải gọi đúng path |
