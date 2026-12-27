# tools/ — script tiện ích tái sử dụng

Các script làm trong lúc tìm truyện / crawl / QA (trước đây nằm trong thư mục temp)
đã được chuyển về đây để tái sử dụng.

Python: `C:\Users\phong\.conda\envs\translate-book\python.exe`

> Lưu ý: một vài script còn hardcode đường dẫn cũ (temp, data/…) — nhớ chỉnh khi dùng lại.

## yt/ — YouTube

| script | việc |
|---|---|
| **yt_video_info.py** | **script chính**: title / description / transcript / comment qua innertube (không cần cookie): `python yt_video_info.py <url> --pages 5 --transcript --out report.txt` |
| yt_desc.py | lấy description từ watch page (regex `shortDescription`) |
| yt_comments.py | comment qua extractor của yt-dlp (cần `yt_dlp`) |
| yt_transcript.py | transcript qua innertube `get_transcript` |
| yt_captions.py / yt_captions2.py | liệt kê caption track + fetch |
| yt_tactiq.py / yt_ytt.py | thử API bên thứ ba (tactiq / youtubetotranscript) |
| parse_vtt.py / parse_vtt2.py | đọc file .vtt đã tải → text |
| at_ts.py | trích caption quanh một mốc thời gian, tìm họ tên |

## fanqie/ — 番茄小说 (fanqienovel.com)

| script | việc |
|---|---|
| **fanqie_probe.py** | **script chính để tìm truyện**: search bằng Chrome thật (Selenium) → lấy book_id → enrich qua `/page/{bid}` (metadata sạch, không bị obfuscate): abstract, chapter list… |
| fanqie_search.py | search + dump text/screenshot (font trang render đúng chữ) + bắt XHR API (`search_book/v1`) |
| decode_fq.py | decode ký tự PUA trong reader page bằng `crawler/fanqie_pua_map.json` |
| qa_fanqie.py | QA raw crawl: PUA sót, watermark, chương dài bất thường |
| match_glyphs.py / match_any.py / fix_map.py / adjudicate.py | bộ dựng lại font map khi fanqie đổi obfuscation (cần font `fqfont.otf` tải từ `@font-face` trang reader + font CJK tham chiếu) |

## legado/ — quét tìm truyện qua book-source (legado)

| script | việc |
|---|---|
| legado_prep.py | tải các bộ source collection → `legado_sources_clean.json` (đã có sẵn, ~15MB) |
| legado_sweep.py | quét tên truyện/keyword qua toàn bộ nguồn → `legado_hits*.json` |
| legado_phase2.py | fetch lại các hit, tìm entry thật (tên trong anchor hoặc theo tác giả) |

## mirrors/ — nguồn truyện lẻ & xử lý text

| script | việc |
|---|---|
| wbp_clean.py | module làm sạch text wenxuebook (junk, ký tự lạ) + validate |
| assemble_tail.py | ghép các chương cuối từ wenxuebook đã làm sạch vào raw (dùng `wbp_clean`) |
| check_tail.py | so text site vs archive: khác ký tự, pattern rác |
| crawl_n543.py | crawl các chương thiếu của một sách fanqie (7525855186523262014) |
| **crawl_mianhuatang.py** | **crawl bộ mới từ mirror mianhuatang/haokanshuba**: TOC + chương có `#chaptercontent` (partial) và `var c` (phần mã hoá); tự theo trang `_2.html`, batch decode bằng Node, lọc quảng cáo, build raw + EPUB. Ví dụ: `python tools/mirrors/crawl_mianhuatang.py --bid 1327709 --book /book/6vk4/` |
| **mht_decode.js** | driver Node gọi `php_decrypt_js` của site để giải mã batch `var c` → JSON; `crawl_mianhuatang.py` gọi tự động |
| **fill_from_ixdzs.py** | bù các chương thiếu/ngắn từ mirror ixdzs vào workdir đã có `chapters.json` (giữ nguyên thứ tự/tên chương, cập nhật `progress.json`). Dùng khi archive Fanqie thiếu phần cuối hoặc reader page chỉ trả preview: `python tools/mirrors/fill_from_ixdzs.py --workdir data/<bid> --bid <ixdzs_bid> --from 1396 --to 1441` |
| **fill_from_piaotia.py** | như trên nhưng từ mirror piaotia.com (PT文学) — ánh xạ chương **theo tiêu đề** (số thứ tự lệch nhau giữa site), tự lọc nav/ad/junk `<)))>` chống copy, `--dry-run` kiểm tra mapping trước. Dùng cho sách xszj bị decoy: `python tools/mirrors/fill_from_piaotia.py --workdir data/383110 --from 25 --to 231` |
| **crawl_shu69_into.py** | bù/crawl lại chương của một workdir đã có từ 69shuba (Cloudflare → Chrome `crawler/shu69.py`). Ghép TOC 2 nguồn **theo vị trí** vì ordernum đuôi lệch nhau và 69shuba cắt tiêu đề dài; tự bỏ qua chương sạch, thay chương rác, lọc watermark, `--rebuild-only` tái EPUB. Ví dụ: `python tools/mirrors/crawl_shu69_into.py --bid 133322 --shu-bid 45673 --from 81 --force` |
| **apply_official_meta.py** | lấy TOC chính thức từ API Zongheng, thay tiêu đề chương mirror bằng tiêu đề gốc, thay chương thiếu/sai bằng text ixdzs8 (JS challenge đơn giản), cập nhật `parts/` để `--rebuild-only` tái tạo đúng |
| decode_dn.py | decode chapter HTML daily-novel.net (`icon-NN` → ký tự) |
| probe_zongheng_toc.py | probe TOC Zongheng bằng Chrome (dự phòng; API `bookapi.zongheng.com/api/chapter/getChapterList` thường đủ) |
| xszj_*.py | probe/kiểm tra nguồn 小说之家 (xszj.org): cấu trúc trang, watermark, ghép câu ở mối nối trang… |
| **purge_decoy.py** | xóa raw file bị **decoy Qidian** ("我是一个失败者…" chống ăn cắp, xszj serving cho batch cid cũ) + gỡ key tương ứng khỏi `progress.json`. Hardcode bộ vị trí rác theo sách (383110: `{25,33,44} ∪ {54..231}`) — chỉnh lại khi dùng cho sách khác, chạy trước khi fill. Mặc định chỉ xem trước, thêm `--apply` để xóa; `--workdir` chọn thư mục |

## waf/ — vượt WAF / captcha

| script | việc |
|---|---|
| waf_browser.py | giải captcha GOEDGE (wenxuebook) trong Chrome thật, lưu cookies + html |
| waf_session.py | như trên — INTERACTIVE: người dùng tự kéo captcha trong cửa sổ Chrome |
| waf_chain.py | fetch theo chuỗi `next_url`, giải captcha thủ công |
| waf_solver.py | giải captcha ảnh bằng rapidocr, giữ session |
| ezksw_solve.py | ezksw.org (nguồn này nay đã chết) |
| cn_proxy_hunt.py | tìm proxy TQ để gọi API nội dung fanqie |

## epub/ — hậu kỳ cho epub đã dịch

| script | việc |
|---|---|
| polish_epub.py | post-polish epub (đọc/ghi theo checkpoint) |
| **migrate_names.py** | **migration tên**: áp map `OLD=>NEW` (dài trước) lên text EPUB đã dịch, backup `.bak-namefix-*`, dry-run mặc định: `python tools/epub/migrate_names.py --epub PATH --map-file tools/epub/name_maps/<bid>.json [--apply]` |
| patch2.py | micro fixes vòng 2 |
| fix_book5_body.py | viết lại tên tiếng Trung còn sót trong `<body>` (một lần, book 5) |

Map tên theo bộ nằm trong `tools/epub/name_maps/<bid>.json` (vd.
`7425931583963548734.json`: Thẩm U / Lạc Thanh Hàn / Trình Lâm Lâm + các tên bị model dính chùm).

## qa/ — phân tích transcript / tên nhân vật

| script | việc |
|---|---|
| names.py, names2.py, names3.py | tìm ứng viên tên nhân vật trong transcript tiếng Việt |
| context.py, context2.py, ctx.py | xem ngữ cảnh quanh tên / quanh codepoint PUA tranh chấp |
| intros.py | tìm đoạn giới thiệu tên nhân vật |
| title_and_end.py | tìm đoạn nhắc tên truyện + kết truyện |
| qa_336003.py | QA raw sách 336003 |
| **qa_scan.py** | QA raw crawl tổng quát: đếm file vs TOC, thiếu chương, watermark, junk site, body quá ngắn, nhóm **duplicate body** (bắt decoy — cả 181 chương rác trùng nhau thành 1 group): `python tools/qa_scan.py data/383110` (exit 1 nếu có problem) |
| check_rules_book1.py | kiểm tra rules đã áp cho book 1 |
