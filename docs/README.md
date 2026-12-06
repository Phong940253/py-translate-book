# docs/

| file | what |
|---|---|
| [`../AGENTS.md`](../AGENTS.md) | **start here if you are an AI agent**: rules, code map, commands, traps |
| `ui-animations.md` | animation plan for the WebUI (motion library, tokens, surfaces, tests) |
| `ui-ux-proposals.md` | measured UI/UX audit of the WebUI + the 19 improvements and their commits |
| `security-review.md` | pre-publish security review: findings, evidence, fixes, remaining gaps |
| `refactor-plan.md` | structural refactor plan (5 stages), target tree and risks |
| `cleanup-large-files.md` | plan for splitting the Python files/functions that are too large (measured sizes, per-step boundaries, tests, order) |
| `cleanup-frontend.md` | same for the React app: measured sizes, the line ranges to cut on, hooks/panels to extract, the tests each step must keep green |
| `reader-experience-plan.md` | kế hoạch nâng trải nghiệm đọc: hiện trạng đo được (mất chỗ khi tải lại trang, không có % trong chương, không ETA), 13 mục P0/P1/P2 kèm file cần sửa và test canh, và danh sách thứ đã cân nhắc nhưng không làm |
| `android-offline.md` | đọc offline trên Android: vì sao `http://<lan-ip>` không có service worker, HTTPS LAN + PWA (đã làm), APK bằng Capacitor/TWA, so sánh công sức và giới hạn của offline |
| `reader-highlights.md` | vì sao highlight chập chờn trên Android (biên element, câu lặp, chờ refetch) + test canh |
| `android-auto-update.md` | **T1 đã xong, T2–T5 còn lại** — cập nhật app ngay trong app (kiểu MoMo): Android chỉ cho app hệ thống cài im lặng nên đích là *một cú bấm + một nút Cài*; route `GET /api/app/version` + `/api/app/apk/<name>` phục vụ từ `var/app/`, `PytbUpdate` (tải có resume + kiểm sha256 + `PackageInstaller`), sheet cập nhật trong UI, và các phương án bị loại (Play Store, Obtainium, device owner) |
| `android-release.md` | build/ký/cài APK release (khoá ký nằm ngoài git — phải giữ), và những gì đã kiểm trên bản 1.0 |
| `android-media-tests.md` | case kiểm đọc aloud / nhạc nền / nút tai nghe trên emulator: WebView không có `navigator.mediaSession`, `env(safe-area-inset)` = 0, cầu nối native `PytbMedia` + `--safe-bottom`, và script `tools/android/media_probe.mjs` |
| `read-aloud-background.md` | keeping read-aloud playing with the phone screen off (MediaSession, gapless queue, background prefetch, test matrix) |
| `plan-tts-chapter-parallel.md` | TTS chapter pre-render design (parallel engines, disk cache) |
| `chapter-logs.md` | per-chapter logs: why the job log cannot answer "what happened to chapter 371", where the files live, the route and its tests |
| `tts-memory.md` | vì sao webui rảnh vẫn giữ ~10 GB: mỗi worker pre-render là một bản model (số đo), và bản vá `release_slots()` trả lại 1,9 GB RSS/worker khi job xong; §7–§8 là kế toán commit (`mem_report.py`, kể cả `--pid` cho app khác như SignalRGB) |
| `tts-offline-plan.md` | tải audio TTS về máy để nghe offline, ưu tiên dung lượng: **đã làm** (Opus 24 kbps trong `.ogg`, `cache/tts-offline/`, 5 route, cache `pytb-tts-offline`, không trần dung lượng), kèm số đo 111 kbps vs 24 kbps (0,21× bundle), kiến trúc, giai đoạn và 4 bẫy codec/muxer/SW |
| `tts-custom-voices.md` | giọng đọc tự tạo từ đoạn thu (voice cloning): API, nơi lưu, vì sao mã giọng chứa digest, test, và phần chưa kiểm được vì hết bộ nhớ |
| `translation-validation.md` | dịch sót: vì sao dòng thoại ngắn (`「好。」`) lọt qua cả 4 cổng validate, hai luật mới (`_cjk_output_is_a_leak`: không có chữ Latin / dán nguyên văn nguồn / chữ Hán trong dấu thoại), cách quét offline một cuốn đã dịch, và `tools/epub/retranslate_chapters.py` để dịch lại đúng những chương đó |
| `crawl-source-repair.md` | nguồn crawl trả đoạn **sai thứ tự** (data/511279, từ chương 363): cách đo bằng `order_score`, thay bằng 69shuba với `--match-by-number`, và những gì phải sửa cùng lượt (checkpoint, cache audio, EPUB nguồn) |
| `tts-benchmark.md` | đo tốc độ TTS trên máy này: CPU fp32 vs DirectML (RX 6700 XT), vì sao "GPU batch 50–91×" là CUDA-only, và batch thật = nhiều worker process |
