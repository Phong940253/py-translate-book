# AGENTS.md — hướng dẫn cho AI agent làm việc trong repo này

> Đọc hết file này **trước khi** sửa code. Nó ghi những thứ đã tốn tiền/thời gian
> để học: chỗ nào là nguồn sự thật, cái gì không được đụng, và cách kiểm chứng.
>
> Ngôn ngữ: **code/comment/commit message = tiếng Anh**, trao đổi với user và tài
> liệu trong `docs/` = tiếng Việt. Comment giải thích *vì sao*, không giải thích
> *cái gì*.

---

## 1. Đọc gì trước khi làm

| File | Vì sao |
|---|---|
| `AGENTS.md` (file này) | luật + bản đồ code |
| `docs/README.md` | danh mục tài liệu còn lại |
| `docs/refactor-plan.md` | cấu trúc đích, 5 giai đoạn (đã xong), nợ kỹ thuật còn lại |
| `docs/security-review.md` | F1–F7: 6 lỗi đã đóng, F7 (rate limit) chưa làm |
| `docs/ui-ux-proposals.md` | backlog UI/UX đã đo, P0/P1/P2 |
| `docs/android-auto-update.md` | **kế hoạch** cập nhật APK ngay trong app; Android không cho app sideload cài im lặng, đích là 1 cú bấm + nút Cài |
| `docs/ui-animations.md` | kế hoạch animation (thư viện `motion`, token, bề mặt, test) |
| `README.md` / `README.vi.md` | cách chạy app |

Nếu kiến trúc trong plan khác code hiện tại: **code là sự thật**, sửa plan trong
cùng commit.

---

## 2. Bản đồ code (sau refactor)

```
apps/translate.py        CLI dịch sách (entry point `pytb`)
src/pytb/                DOMAIN — tuyệt đối không import flask
  paths.py               nơi duy nhất trả lời "file này ở đâu"
  config.py registry.py runner.py job.py diff.py checkpoint.py
  translator.py          class Translator = 4 mixin
  translate/             segments (mặc định) · chunks (legacy) · repair · names · common
  rules/                 text (thuần chữ) · store (file+tên) · prompt · analysis
  global_rules.py        shim tái xuất `rules/`
  tts/                   split · cache (bundle + SQLite manifest) · engine (Vieneu ONNX)
                         offline = pack Opus 24 kbps/chương để tải về máy
                         voicestore + voices = giọng clone từ file người dùng
  segmenter.py           đánh số segment + parse output
  calque.py              bắt Hán-Việt "đọc theo âm" (sai nghĩa)
  engines/               adapter model (openai-compatible, gemini, webai…)
webui/                   LỚP WEB (Flask) — nơi duy nhất được import flask
  api/app_update.py      phát hành APK: /api/app/version + /api/app/apk/<name>
  voices.py               blueprint /api/tts/voices/custom (giọng tự tạo)
  app.py                 170 dòng: create_app() + guard + register_all()
  api/                   blueprint: jobs library reader books config misc (+music)
                         tts_offline.py = 5 route tải audio offline (manifest/build/status…)
  guards.py safepaths.py outbound.py runtime.py services.py links.py
  reader.py              shim: reader_page · reader_book · reader_state · reader_anns
  books.py library_db.py music.py lookup.py i18n.py config_schema.py
  static/app/            build của frontend (git-ignored)
crawler/                 crawl truyện Trung → EPUB thô (6 nguồn)
tools/                   script dùng một lần: mirrors/ fanqie/ epub/ qa/ waf/ yt/ legado/
  android/release_manifest.py   publish APK -> var/app + release.json (hook build)
  android/screenoff_probe.mjs    tắt màn hình rồi đo playhead native có tiến không
  android/update_probe.mjs       chạy thử PytbUpdate: tải + cài bản mới
  android/tts_nav_probe.mjs      next/previous liên tiếp: chỉ một giọng đọc
frontend/                React + Vite (UI duy nhất)
  src/fonts.css + public/fonts/  29 font đọc (`.woff2`, OFL) — **sinh ra** bởi
                         `tools/fonts/build_fonts.py`; cùng script đó ghi
                         `public/fonts/reader.css` cho iframe
tests/                   695 test unittest (KHÔNG phải pytest)
var/                     runtime data (git-ignored): jobs/, cache/, books/
data/<bid>/              workdir crawl: chapters.json, progress.json, raw/NNNN.txt
```

**Shim tương thích** (đừng xoá khi chưa grep xong): package `translator/`,
`webui/{jobs,core_runner,diff_utils,config_store}.py`, `main.py`, `names_tool.py`.
~90 script trong `tools/` và 40 module test vẫn import đường dẫn cũ.

---

## 3. Luật bất khả xâm phạm (đã có test canh, nhưng đừng thử)

1. **Không kill process đang nghe cổng 5000.** User đang dùng nó. Muốn smoke test:
   ```bash
   WEBUI_HOST=127.0.0.1 WEBUI_PORT=5058 python -m webui.app
   ```
   Process cũ giữ module cũ trong RAM → hành vi khác code mới. Đó là lý do phải
   test ở port khác, không phải lý do để kill nó.
2. **Không `mv`/xoá cache TTS** (`cache/tts`, ~19,5 GB / ~2 300 bundle). Muốn đổi
   vị trí: sửa hằng số trong `paths.py`, giữ fallback đọc folder cũ. Xoá
   `cache/library.sqlite3` thì index tự dựng lại, **nhưng mất bộ sưu tập** (collections
   chỉ nằm trong file này) — sao lưu trước.
3. **`import pytb` không được kéo flask vào.** `webui/` được import `pytb`, không
   bao giờ ngược lại (trừ lazy import trong `pytb/runner.py`, có chủ đích).
4. **`PROJECT_ROOT` chỉ được định nghĩa trong `src/pytb/paths.py`** (test AST canh).
5. **Không đưa HTML vào prompt model.** Chế độ segment (mặc định) gửi text đánh
   số `**1** …`; model không bao giờ thấy tag. Opt-out: `translation.segment_translation.enabled: false`.
6. **Validate trước khi ghi**: thiếu/thừa/trùng segment, đoạn bị cắt → retry theo
   id, handoff sau 2 lần bị từ chối. Không bao giờ ghi file khi validate fail.
7. **Ngân sách 20% CJK là *per segment*** — không phải per chương, không per chunk.
8. **Xoá job = quên record**, không xoá book/checkpoint/rules/audio.
9. **Check path phải `realpath` + `os.path.commonpath`** — không `startswith`.
10. **Job id là tên file → validate 2 lần**: ở HTTP (`_job_id_gate`) và trong
    `JobRegistry` (`JOB_ID_RE`).
11. **`.tmp/` là scratch, git-ignored** — không commit script tạm.
12. **Commit phải `--no-gpg-sign`** (máy này không ký được):
    ```bash
    git commit -q --no-gpg-sign -F .tmp/msg.txt
    ```

---

## 4. Lệnh chuẩn

```bash
PY=/c/Users/phong/.conda/envs/translate-book/python.exe   # Windows + git-bash
cd /f/learning/py-translate-book

# test toàn bộ (695 OK, 1 skip là mức bình thường)
$PY -m unittest

# một module test
$PY -m unittest tests.test_translator -v

# ratchet chất lượng: fail nếu một chỉ số TĂNG; giảm thì chạy --write để khoá lại
$PY tools/qa/hygiene.py

# "máy hết RAM dù không mở gì": commit vs private của process vs kernel
$PY tools/qa/mem_report.py --top 10
$PY tools/qa/hygiene.py --write

# đọc aloud: bấm next/previous liên tiếp, đòi đúng một giọng (trần 90 s)
node tools/android/tts_nav_probe.mjs --chapter 673 --presses 4

# đọc aloud khi tắt màn hình: playhead native có tiến trong lúc ngủ (cần app + server)
node tools/android/screenoff_probe.mjs --seconds 60

# toàn màn hình trên app: dải status bar có thật sự mất chỗ không (cần một chương đang mở)
node tools/android/fullscreen_probe.mjs

# publish APK cho app tự cập nhật (build hook đã tự chạy; đây là bản tay)
$PY tools/android/release_manifest.py [--apk <path>] [--print]

# QA bản dịch: marker rò + đoạn bị cắt (exit 1 = có lỗi)
$PY tools/qa/scan_segment_markers.py out.epub [src.epub]

# frontend: build vào webui/static/app/ rồi test
cd frontend && npx tsc --noEmit && npm run build
node --test --test-force-exit frontend/tests/*.test.mjs   # 115 unit test, ~0,4 s
npx vite preview --port 4173 --strictPort    # cho e2e Playwright
node --test --test-force-exit --test-concurrency=4 frontend/tests/*.e2e.mjs
# 81 test / 80 pass / 1 skip, wall 85 s (đo 2026-11). Không dùng `timeout`.
# (2 fail = AudioLines; xem §11)

# smoke server mới (KHÔNG đụng cổng 5000)
cd .. && WEBUI_HOST=127.0.0.1 WEBUI_PORT=5058 $PY -m webui.app
for p in /health /api/bootstrap /api/jobs /api/library/items /api/tts/cache/status; do
  printf "%s %s\n" "$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:5058$p")" "$p"
done

# crawl truyện (xem §7)
$PY -m crawler.crawl --bid 546610 --limit 2
$PY -m crawler.crawl --bid 546610 --from 1 --to 50 --title "Tên gốc"
$PY -m crawler.crawl --bid 546610 --rebuild-only      # offline: dựng EPUB từ raw
```

**Luật APK (bắt buộc):** build release xong là APK **tự copy sang
`F:/Dropbox`** — chỗ user lấy file để cài lên điện thoại. Việc copy nằm trong
`frontend/android/app/build.gradle` (`doLast` của `assembleRelease` gọi
`copyApkToDropbox`), nên **không có lệnh tay nào** cần nhớ; đổi thư mục thì
truyền `-PapkDropboxDir=<path>`. `assembleRelease` là task vòng đời (không có
output) nên lần nào gọi cũng chạy ⇒ copy luôn xảy ra; **đừng** đổi sang
`finalizedBy`, finalizer chạy cả khi build **thất bại** và sẽ copy APK cũ sang
Dropbox y như bản mới. Copy không xoá bản cũ (`py-translate-book-*.apk` nằm song
song để lùi phiên bản).

Ghi chú môi trường: **không có pytest**, **không có ruff/mypy** → dùng `unittest`
và `tools/qa/hygiene.py`. `python -c "import pytb"` cần `sys.path.insert(0, "src")`
chỉ vì `-c` không bootstrap như `webui`/`tests`/`apps`.

---

## 5. Quy trình làm việc (vòng lặp đã dùng suốt repo này)

1. **Đọc trước khi sửa**: `read` file thật, `grep` call site, đừng suy từ tên.
2. **Sửa nhỏ, một mục đích**. Refactor thì "move only", không trộn feature.
3. **Chạy đúng test của vùng đó**, rồi `python -m unittest` toàn bộ.
4. **Kiểm cái user sẽ thấy**: mở app ở 5058, `curl` route, hoặc chạy script —
   không chỉ nói "đã sửa".
5. **Cập nhật tài liệu** nếu đổi hành vi/kiến trúc (`docs/*.md` trong cùng commit).
6. **Commit** message tiếng Anh, mô tả *vì sao* + số đo (test pass, kB bundle, ms).

Trước khi nói "xong": nêu rõ cái gì đã kiểm, cái gì chưa. Không bao giờ kết thúc
turn bằng mỗi kế hoạch.

---

## 6. Bản đồ "muốn đổi X thì sửa ở đâu"

| Muốn đổi | Sửa | Test canh |
|---|---|---|
| Cách gọi model / prompt dịch | `src/pytb/translate/*`, `engines/` | `tests/test_translator.py`, `test_segments.py` |
| Luật tên nhân vật / pinyin | `src/pytb/rules/*`, `src/pytb/calque.py` | `test_global_rules.py`, `test_hanviet_calque.py`, `test_rules_cleanup.py` |
| Chia segment / parse output | `src/pytb/segmenter.py` | `test_segments.py`, `tools/qa/scan_segment_markers.py` |
| TTS / cache audio | `src/pytb/tts/{split,cache,engine}.py` | `test_tts_cache_manifest.py`, `test_tts_prerender.py`, `test_webui_tts_*.py` |
| Audio offline (tải về máy) | `src/pytb/tts/offline.py`, `webui/api/tts_offline.py`, `frontend/src/lib/offlineAudio.ts`, `frontend/src/features/reader/audio/chapterSource.ts`, `panels/TtsPanel.tsx` | `test_tts_offline.py`, `test_webui_tts_offline.py`, `offline-audio.test.mjs`, `reader-offline-audio.e2e.mjs`, `swOffline.test.mjs` |
| Giọng đọc tự tạo (clone) | `src/pytb/tts/{voicestore,voices}.py`, `webui/voices.py`, `frontend/src/features/voices/` | `test_tts_voicestore.py`, `test_webui_tts_voices.py`, `voices-clip.test.mjs` |
| Thêm/bớt font đọc | manifest trong `tools/fonts/build_fonts.py` → chạy lại script (sinh `frontend/src/fonts.css` + `frontend/public/fonts/reader.css`), rồi thêm tile trong `frontend/src/features/reader/fonts.mjs` | `reader-fonts.test.mjs`, `reader-font.e2e.mjs`, `test_the_chapter_document_links_its_own_font_stylesheet` |
| Đọc EPUB, mục lục, chương | `webui/reader_{page,book}.py` | `test_webui_reader.py` |
| Vị trí đọc / highlight | `webui/reader_{state,anns}.py` | `test_webui_reader.py` |
| Nhớ chỗ trong chương, tiến độ, ETA | `frontend/src/features/reader/hooks/useReaderScroll.ts`, `lib/readerProgress.mjs` | `reader-scroll-memory.e2e.mjs`, `reader-progress.test.mjs` |
| Ghim đoạn (bookmark) | `hooks/useReaderBookmarks.ts`, `webui/reader_state.merge_bookmarks` | `reader-bookmarks.e2e.mjs`, `test_webui_reader.py` |
| Đọc lại đúng câu (TTS resume) | `lib/ttsTimeline.partSeconds`, `audio/useChapterBundle.ts`, `useReaderTts.ts` | `tts-timeline.test.mjs`, `reader-tts-resume.e2e.mjs` |
| Cache tra cứu | `webui/lookup.py` (`CACHE_*`, `refresh`) | `test_webui_reader.py` (2 test cache) |
| Thư viện (grid, lọc, index) | `webui/{books,library_db}.py` | `test_library_index.py`, `test_webui_library.py` |
| Route/API | `webui/api/*.py` | `test_webui_*.py`, **`test_links.py`** |
| Log theo chương | `src/pytb/chaplog.py` + handler trong `runner.py` | `test_chaplog.py`, `job-chapter-log.e2e.mjs` |
| Gọi API từ React | `frontend/src/lib/api.ts` | `test_links.py` (nó bắt được route lệch) |
| UI/UX | `frontend/src/**`, `src/index.css` | `tsc`, `node --test frontend/tests/*.test.mjs`, `*.e2e.mjs` |
| Animation | `frontend/src/lib/motion*.ts(x)`, `frontend/src/features/reader/ReaderPanel.tsx`, `docs/ui-animations.md` | `motion-dialog.e2e.mjs`, `motion-toast.e2e.mjs` |
| Nơi lưu dữ liệu | **chỉ** `src/pytb/paths.py` | `test_paths.py` |
| Bảo mật (auth, path, SSRF) | `webui/{guards,safepaths,outbound}.py` | `test_security_paths.py` |
| Crawl nguồn mới | `crawler/<nguồn>.py` + `SOURCES` trong `crawler/crawl.py` | chạy `--limit 2` |

**Hợp đồng URL**: `webui/links.py` liệt kê mọi path frontend gọi. Thêm/sửa route
→ cập nhật bảng, `tests/test_links.py` sẽ fail nếu quên (nó từng bắt được
`DELETE /api/reader/annotations/<id>` không tồn tại).

---

## 7. Pipeline crawl (tóm tắt để agent dùng)

Đầu vào: id sách trên một mirror. Đầu ra: EPUB tiếng Trung thô cho job dịch.

1. **Nguồn** — `crawler/crawl.py` gọi `new_session/fetch_toc/fetch_chapter` của
   module nguồn: `ixdzs` (requests thường) · `shu69` (Cloudflare → Chrome
   undetected-chromedriver + `fetch()` trong page) · `fanqie` (PUA-obfuscated,
   ưu tiên dump archive.org, fallback `fanqie_pua_map.json`) · `xszj` (decoy
   Qidian; **mặc định cho sách 起点 đã hoàn thành** — `div#booktxt > p` đúng
   thứ tự đọc, chỉ có 3 bẫy đã sửa trong `crawler/`: trang chương dán lại đoạn
   của chương trước, TOC đánh số hai lần, `<title>` thiếu "第N章" — xem
   `docs/crawl-source-repair.md` §9) · `zongheng` (chỉ TOC chính thức) ·
   `deqixss` (得奇小说网: trang thường, body sau một lượt token XHR; TOC đúng
   thứ tự đọc, dùng khi mirror khác trả đoạn sai thứ tự — xem
   `docs/crawl-source-repair.md` §7).
2. **TOC** → `data/<bid>/chapters.json` (merge chương thêm tay, `--title` override).
3. **Tải chương** → `raw/NNNN.txt` (dòng 1 = tiêu đề, thụt `　　`), checkpoint
   `progress.json`, retry 4 lần backoff, `strip_leading_blob` sửa HTML hỏng của
   mirror, `--delay` 1,2 s. Tiêu đề đi qua
   `crawler.titles.clean_chapter_title`: `<h1>` của mirror thường dính tên truyện
   ("都重生了谁谈恋爱啊 第1章 …" — 756/756 chương của `data/511279`, 669/669 của
   `data/378110`), nên tên truyện bị cắt và tiêu đề TOC (`chapters.json`, đánh số
   gốc) được ưu tiên khi hai bên nói cùng một chương. `--rebuild-only` cũng chuẩn
   hoá lại, nên rebuild sửa được tiêu đề cũ; sửa raw có sẵn bằng
   `python tools/strip_book_prefix.py --workdir data/<bid> [--apply]` rồi rebuild.
   Đừng để tên truyện vào tiêu đề chương: reader hiện nó trên mọi chương và mỗi job
   dịch trả tiền cho những chữ đó.
4. **Dựng EPUB** — `crawler/to_epub.py`: mỗi chương 1 XHTML (`h2` + `p`),
   metadata `zh`, nav do ebooklib sinh.
5. **Bù chương / làm sạch** — `tools/mirrors/{fill_from_ixdzs,fill_from_piaotia,crawl_shu69_into,apply_official_meta,fill_from_deqixss,fill_from_xszj}.py`,
   `tools/purge_decoy.py --apply` (không có `--apply` thì chỉ chạy thử; chạy **trước** khi fill), `tools/fanqie/{decode_fq,qa_fanqie}.py`,
   `tools/epub/{realign_translated,to_epub,*}.py`, `tools/tts/renumber_cache.py` (dời bundle
   audio khi chèn chương — xem `docs/crawl-source-repair.md` §7–§8).
6. **Vào thư viện** → `webui/books.py` + `library_db` index → card trên UI → job dịch.

Nguyên tắc: **`raw/*.txt` là sự thật**; `chapters.json`/`progress.json` chỉ là chỉ
mục; EPUB luôn dựng lại được (`--rebuild-only`) nên mọi sửa chữa nhắm vào raw.

### 7b. Mirror bỏ cả một khối chương (đã xảy ra: `data/511279`)

ixdzs8.com có lần trả TOC **thiếu hẳn 12 chương** (`data/511279`: ordernum 343 =
第343章, ordernum 344 = 第356章). Triệu chứng: `ordernum` liên tục nhưng **số trong
tiêu đề nhảy**, và tiêu đề chương gốc không xuất hiện ở đâu cả. Cách kiểm:

```bash
$PY - <<'EOF'  # số chương có trong tiêu đề vs ordernum
import json, re
ch = json.load(open("data/<bid>/chapters.json", encoding="utf-8"))["chapters"]
nums = [int(m.group(1)) for c in ch if (m := re.match(r"第\s*(\d+)\s*章", c["title"]))]
print(len(ch), len(nums), max(nums), sorted(set(range(1, max(nums)+1)) - set(nums)))
EOF
```

Với 511279 kết quả là `thiếu 344…355`; đối chiếu QQ阅读 / 8book / 愛尋書 thì
`第356章 被消音的枪声` trùng khớp nội dung `raw/0344.txt` ⇒ thiếu chương thật, không
phải lệch nhãn. Bù bằng hai bước:

```bash
# 1. tải 12 chương (deqixss: trang 346 chứa cả 346+347, script tự tách theo (本章完))
$PY tools/mirrors/fill_from_deqixss.py fetch --aid 438 --plan .tmp/fill.json --stage .tmp/fill
$PY tools/mirrors/fill_from_deqixss.py apply --workdir data/511279 --stage .tmp/fill --insert-at 344
$PY -m crawler.crawl --bid 511279 --rebuild-only

# 2. bản dịch đang neo theo số cũ ⇒ dựng lại trên EPUB nguồn mới
$PY tools/epub/realign_translated.py --source data/511279/<book>.epub \
    --translated <book>.epub.translated.epub --insert-at 344 --count 12
```

Hệ quả **phải xử lý cùng lượt**, không thì reader hiện bản dịch lệch 12 chương
(im lặng, sai chữ): `*.checkpoint.json` (`last_completed_chapter` +12,
`to_chapter` = số chương mới), `*.reader.json`/`*.ann.json` nếu số chương ≥ mốc
chèn, và manifest TTS (`cache/tts/cache.sqlite3`, cột `ch`) — cache audio key theo
**số chương**, không theo nội dung. `realign_translated.py` để 12 chương mới ở
dạng tiếng Trung (chưa có bản dịch) thay vì im lặng hiện sai chương.

---

### 7c. Mirror trả đoạn **sai thứ tự** trong chương (đã xảy ra: `data/511279`, từ chương 363)

ixdzs trả đúng chữ nhưng xáo thứ tự các đoạn của một chương — không lỗi parse,
không thiếu chữ, log job sạch. Người đọc báo "chương đọc như bị đảo lộn". Đo bằng
cách khớp **theo thứ tự** (greedy subsequence match) giữa raw cũ và raw của
nguồn thứ hai; `< 0,8` là xáo trộn (183/404 chương của sách này). Sửa:

```bash
$PY tools/mirrors/crawl_shu69_into.py --bid 511279 --shu-bid 49986 \
    --match-by-number --from 363 --force --delay 0.5  # dựng lại EPUB
```

`--match-by-number` map theo `第N章` vì TOC 69shuba có mục **không phải chương**
(`填坑节外预告`, `完本感言`); map theo vị trí sẽ lệch từ mục đó. Sau khi dựng EPUB
phải kiểm **số chương không đổi** (769 = 768 + `nav.xhtml`) — thiếu một
`raw/*.txt` là mọi chương sau lệch một bậc so với checkpoint. Rồi: chép EPUB mới
đè file nguồn trong `var/books/` (**cùng tên**), hạ `last_completed_chapter` về
`363 - 1`, `POST /api/jobs/<id>/resume`, và
`TTSChapterCache("cache/tts").delete_range(book, voice, 363, 769)` — bundle key
theo **số chương** nên audio cũ sẽ được phát cho chữ mới. Chi tiết:
`docs/crawl-source-repair.md`.

## 8. Dữ liệu runtime (không commit)

```
var/books/                  sách nguồn + bản dịch + MỌI sidecar của chúng
                            (`.checkpoint.json`, `.reader.json`, `.ann.json`,
                            `.rules.json`) — `BOOKS_DIR` trong `paths.py`
var/jobs/<job_id>.json      record job (atomic write) + .checkpoint.json
var/jobs/<job_id>.log       log của job (cắt còn 4000 dòng mới nhất)
var/jobs/<job_id>.ch/<nnnn>.log  log riêng từng chương (chaplog, xem docs/chapter-logs.md)
var/app/                    APK phát hành + release.json (app tự cập nhật từ đây)
var/cache/library.sqlite3   index thư viện (tự index lại) + bộ sưu tập (KHÔNG dựng lại được)
var/cache/reading_stats.json
var/logs/translation-<ngày>.log      log CLI cũ đã lưu trữ (apps/translate.py ghi
                            `translation.log` vào **thư mục hiện tại**, nên chạy nó
                            ở root thì file log lại rơi ra root)
var/logs/manual_translation_queue-<tháng>.jsonl   hàng đợi model trả lời sai
var/cache/tts/<xx>/<sha1>.mp3 + .json + cache.sqlite3 (manifest)   ← 19 GB, không đụng
<book>.reader.json          vị trí đọc (sidecar cạnh sách)
<book>.ann.json             highlight/note
<book>.rules.json           glossary/tên nhân vật của sách
data/<bid>/                 workdir crawl
```

Manifest TTS là **authoritative** cho "bundle có tồn tại không"; JSON index là
nguồn rebuild; lookup/delete/list đều là truy vấn SQLite (O(log n)) — không được
walk store.

---

## 9. Cạm bẫy đã gặp (đừng lặp lại)

- **Port 5000 trả code cũ** → mọi smoke test dùng 5058.
- **Playwright**: `waitUntil: "networkidle"` không bao giờ settle → dùng
  `domcontentloaded` + `waitForSelector`; `serviceWorkers: "block"`.
- **`node --test` không tự thoát** (Playwright để lại handle mở nên event loop không
  rỗng → process in xong kết quả rồi ngồi im; bọc `timeout` chỉ làm bạn *chờ* đủ số
  giây đó). Dùng `--test-force-exit` (Node ≥ 22): thoát ngay sau khi test xong.
  Cùng lý do, **process nền phải nhả hết fd**: `nohup <cmd> </dev/null >log 2>&1 &
  disown` — nếu process nền còn giữ stdout của shell thì lệnh của agent *không bao
  giờ trả về*, dù lệnh foreground đã xong (đo: giữ pipe = treo, nhả hết = 0,05 s).
- **Chạy `node --test frontend/tests/*.test.mjs` từ `frontend/` cho ra 0 test trong
  im lặng** (glob không khớp, Node coi path không tồn tại là "không có test"). Luôn
  chạy từ repo root.
- **Test patch module global**: tách module xong, `mock.patch("x.CONST")` phải trỏ
  module **sở hữu** hằng số, không phải shim. Tương tự `reader.os` (patch
  `os.walk` để đếm số lần duyệt store) là thứ shim phải re-export.
- **Biến trạng thái dùng chung** (`_CACHE`, `_ANN_LOCK`) chỉ định nghĩa 1 lần,
  module khác import — nếu copy, mỗi bản có lock/LRU riêng và số đo sai.
- **Segment marker rò ra bản dịch** (`**110**`) là lỗi nặng nhất về chất lượng:
  luôn chạy `tools/qa/scan_segment_markers.py` sau khi sửa `segmenter/translate`.
- **`t()` chỉ bọc chuỗi hiển thị**; so sánh/`includes(`/`case` thì không.
- **Không có login**: auth là opt-in (`PYTB_WEBUI_TOKEN`), hành vi LAN mặc định
  không được đổi; path phải an toàn trước khi thêm route mới.
- **Hai thiết bị không được tranh vị trí đọc**: write chỉ gửi `pos`+`settings`,
  chỉ tiến, có guard 30 s.
- **`AnimatePresence` không animate được dialog của Radix**: child của nó phải là
  motion component; `Dialog.Portal`/`Dialog.Content` không đăng ký motion value
  nên exit được báo xong ngay frame đầu. Presence thật nằm ở
  `useExitVisible(open, durationMs)` (`lib/motion.tsx`) + `forceMount`; cũng đừng
  dùng `onAnimationComplete` để unmount (nó bắn cả khi animation *vào* kết thúc).
- **Dialog confirm/prompt render ở React root riêng** → phải tự bọc
  `MotionProvider`, nếu không `m` không có feature set và dialog kẹt `opacity: 0`.
- **Test animation phải lấy mẫu trong page** theo từng `requestAnimationFrame`
  (`page.evaluate` một lần), không round-trip Node↔page giữa các mẫu: dưới tải
  song song, exit 180 ms có thể xong giữa hai lần `evaluate` và test flaky.
- **Worker `spawn` chỉ import được đường mới**: `_run_proc` phải `from
  .registry import`, không phải `from registry import` (layout phẳng cũ để lại
  `registry.py` trên `sys.path`). Lỗi này giết **mọi job resume** bằng
  `ModuleNotFoundError` trong process con, mà test "stop job" vẫn xanh — nên
  test subprocess phải chờ `status == "done"` + file output tồn tại.
- **`migrate_jobs` không được copy `.stop`**: `copy2` giữ mtime cũ, marker
  "sống lại" dưới worker và job vừa resume lại tự dừng. Tương tự, worker
  subprocess chỉ được coi stop request **sau** thời điểm launch
  (`registry.stop_requested_after`) — marker cũ hơn là rác.
- **Quan hệ (relationships) là *latest wins*, không phải add-only**: mỗi cặp
  trong `characters[x].relations[y]` có `{type, label, chapter, source}`; chương
  mới hơn thì ghi đè cặp do analysis viết, cặp `source: "user"` (chuỗi trần hoặc
  dict không có `source` trong file schema 2) thì không bao giờ bị ghi đè. File
  cũ không có `_relations_schema` → cặp được đóng dấu `analysis` + `chapter =
  last_seen`, để sách đang dịch dở vẫn cập nhật được.
- **`_refresh_user_fields_from_disk` phải merge *từng cặp*, không thay cả map**:
  thay cả map đã xoá luôn relation vừa merge khi process khác chạm file.
- **Quét bundle bị cắt cụt bằng `tools/tts/scan_cut_pieces.py`** (không có text
  trong manifest → phải mở `cache/tts/<xx>/<sha>.json` và dựng lại piece từ chương
  trong EPUB; `audio` trong bảng `chapter` là đường dẫn **tương đối + dấu `\`**).
  Ngưỡng tuyệt đối `RATE` s/âm tiết: trung vị của cả hai sách là **0,16**; mẩu
  bị cắt nằm ở 0,06–0,11 (vd "Năm 2007," chỉ 0,80 s = đúng cap 10 frame). Mẩu cắt
  cụt có thời lượng **không phụ thuộc độ dài chữ** mà bằng cap → đừng so với
  "0,7 × độ dài câu" (bắt nhầm cả tiêu đề chương, 0,80 s là bình thường với
  "Chương 359:").
- **Xoá bundle là hành động phải render lại được**: `tools/tts/rerender_cut_chapters.py
  --workers 3`. Máy này **hay hết pagefile** (commit limit) — ONNX ném
  `MemoryError: Unable to allocate 48.0 MiB` dù RAM còn 12 GB; `OPENBLAS_NUM_THREADS`
  không cứu được, phải đóng bớt process (server 5000 giữ ~4,5 GB) hoặc tăng
  pagefile. `TTSEngine.ensure_warm()` trả về **ngay** (load ở thread nền) nên phải
  chờ `state == "ready"` trước `start_cache`, nếu không: `tts not ready (state=loading)`.
- **Một take bị cắt giữa từ chỉ được sửa bằng *cả hai*: retry đủ và render lại
  cache cũ.** `render_piece` retry `_TAKE_RETRIES = 2` lần khi take ngắn bất
  thường hoặc kết thúc lúc vẫn còn to (`_ends_abruptly`), và **giữ take dài nhất
  không lặp chữ** kể cả khi take đó vẫn bị cắt — bản một-lần-retry vẫn để lại
  ~1 mẩu cắt/chương trong bundle (đo trên 都重生了谁谈恋爱啊: 228 chương render bằng
  luật cũ vẫn còn 217 mẩu). Triệu chứng người dùng nghe: "Ngày mười bảy tháng"
  (mất "6"), "… phòng hai" (mất "trăm lẻ tám") — take cũ 0,80 s / 1,20 s trong khi
  render lại là 1,36 s / 2,08 s.
- **Đừng quét "mẩu bị cắt" trong bundle bằng đuôi im lặng.** Mẩu trong bundle
  *luôn* kết thúc ở chỗ còn tiếng (bundle ghép các mẩu sát nhau, chỉ chênh ~0,06 s
  padding/paragraph), nên đo peak 80 ms cuối của file bundle báo ~57 % số mẩu là
  "cắt" — kể cả chương vừa render bằng code mới. `_ends_abruptly` chỉ đúng với
  **một take vừa render**. Muốn tìm mẩu cắt trong cache: so **thời lượng** với nhịp
  đọc, và chỉ tin chỗ có số — mẩu chứa chữ số mà < 0,19 s/âm tiết là nghi vấn
  (`tools/tts/scan_cut_pieces.py` dùng sàn 0,10 nên bỏ sót đúng nhóm này; quét
  theo chữ số trên sách này ra 193 chương / 258 mẩu). Nhưng **chữ số vẫn có thể
  là báo động giả**: sau khi render lại hết, 4 chương còn bị cờ đều là câu ghi
  chú của tác giả ("(4000 chữ xin vé tháng!)" = 10 âm tiết / 1,6 s = 0,16 s/âm
  tiết, đúng **trung vị** của sách) — ngưỡng 0,19 là để *tìm*, muốn kết luận thì
  phải mở chữ ra đọc. Đừng render lại chỉ vì con số. Sửa thì phải xoá bundle của
  chương rồi render lại, không sửa được từng mẩu tại chỗ.
- **`http://<IP-LAN>:5000` không có service worker, nên không có offline.** Worker
  (`frontend/public/sw.js`) chỉ chạy trên secure origin; điện thoại mở bằng IP LAN
  là origin không bảo mật → không precache shell, không cache sách, nút "Tải về
  offline" không để được gì. Đường đã làm: `python tools/qa/make_lan_cert.py` sinh
  CA + cert cho mọi IP LAN (cài CA một lần trên điện thoại) rồi chạy
  `WEBUI_TLS=1 python -m webui.app` (`tls_options()` trong `webui/app.py`, mặc định
  vẫn http). IP đổi thì chạy lại `--force`. Chi tiết + so sánh với APK
  (Capacitor/TWA) trong `docs/android-offline.md`.
- **APK Capacitor: ba thứ làm sai ngay từ lần build đầu.** (1) `JAVA_HOME` của
  máy là **JDK 19** → Gradle chết `error: invalid source release: 21`; phải ghim
  JDK 21 (`/f/android/env.sh`). (2) `capacitor.config.ts` làm CLI chết
  `TypeError: Cannot read properties of undefined (reading 'CommonJS')` vì loader
  TS của Capacitor 7 không hợp TypeScript 7 (`typescript ^7.0.2` trong repo) —
  dùng `capacitor.config.json`. (3) `webDir` mặc định `dist` không tồn tại: vite
  ghi vào **`webui/static/app`**. Toolchain (SDK 593 MB + gradle 866 MB) nằm ở
  `/f/android` vì ổ C chỉ còn ~7 GB; `source /f/android/env.sh` trước mọi lệnh
  Gradle. Chi tiết: `docs/android-offline.md` §2.
- **Địa chỉ server của app Android là *cấu hình lúc chạy*, đừng nhúng vào bundle.**
  `frontend/src/lib/apiBase.mjs` là nơi duy nhất ghép base (`apiUrl()` dùng trong
  `lib/api/http.ts`, `api/tts.ts`, `offline.ts`, `offlineUrls.mjs`, `EventSource`);
  không cấu hình thì trả path như cũ nên bản web không đổi. Nhúng
  `VITE_SERVER_URL` vào build chung sẽ làm **cả bản web** gọi IP LAN thay vì cùng
  origin. CORS (`webui/cors.py`) chỉ mở cho `https://localhost` +
  `capacitor://localhost`, và preflight `OPTIONS` phải trả 204 **trước** `guards`.
  Đừng viết literal `"/api/..."` trong comment: `tests/test_links.py` quét frontend
  theo chuỗi đó và sẽ đòi một route `/api/...` có thật.
- **Trong app Android, mọi thứ phải *cùng origin* với trang — kể cả iframe chương.**
  Reader chạm `iframe.contentDocument`/`contentWindow` (vị trí cuộn, phím, bôi
  đen, highlight, theme); frame khác origin thì cả trang ném
  `Blocked a frame ... from accessing a cross-origin frame` và reader trắng. Nên
  `lib/readerDoc.mjs` fetch tài liệu (URL tuyệt đối) rồi render bằng **`srcdoc`**
  + `<base href="<server>/">`; **đừng** đổi lại thành `<iframe src=…>`. Đường
  "service worker forward `/api/*` sang LAN" đã thử và **không chạy**: worker
  không fetch được `http://` từ origin `https://` (`sw fetch failed`), dù page
  thì fetch được. Offline vẫn đọc được nhờ fallback `caches.match(url)`.
- **Android 9+ chặn cleartext, `allowMixedContent` không cứu.** Phải có
  `android:usesCleartextTraffic="true"` trong `AndroidManifest.xml`
  (`net::ERR_CLEARTEXT_NOT_PERMITTED`), và `webui/cors.py` phải trả
  `Access-Control-Allow-Origin: https://localhost`. Emulator tiếp cận server của
  máy bằng **`10.0.2.2`**, không phải `127.0.0.1`. Kiểm app không cần nhìn màn
  hình: `adb forward tcp:9333 localabstract:webview_devtools_remote_<pid>` rồi
  `Runtime.evaluate` qua CDP (Node ≥ 22 có `WebSocket` sẵn, không cần `ws`).
- **Có account không có nghĩa là mở cổng.** `guards._lan_only` chỉ cho request
  ngoài LAN khi `WEBUI_PUBLIC=1` hoặc `PYTB_ALLOW_REMOTE=1`; mặc định vẫn 403 cho
  mọi path (kể cả `/health`). Từng làm sai: cho phép ngoài LAN ngay khi
  `users.json` tồn tại → `test_webui_pages.test_public_clients_are_403` đỏ, tức
  chỉ cần tạo một user là server tự lộ ra internet (config.yaml có API key).
- **`_suspects_extra_copy`/`_retry_frame_cap` phải đếm chữ số theo âm tiết.** Số
  "208" đọc là "hai trăm lẻ tám" (4 âm tiết, không phải 3 ký tự và không phải 0
  từ). Đếm sai thì một câu có số bị coi là "model đọc lặp" → retry với cap quá nhỏ
  → **mất chữ** (chương 116 của 都重生了谁谈恋爱啊: nghe "sẽ tồn tại" thay vì "sẽ tồn
  tại mãi mãi"). Cap an toàn là ~0,2 s/âm tiết; quá 6 âm tiết thì không cap.
- **`var/app/` + `release.json` là cái app đọc, không phải Dropbox.** Bản build
  chỉ có trên máy này thì điện thoại không bao giờ thấy. `assembleRelease` chạy
  `tools/android/release_manifest.py` trong `doLast` (cạnh `copyApkToDropbox`);
  thiếu Python hoặc tool lỗi chỉ **warn**, build vẫn xanh — nên muốn chắc thì grep
  log build tìm `published …`. `versionCode` **không** suy ra được từ tên APK:
  chép tay APK vào `var/app/` thì route vẫn trả bản đó nhưng `versionCode: null`,
  và client so số của `versionName`. Notes lấy từ mục `## <version>` trong
  `frontend/android/changelog.md` — viết ở đó, đừng viết trong doc này.
- **Trên app, ẩn thanh hệ thống ≠ trả lại chỗ.** `WindowInsetsControllerCompat.
  hide(systemBars())` (nhất là với `BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE`) chỉ
  làm biểu tượng status bar biến mất: cửa sổ vẫn `fitsSystemWindows` nên dải
  trên bị chừa, và framework **vẫn báo** inset trên dù `dumpsys` ghi
  `visible=false` (đo trên emulator: `--safe-top` kẹt ở `49px`, `insets 49,0`).
  Phải `WindowCompat.setDecorFitsSystemWindows(window, false)` (trả lại không
  gian), `pushInsets(0,0)` + listener bỏ qua dispatch khi đang fullscreen (nếu
  không thanh đọc dưới đáy né một thanh điều hướng không còn), và bật lại
  `true` khi thoát. `publishFullscreenFacts` ghi
  `window.__pytbFullscreen = "on,fits,webviewPx,displayPx"` để
  `tools/android/fullscreen_probe.mjs` phân biệt được "thanh đã ẩn" với "chỗ đã
  về" — **ảnh chụp màn hình không phân biệt được** (dải đó là nền của chính
  trang), và trên emulator API 35 cửa sổ vốn đã edge-to-edge nên bug không tái
  hiện ở đó.
- **Đăng nhập: LAN = chủ, ngoài LAN = reader** (`docs/login-plan.md`). `guards.py`
  quyết định vai trò (`g.role`) **trước** mọi thứ khác; nó nhận LAN bằng
  `remote_addr` + dải viết tường minh `10/8, 172.16/12, 192.168/16, fc00::/7`
  (+`PYTB_LAN_RANGES`), `loopback`/`link-local`. **Đừng dùng
  `ipaddress.is_private`**: nó trả True cho cả dải tài liệu `203.0.113.0/24`, tức
  một IP công cộng thành admin (đã xảy ra, test `test_auth.py` ghim lại). Không
  bao giờ tin `X-Forwarded-For` trừ `PYTB_TRUST_PROXY=1`. Ghi được phép cho reader
  nằm trong `READER_WRITES` (`/api/reader/state`, `/api/reader/annotations`,
  `/api/reading/sync`); route quản trị nằm trong `_OWNER_ONLY_PREFIXES`. Không có
  `users.json` (hoặc chưa có account) → giữ nguyên hành vi cũ: chỉ LAN vào được.
- **PWA: precache shell phải đọc hash từ `index.html`.** `webui/static/app/sw.js`
  (`frontend/public/sw.js`) cài đặt khi `load`, tức là lượt tải đầu **không** do
  worker kiểm soát — asset đã tải trước đó không bao giờ vào cache, và lần offline
  đầu tiên ra trang trắng. `precacheShell` fetch `/`, lấy mọi `/assets/…` trong
  HTML rồi `cache.add`, và mỗi lượt navigate thành công ghi đè bản `/` mới nhất.
  Audio TTS: `/api/tts/chapter-audio` cache-first trong `pytb-tts-v1` (giới hạn 24
  bundle), `?meta=1` network-first; request có `Range` vẫn nhận 200 nguyên file
  (không seek được khi offline — đúng ý đổi lại). Sách vẫn phải được "tải về
  offline" từ thư viện (`pytb-v2-offline`) trước khi đọc offline.
- **Thời gian đọc phải chứng minh được là đang đọc.** Đếm mọi interval khi tab
  *visible* làm một chương hiện 20+ phút dù không ai đụng vào (tab mở trên bàn,
  cửa sổ không focus vẫn `visible`). Điều kiện đủ giờ là: tab visible **và** có
  dấu hiệu sống (`pointerdown`/`keydown`/`wheel`/`touchstart`/`scroll`/`focus`)
  trong 30 s gần nhất, **hoặc** đang phát audio (`tts.state === "playing"` — nghe
  là đọc). `lib/readingTime.mjs` tính số giây được cộng cho một interval và không
  bao giờ cộng quá thời gian kể từ dấu hiệu sống cuối, cũng không quá 60 s
  (laptop sleep / tab bị throttle không được đến như một cục).
  `frontend/tests/reading-time.test.mjs`.
- **Dữ liệu thống kê bị nhiễu thì *winsorize*, không xoá**: `sanitizeStats()` trong
  `readingStatsCore.mjs` chạy mỗi lần nạp (idempotent). Fence tính **theo từng
  sách**: `max(2 × median, Q3 + 3 × IQR)` — luật IQR bắt đuôi thật, luật 2×median
  cứu một sách có chương đều nhau (IQR = 0 thì Q3 sẽ cắt oan). Sách dưới 5 chương
  có số giờ thì không phán (không có phân phối để so). Phần giây cắt bớt được trừ
  khỏi `book.seconds`, và nếu tổng các ngày lớn hơn tổng các sách thì các ngày
  được scale lại — một ngày không thể dài hơn toàn bộ sách. Chương bị cắt **giữ
  lại** (đã đọc thật, chỉ đồng hồ sai), không bị xoá.
  `frontend/tests/reading-stats-sanitize.test.mjs`.
- **Mỗi worker pre-render TTS là một bản model đầy đủ**: engine ấm 1,4 GB, mỗi
  worker thêm **+1,9 GB RSS / +2,2 GB commit** (đo, `docs/tts-memory.md`). Trước
  bản vá, job xong vẫn giữ `ENGINE._slots` ⇒ server rảnh ngồi trên 6,7 GB (đã thấy
  9,7 GB với job 3 worker). `TTSCacheJob.run()` gọi `engine.release_slots()` trong
  `finally`, engine ấm vẫn sống nên đọc aloud không phải nạp lại. Đừng bỏ dòng đó
  để "cho nhanh job sau": cái giá là bộ nhớ vĩnh viễn.
- **Test đọc dữ liệu thật của user là test hỏng**: `_FollowCase._engine` từng enrol
  giọng clone từ `var/voices` thật, nên số test đổi theo việc user đã clone gì —
  phải patch `paths.VOICES_DIR` vào tmp.
- **Mã giọng clone phải chứa digest của đoạn thu** (`custom-<slug>-<blake2b[:8]>`):
  cache audio key theo mã giọng, nên ghi đè cùng mã bằng đoạn thu mới = phát lại
  audio của giọng cũ. Tạo lại cùng tên với clip khác ⇒ mã mới, giọng cũ bị gỡ.
  `cache/voices/` cố ý nằm **ngoài** `cache/tts/`. Engine phụ (worker pre-render)
  là instance mới nên `_extra_slot` phải enrol lại giọng clone, không thì
  pre-render bằng giọng clone lỗi. Chi tiết: `docs/tts-custom-voices.md`.
- **Chương đã dịch là một *tập khoảng*, không phải một mốc**: checkpoint ghi
  `done_ranges: [[đầu, cuối], …]`; `last_completed_chapter` chỉ còn là chương cao
  nhất (vẫn hạ tay được để dịch lại phần cuối). Hỏi "chương n dịch chưa" phải qua
  `pytb.checkpoint.chapter_done`, đừng so `n <= last_completed`. Job luôn nạp lại
  mọi chương **ngoài** phần cần dịch từ output cũ trước khi lưu, kể cả khi lệch
  signature hoặc `reset_checkpoint`; không đọc được output cũ thì job dừng.
- **Model KHÔNG nằm trong checkpoint signature**: đổi model giữa sách là quyết định
  về phần còn lại, không phải sách khác. Trước đây nó nằm trong signature nên job
  ở chương 345 resume bằng model khác bị coi là job mới: checkpoint bị bỏ (→ về
  chương 1) *và* bước chép các chương đã dịch từ output cũ bị bỏ theo (điều kiện
  `last_completed_chapter >= start`). Model vẫn được ghi vào checkpoint (để biết
  chương nào do model nào viết) và log nói rõ khi nó đổi. Test
  `tests/test_job_core.py::test_a_new_model_continues_the_same_job`.
- **`save_config_dict` từ chối bỏ section** trừ khi caller nói rõ
  (`allow_remove=[name]`): một config một phần ghi đè đã xoá cả block
  `webai:`, và job sau đó chạy bằng default mà không báo gì.
- **Sách ở `var/books/`, không ở root; và checkpoint nhớ đường dẫn tuyệt đối.**
  `paths.library_dirs()` quét `BOOKS_DIR` khi nó có EPUB, **và** quét
  `PROJECT_ROOT` nếu ở đó còn EPUB (để một file lỡ để cạnh code không bị ẩn khỏi
  thư viện). Chuyển sách sang thư mục khác là chuyện của *file*, nhưng
  `<output>.checkpoint.json` ghi `input`/`output` dạng **absolute** và job chỉ
  resume khi hai trường đó khớp `os.path.abspath(...)` — chuyển file mà không sửa
  checkpoint thì `sig mismatch` → job coi như mới → **dịch lại từ chương 1** (và
  bước chép các chương đã dịch từ output cũ bị bỏ theo). `var/jobs/*.json`
  `params.input`/`params.output` cũng phải sửa cùng lượt. `cache/library.sqlite3`
  (index) không cần sửa, lần quét sau tự cập nhật (đừng xoá: bộ sưu tập nằm trong đó). Test canh:
  `tests/test_paths.py::test_a_book_left_in_the_checkout_is_still_listed`.
- **Reader search không có trần tổng**: mặc định trả *mọi* lần xuất hiện
  (đo: 11 261 hit cho một tên trong sách 911 chương); chỉ snippet mỗi chương bị
  giới hạn 8 (`per=0` để lấy hết). Trần 200 cũ dừng scan giữa sách nên các
  chương sau trông như "không có kết quả".
- **Một document chỉ có một `navigator.mediaSession`**: không component nào được
  ghi thẳng `navigator.mediaSession.metadata`/`setActionHandler("nexttrack")`.
  Mọi thứ đi qua `frontend/src/features/mediaController.mjs`:
  `claimMediaOwner(id, payload)` (ưu tiên `tts 20 > bgm 10`), release khi unmount,
  và `setMediaOwnerPlaybackState()` cho playing/paused — release mỗi lần
  play/pause sẽ làm notification nhấp nháy.
- **Nhạc nền KHÔNG bị duck khi đọc aloud** (tính năng cũ đã bỏ theo yêu cầu):
  `MusicPlayer` dùng thẳng `volume` người dùng chọn, không còn `ducked`/
  `DUCK_FACTOR` trong `playerStore` hay effect `setMusicDucked` ở `ReaderPage`.
  Muốn nhạc nhỏ đi khi đọc thì người dùng tự hạ slider — UI không tự sửa âm lượng.
  Đừng thêm lại: đây là quyết định của user, không phải thiếu sót.
- **Windows có thể từ chối `os.replace` ngay giữa job** (`[WinError 5] Access is
  denied: …translated.epub.part -> ….translated.epub` — job đứng chờ user
  resume). Thủ phạm không phải code: file đích đang bị giữ bởi reader đang mở
  chương, Defender quét `.part` vừa ghi, search indexer, sync client, hoặc chính
  user đang đọc EPUB kia bằng app khác. Vì thế `epub_utils.replace_with_retry`
  thử lại 12 lần (~15 s, backoff 0.05→2 s) trước khi bỏ cuộc; bỏ cuộc thì vẫn
  **giữ `.part`** (đó là bản duy nhất của chương vừa dịch) và lỗi nêu rõ tên
  file. Mọi chỗ swap file (`_atomic_write_epub`, `_copy_then_replace`,
  `_rewrite_archive`, `job._save_checkpoint`) đi qua helper này — đừng thêm
  `os.replace` trần vào đường ghi file cho user. Test:
  `tests/test_epub_utils.py::TestAtomicReplaceSurvivesALockedFile` (khoá tạm =
  chờ, khoá vĩnh viễn = lỗi có tên file, ghi hỏng = không để lại `.part`).
- **Đừng `except BaseException` chỉ để dọn file tạm**: ratchet hygiene tính nó
  là `broad_except`. Dùng cờ `complete = False` + `finally: if not complete:
  _discard(path)` — cùng kết quả, không thêm điểm phạt.
- **Điều tra "chương N bị gì" mà đọc `var/jobs/<id>.log` là đoán mò**: log
  không có số chương và chỉ giữ 4000 dòng mới nhất (đo: job 670 chương chỉ còn
  15/669 chương có dấu vết). Dùng `var/jobs/<id>.ch/<nnnn>.log`
  (`docs/chapter-logs.md`); job cũ hơn tính năng này thì không có log chương —
  khi đó kiểm bằng bản dịch (CJK sót, marker, calque), đừng kết luận từ log job.
- **Hai ô "Từ chương / Đến chương" phải hiện đúng số người dùng gõ, không sắp
  xếp.** Panel TTS cũ tính `rangeLo = min(from, to)` / `rangeHi = max(...)` rồi
  đổ vào hai input, nên gõ số **nhỏ hơn** vào "Đến chương" thì số đó nhảy sang ô
  "Từ chương" (user báo trên cả web lẫn Android, 2 lần). Sắp xếp chỉ dùng cho
  *hành động* (nhãn confirm, request) — ô nhập giữ nguyên giá trị của nó, và
  `delete_range` của server vốn đã tự đảo hai đầu.
  Test: `frontend/tests/reader-cache-range-delete.e2e.mjs` ("each box keeps the
  number typed into it").
- **Một session native bị thay thế thì download của nó KHÔNG được coi là "chương
  này hỏng".** `PlaybackService.open()` release player cũ rồi tải chương mới;
  download của session vừa bị bỏ có thể ném lỗi (rename trùng `.part`, kết nối bị
  đóng), và `skipOrStop()` cũ nhảy sang **chương kế trong queue** — đúng triệu
  chứng "bấm nhanh liên tục Đoạn sau thì nhảy sang chương sau, chỉ trên
  Android" (web không có queue). Nay `catch` chỉ `skipOrStop()` khi
  `token == sessionToken`.
- **`commit` không phải RAM, và phần lớn commit trên máy này không phải của
  repo này.** `SignalRgb.exe` 2.5.86 giữ **13,8 GB commit với working set 880 MB**
  (6 %) — rò rỉ đã biết của bản đó, tăng ~7–11 MB/phút, restart trả lại hết
  (`docs/tts-memory.md` §8). Vì thế trước khi nói "webui rò rỉ" hay giải thích
  `bad allocation` của ONNX: `$PY tools/qa/mem_report.py --pid <pid>` — nó tách
  private/mapped/image và in luôn phần commit **chưa từng bị ghi**.

---

## 10. Khi nào phải hỏi user

- Việc **không thể hoàn tác** ngoài project (xoá config/credential của tool khác,
  đổi boot/system, đổi quyền hàng loạt).
- Chọn thư viện/dịch vụ/ngôn ngữ mới mà code hiện tại chưa quyết.
- Đổi hành vi mặc định của app (vd bật auth, đổi cổng, đổi thư mục dữ liệu) —
  những thứ user phải biết vì nó ảnh hưởng cách họ đang chạy app.

Còn lại: tự chọn, tự làm, rồi **nói rõ đã chọn gì và tại sao**.

---

## 10b. Bẫy mới khi làm phần bôi đen / highlight

- **Một vùng chọn vắt qua nhiều `<p>` không có block chung.** `selectionInfo()`
  phải duyệt mọi block mà range giao và trả về `parts[]` (một quote mỗi đoạn).
  Lưu một `quote` dài với một offset trong container là không tái hiện được sau
  khi chương render lại — highlight sẽ lệch hoặc mất.
- **Không đo vị trí thanh nổi ngay sau khi nó mount.** `animate-slide-up` làm nó
  thấp hơn vị trí cuối ~16 px; đo giữa animation sẽ báo "đè lên thanh đọc" sai.
  Test `reader-selection.e2e.mjs` chờ 400 ms rồi mới đo.
- **Hai thanh nổi sát nhau phải có khe.** Thanh nhạc ở `0.75rem`, thanh đọc ở
  `--bgm-bar-height + 0.75rem` — hai mép trùng nhau thành một khối bị kẻ ngang.
  Dùng `--bar-gap` (3 px) trong cả công thức thanh đọc và thanh bôi đen.
- **Thanh nổi xếp theo biến chiều cao, không theo hằng số.** `--bgm-bar-height`
  (MusicPlayer) + `--tts-bar-height` (thanh đọc) do chính thanh đó công bố qua
  `ResizeObserver`; thêm thanh thứ ba thì công bố biến thứ ba, đừng cộng `rem`
  đoán trước.
- **Palette highlight là bảng màu của reader cũ**, không phải Tailwind-400:
  vàng `rgb(255 214 91 / .55)`, lá `rgb(120 220 140 / .45)`, dương
  `rgb(110 180 255 / .45)`, hồng `rgb(255 140 200 / .45)`. Đổi màu thì phải sửa
  test 3 trong `reader-selection.e2e.mjs` (nó so computed style).

## 10c. Bẫy khi làm giao diện / đo giao diện

- **Server dev cũ giữ port thì phục vụ code cũ.** `webui.app` nạp
  `_INJECT_CSS` lúc import; một tiến trình cũ (hoặc tiến trình không rõ chủ) vẫn
  trả CSS cũ dù đã sửa file và `python -m unittest` đọc code mới. Kiểm tra bằng
  `curl -s 'http://127.0.0.1:<port>/api/reader/doc?path=…&n=1' | grep rd-gap`
  trước khi tin số đo. Đổi sang port khác (5058 → 5062) là cách nhanh nhất.
- **Chrome từ chối một số port** (`ERR_UNSAFE_PORT`) — 5061 là một trong số đó,
  Playwright sẽ chết ngay ở `page.goto`. Dùng 5058 / 5062.
- **CLS của một route phụ thuộc *dữ liệu*, không chỉ chốt layout.** `music` đo
  0 khi thư viện nhạc rỗng; có 15 bài là 0,135 (danh sách: 368 px → 1258 px sau
  khi `useQuery` trả về). Vì vậy đo CLS phải chạy trên dữ liệu thật của máy, và
  mọi khối chờ dữ liệu phải là khung xương **cùng chiều cao hàng thật**
  (`MusicTrackListSkeleton`: 40 px + `py-3` + `divide-y` = 65 px, đúng bằng
  `<li>` thật). Số hàng đủ để đẩy nội dung bên dưới ra khỏi màn hình trong lúc
  tải, nếu không phần tử bên dưới vẫn nhảy và shift vẫn bị tính.
- **CLS của trang thư viện không chỉ do thẻ.** Kệ "Đọc tiếp" (126 px) và hàng
  chip lọc (đổi bề rộng khi có số đếm) đều đẩy cả lưới xuống. Placeholder phải
  cao **đúng** chiều cao thật, và hàng chip phải `flex-nowrap` + cuộn ngang.
- **`smallTargets` phải đo `<label>` bọc checkbox**, không đo glyph 16 px bên
  trong: target thật là cả hàng. Ngược lại, một nút thật bị bóp còn 6 px (tiêu đề
  bài nhạc trên điện thoại) là lỗi bố cục, không phải "target nhỏ".
- **Khoảng cách đoạn trong reader tính theo line-height**, không theo `em` của
  font: `--rd-gap` là số không đơn vị (0,55/0,75/1) và CSS nhân với `--rd-lh`.
  Đổi một bên mà quên bên kia thì 0,75 thành 0,75 px hoặc 14 px.
- **Phím tắt của reader phải gắn listener vào *cả* iframe.** Nội dung chương nằm
  trong `iframe`, click vào chữ là focus rời `window` của trang cha → mọi phím
  (`↑ ↓`, Space, T, /, N, ?) câm, và `↑ ↓` rơi về mặc định của trình duyệt (40 px
  mỗi lần thay vì 1/3 trang). Vì vậy effect bắt `keydown` gắn thêm vào
  `frameRef.current.contentWindow` (deps có `frameReady` để bắt lại sau mỗi lần
  nạp chương). `↑ ↓` = **cuộn đúng 120 px** (`READER_SCROLL_STEP`, smooth — con
  số cố định, không phải tỉ lệ màn hình: 1/3 cửa sổ cao là một cú nhảy làm mất
  chỗ đọc, và cùng một phím phải đi cùng một quãng trên điện thoại lẫn desktop);
  test `reader-keys.e2e.mjs` so 520 px với 1000 px và đòi cả hai là 120. Ở chế độ
  lật trang (`.rd-content` cuộn ngang) chúng vẫn là chương trước/sau vì không có
  gì để cuộn dọc.
- **Ảnh audit cũ nằm ở `shots/audit.json`, không phải `.tmp/audit.json`** —
  đọc sai file sẽ thấy số đo của commit trước.
- **`@font-face` không đi qua ranh giới document.** Chương nằm trong `iframe`,
  mà `--rd-fam` chỉ là *tên* font: nếu document của iframe không có
  `@font-face` thì trình duyệt lặng lẽ rơi xuống Cambria và picker trông như
  hỏng, trong khi ô preview trong panel (document cha) vẫn đúng. Vì thế
  `webui/reader_page.py` chèn `<link href="/fonts/reader.css">`, và hai file CSS
  **do cùng một script sinh ra** (`tools/fonts/build_fonts.py`); test so tập
  family ở hai bên theo **cả hai chiều** (thiếu trong iframe, hoặc ship mà không
  ai chọn được) + kiểm mọi `.woff2` có thật.
- **Trong app, `reader.css` phải lấy từ *chính app*, không phải qua `<base>`.**
  Reader render chương bằng `srcdoc` + `<base href="<server>/">`, nên
  `href="/fonts/reader.css"` trỏ về `http://<lan>:5000/...` — mà trang app là
  `https://localhost`, nên Chromium **chặn vì mixed content**: iframe có
  `document.fonts.size === 0`, `document.fonts.check("16px Literata")` vẫn trả
  `true` (nó rơi về font hệ thống!) nên bug im lặng, và picker "không làm gì"
  đúng như người dùng báo. `withLocalFonts()` (`lib/readerDoc.mjs`) viết lại
  `/fonts/…` sang origin của trang; trên web thì origin đó chính là server nên
  rewrite là no-op. Đo trên emulator: `faces` 0 → **64**, `check("Be Vietnam Pro")`
  `false` → **true** sau khi load. Cùng lý do, CSS/ảnh của sách vẫn đi qua server
  (`http`) nên ảnh bìa chương nhiều khả năng cũng bị chặn — xem §11.
- **Chỉ bundle font có subset `vietnamese`.** Font thiếu glyph Việt sẽ mượn dấu
  từ font khác, chữ "đến" hiện lệch hẳn. Script tự lọc và in ra family bị loại
  (PT Serif/Sans, Libre Baskerville, Lato, Karla…).
- **Font phải nằm trong precache của `sw.js` và trong `ASSET_RX`,** nếu không
  một cuốn sách "tải về offline" sẽ mất kiểu chữ khi mất mạng. Precache chỉ giữ
  `reader.css` + 2 font mặc định; 54 file còn lại vào cache ở lần chọn đầu
  (`ASSET_RX` lưu những gì nó tải) — đừng precache cả 885 kB.
  `frontend/tests/swOffline.test.mjs` kiểm cả danh sách lẫn sự tồn tại của file.
- **e2e đo style trong iframe phải chờ reader ghi biến CSS.** Document chương
  hiện ra *trước* khi `applyFrameTheme` chạy; đo ngay lúc đó đọc ra mặc định của
  stylesheet (`--rd-gap:0.75`) và test "the wider gap must persist" đỏ dù app
  đúng — đã xảy ra sau khi thêm font (tải font làm cửa sổ race rộng ra).
  `waitForSettings()` trong `reader-typography.e2e.mjs` chờ `--rd-gap` khác rỗng.

## 10d. Bẫy khi phát audio cả chương từ cache TTS

- **Route mới phải khai trong `webui/links.py`**, không thì
  `tests/test_links.py` fail (`/api/tts/chapter-audio`). Cùng lượt: `broad_except`
  là ratchet — `except Exception` trong đường phát audio bị tính là +1; bắt
  `(RuntimeError, OSError, ValueError)` là đủ và vẫn không làm chết phát lại.
- **Dòng chỉ có dấu câu ("……") không bao giờ nằm trong bundle**, vì render ra
  im lặng và `_save_item` bỏ qua. Coi chúng là "thiếu" thì *mọi* chương đều
  `partial` và đường phát liền mạch không bao giờ chạy. Bỏ qua = không mất tiếng.
- **Một paragraph có thể nằm trong bundle của chương khác** (câu lặp được chia
  sẻ): tra `(voice, hash)` toàn cache, đừng lọc `chap = ch`.
- **`dur` trong manifest là số sample, không phải thời lượng giải mã**: lệch hệ
  thống ~6% vì mỗi paragraph là một file MP3 riêng. Frontend phải nhân mốc với
  `audio.duration / meta.total`, đừng tin sample tuyệt đối.
- **Phần tử `<audio>` được tạo bằng `new Audio()`**, không nằm trong DOM: e2e
  không thể `document.querySelector("audio")` để seek — phải khẳng định qua
  request (`meta=1` + request media, không có `/api/tts/stream`) và để card
  highlight tự chạy sang paragraph kế.
- **`Content-Length` của file ảo phải bằng tổng byte thật.** Cửa sổ `end` là
  inclusive còn biên block là exclusive; lệch một byte mỗi đoạn làm browser
  dừng sớm (~9 kB ở chương 370) — nhìn y như "audio bị cắt".
- **`items[].i` phải là index của *document item*, không phải thứ tự đoạn.** Reader
  đánh số item theo cả mảng `items` (`buildBlockMap` dùng `index` của `items`), nên
  nếu server đếm riêng các đoạn `type == "p"` thì chỉ số lệch; click vào một đoạn
  gần cuối chương sẽ không khớp item nào và `items[0]` được chọn → **đọc lại từ đầu
  chương**. `pytb/tts/chapter_audio.py` lấy `enumerate(doc.chapter(ch)["items"])`.
- **Không bao giờ fallback về `items[0]` khi seek.** Dùng phần tử cuối
  (`items[items.length - 1]`) — "không có đoạn đó trong bundle" phải phát gần chỗ
  người dùng bấm, không phải ở đầu chương. Tương tự, `playFrom` phải lùi về đoạn
  trước khi `paragraphAt` trả `null` (bôi đen ở blockquote/footnote cuối chương),
  thay vì `index ?? 0`.
- **"Đọc từ đây" là một file khác, không phải một seek.** `?from=<item>` cắt virtual
  file ngay tại đoạn đó (`webui/tts_audio._items`) và rebase `start` về 0; audio
  *bắt đầu* ở đó nên không có seek nào để thua cuộc. Đã bỏ hẳn `currentTime = …`
  trong `playBundle`: seek phải thắng một cuộc đua (element có metadata, cú ghi
  không bị nguồn mới reset, iOS không bỏ qua vì ngoài user gesture) và trong trình
  duyệt thật nó thua — đúng triệu chứng "vẫn đọc từ đầu chương". `#t=` cũng đã bỏ.
- **Gán `audio.src` reset `playbackRate` về `defaultPlaybackRate`.** Đặt rate
  *trước* khi gán `src` (hoặc trước `loadedmetadata` của nguồn mới) thì mọi chương
  phát ở 1× dù setting là 1,5× — `playBundle` đặt lại rate trong `begin`, và
  `setRate` cập nhật cả `defaultPlaybackRate`.
- **Tô sáng phải vẽ *trước*, xoá *sau*.** `highlightParagraph` xoá mọi
  `.rd-tts-active` rồi mới `if (!element) return` — mất element thì cả band lẫn
  dấu câu biến mất cho tới đoạn kế tiếp (triệu chứng "background lúc hiện lúc
  không"). `highlightSentence` cũng từng thế với `rangeForSpan` trả null. Cả hai
  nay: không dựng được đích thì **giữ nguyên dấu cũ**, không xoá.
- **Chỉ một bộ vẽ tô sáng sống tại một thời điểm, và *quyền vẽ phải kiểm ở mỗi
  tick*.** `playBlob` gắn `timeupdate` lên element; blob bị bỏ rơi (đổi phiên,
  element mất `src` trước `ended`) không bao giờ nhận `ended` nên listener ở lại
  mãi. `useChapterBundle` giữ `painterRef`: phiên mới `takeOverPainting(detach)`
  trước khi vẽ, `onTime` bỏ qua khi `pausedRef`, khi `run !== tokenRef.current`,
  và khi `painterRef.current !== cleanup`. Bài học đo được trên emulator
  (chương 399 của 都重生了谁谈恋爱啊): một pump của bundle sống sót sau khi phiên
  đó thua đường stream — nó vẫn vẽ `i=2` trong khi thẻ chạy 1→4, thẻ nhảy lùi
  43→41, dấu câu trong cùng đoạn nhảy qua lại. Chỉ kiểm quyền lúc *đăng ký* là
  không đủ.
- **`stopPump` phải chặn cả việc *lên lịch lại*.** `pump()` cũ là
  `onTime(); frame = rAF(pump)` — nếu `onTime` kết thúc phiên (state update gọi
  `stop`, đổi token), `stopPump` huỷ một id đã chạy xong rồi, sau đó `frame` được
  gán id mới ⇒ chuỗi rAF sống tiếp vô hạn. Nay có cờ `stopped` + kiểm trước khi
  `requestAnimationFrame`: `pump` tự chết, `startPump` không hồi sinh phiên đã
  dừng. Test ghim hợp đồng: `frontend/tests/reader-tts-highlight-flicker.e2e.mjs`.
- **"Khung hình không còn tô sáng" trong probe Playwright có thể là *audio dừng*,
  không phải blink**: `route.fulfill` không phục vụ Range request nên element
  chết sau vài giây buffer đầu. Kiểm `st=playing` trong dòng `?ttsdebug=1` trước
  khi kết luận.
- **Card highlight đặt theo *byte*, không theo sample.** `meta.items[]` mang
  `bstart`/`blen` (offset trong chính file đang phát) và reader tìm đoạn bằng
  `currentTime / duration * bytes`; `start`/`dur` chỉ là ước lượng từ manifest và
  lệch thật: chương 138 của `重生之邻家双子初长成` ước lượng 494,4 s trong khi file
  dài 426,2 s. Dùng ước lượng thì card chạy nhanh hơn tiếng và dừng trước cuối
  chương (đúng lỗi "highlight nhảy liên tục, không chờ TTS"). Test
  `the card follows the audio, not the manifest's estimate` dựng hẳn một manifest
  lệch để giữ điều này.
- **Thời lượng thật phải đếm khung MP3, ở server.** Cả hai con số sẵn có đều sai:
  manifest (số sample của synthesiser) báo 494,4 s cho chương 138, còn
  `audio.duration` báo 426,2 s — và ffprobe cũng báo 426,2 s vì nó suy từ bitrate
  khung đầu; nhưng giải mã thật (`nb_read_frames`) là **20 806 khung × 1152 / 48 kHz
  = 499,4 s**. Nên `src/pytb/tts/mp3.py` đếm khung trong đúng byte range của từng
  paragraph, cache lại (LRU), và `TTSChapterCache.chapter_audio` trả `items[].dur` +
  `"exact": true`; `webui/tts_audio.meta_payload` chuyển tiếp `exact`. Khi có
  `exact`, `useReaderTts` so `currentTime` trực tiếp với `start` — không duration,
  không clamp, không trôi. Test `an exact timeline wins over the element's own
  duration` fail nếu bỏ nhánh `exact` (card trễ ở 7,5 s).
- **Card phải được lấy mẫu mỗi frame, không chờ `timeupdate`.**
  `timeupdate` chỉ bắn ~4 lần/giây nên card trễ tới 250 ms (đúng phản hồi "highlight
  chậm hơn giọng đọc một xíu"). `playBundle` chạy `requestAnimationFrame` khi trang
  visible; khi ẩn thì dừng (trình duyệt ngừng rAF) và `timeupdate` tiếp quản — xem
  `docs/read-aloud-background.md`.
- **Bảng byte không tăng dần = bảng hỏng, không dùng.** `bstart` toàn 0 (hoặc
  không tăng) làm *mọi* vị trí rơi vào paragraph cuối — card nhảy thẳng xuống đáy
  chương ngay giây đầu. Điều kiện dùng byte mapping: `exact` false, `blen > 0` cho
  mọi item, `Σ blen == meta.bytes`, và `bstart` **tăng nghiêm ngặt**. Thêm nữa, một
  tick nhảy quá `lastIndex + 3` đoạn thì coi là số rác: giữ card (hoặc dùng
  timeline), tick sau tự đuổi kịp. Test `a byte table with no offsets cannot park
  the card on the last paragraph` và `… cannot teleport the card`.
- **Tạm dừng phải sống qua một lần chờ dài.** Hai lỗi riêng biệt cùng cho ra "ấn
  tiếp tục thì đọc lại từ đầu chương": (1) pause đủ lâu thì trình duyệt nhả media
  resource, element trở lại với `currentTime = 0` nên `play()` phát lại từ giây đầu
  — `pause()` ghi `pausedAtRef {src, time}`, `resume()` đặt lại `currentTime` trước
  khi play (chỉ khi nguồn còn seekable); (2) một thứ gì đó xoá phiên *trong lúc đang
  pause* (media-session `stop` của OS, đồng bộ vị trí hai thiết bị) → `stop()` xoá
  `currentItem` nên nút play bắt đầu lại từ đoạn 1 — `resumeItemRef` giữ đoạn đang
  đọc qua `stop()` (chỉ reset khi đổi chương) và `play()` dùng nó, panel đổi nhãn
  "Đọc chương" → "Tiếp tục". Test `frontend/tests/reader-tts-resume.e2e.mjs` (2):
  bỏ nhánh restore là fail (`played from 0s`), bỏ `resumeItemRef` là fail (`from=0`).
  (3) lỗi thứ ba, user báo lại trên điện thoại: "tạm dừng lâu thì tiếp tục ở một
  đoạn **ngẫu nhiên phía trước**", trong khi nút "Đoạn trước/Đoạn sau" vẫn đúng và
  card trên thanh noti vẫn còn. Nguyên nhân: `pausedAtRef` chỉ giữ `{src, time}`,
  nên khi phải sửa (fetch `?from=`) thì nó hỏi `currentItemRef` — mà card đã bị
  đẩy lùi trong lúc pause, vì element đang giữ resource đã bị nhả vẫn phát
  `timeupdate`/`durationchange` với `currentTime = 0`. Ba chỗ sửa: `pausedAtRef`
  ghi thêm `item` (đoạn đang đọc lúc pause) và `resume()` ưu tiên nó; `onTime`
  trong `useChapterBundle` **không cập nhật card khi `pausedRef`**; `stop()`
  gán `resumeItemRef = currentItemRef` trước khi xoá (OS gửi `stop` giữa lúc pause
  thì lần bấm play sau vẫn đúng đoạn). Test thứ 4 của
  `reader-tts-resume.e2e.mjs` giả lập đúng cảnh này (nhả resource + `timeupdate`
  với `currentTime = 0`) và đòi `?from=<đoạn đã pause>`.
- **Bundle không *bắt đầu* đúng paragraph được hỏi thì nó không có paragraph đó.**
  Pre-render dừng trước cuối chương (hoặc một đoạn không render được, ví dụ dòng chỉ
  có `……`), nên `items[]` của cache thiếu đoạn đích; lúc đó *cả server* (`_items`
  trả `items[-1:]`) *lẫn* `playBundle` (`items.find(i >= from) || items[last]`) đều
  kẹp về đoạn có audio gần nhất — quá cuối thì đó là đoạn **cuối chương**, nên bấm
  "Đoạn sau" thỉnh thoảng ném card thẳng xuống đáy chương và đọc lại đúng đoạn cuối.
  `playFrom` giờ đòi `meta.items[0].i === index` mới dùng bundle; lệch thì nói bằng
  đường stream từng câu (đọc đúng đoạn được hỏi và ghi luôn vào cache, lần sau có
  bundle). Test `"Đoạn sau" plays the next paragraph even when the bundle stops
  short` fail nếu bỏ điều kiện này (card nhảy sang đoạn cuối).
- **`audio.duration` chỉ là con số *đoán* — phải chặn lại.** Với MP3 (nhất là bundle
  = nhiều MP3 ghép), element báo duration suy từ bitrate khung đầu × số byte, và nó
  còn tăng dần khi stream đang tải. Chia vị trí cho một duration sai (ví dụ 0,4 s
  cho chương 9 phút) làm **card quét hết chương trong ~3 giây** rồi đứng ở đoạn cuối
  trong khi giọng vẫn đọc. `total()` trong `useReaderTts` chỉ nhận `audio.duration`
  khi `0,6 ≤ duration / meta.total ≤ 1,6`, ngoài band thì dùng `meta.total`. Test
  `reader-chapter-pacing.e2e.mjs` ghim cả 3 kiểu sai (quá ngắn, quá dài, NaN): bỏ
  clamp là fail ngay (`two card changes 315 ms apart`).
- **Test nhịp highlight phải đo *thời gian*, không phải "có highlight".** Chạy live
  bằng `E2E_LIVE_BOOK=<path> E2E_LIVE_CHAPTER=<n> node --test
  frontend/tests/reader-chapter-pacing.e2e.mjs`: lấy mẫu mỗi 250 ms trong 20 s và
  khẳng định card không tới đoạn cuối chương.
- **`?ttsdebug=1` in ra một dòng `from/i/t/dur/meta/scale/rate/est` ở đầu trang
  đọc** kèm `console.info("[tts] …")` mỗi lần đổi đoạn. Khi người dùng báo lệch
  nhịp highlight, xin đúng dòng đó thay vì đoán.
- **Engine lạnh thì không `fill` được**: `chapter_audio(fill=…)` trả nguyên
  `missing` khi `state != "ready"`, và frontend rơi về stream. Muốn đo đường
  liền mạch thật thì phải có engine ấm (hoặc dùng số đo đã ghi trong
  `docs/read-aloud-background.md` §P2b).
- **Xoá cache audio theo khoảng là một truy vấn range, không phải vòng lặp**:
  `POST /api/tts/cache/delete-range {path, from, to, voice}` →
  `TTSChapterCache.delete_range` (seek trên index `(book, voice, ch, ver)`, xoá
  `para` bằng sub-select để không chạm trần tham số của SQLite). Endpoint mới
  phải khai trong `webui/links.py` (`/api/tts/cache/delete-range`), không thì
  `tests/test_links.py` fail.
- **Audio offline là một file Opus 24 kbps/chương, không phải bundle.** Bundle
  là MP3 111 kbps gồm hàng trăm stream nối tiếp (đo: 2,69 GB cho sách 57,6 h);
  pack nặng 0,21× bundle (2,98 MB cho chương 17,8 phút) và là **một** stream nên
  seek được. Pack nằm ở `cache/tts-offline/` (`paths.TTS_OFFLINE_DIR`), **không**
  trong `cache/tts/` — store đó giả định `<sha>.mp3` + `.json`, pack là `.ogg`.
- **`-b:a 24k` của Opus không phải trần bitrate.** VBR mặc định vượt 1,8× trên
  tín hiệu dễ (43,3 kbps cho một tone đều) và chỉ chương thật mới tình cờ nằm
  dưới; phải có `-vbr constrained` thì lời hứa "≤ ¼ bundle" mới đúng. Test
  `test_a_pack_is_a_quarter_of_the_bundle_or_less` đỏ ngay khi bỏ cờ này.
- **`activate()` của service worker xoá mọi cache không có trong danh sách.**
  Thêm cache mới (`pytb-tts-offline`) mà quên tên trong filter là một lần cập
  nhật shell xoá sạch audio user đã tải — im lặng, không lỗi.
- **Không có trần dung lượng cho pack** (`_DEFAULT_MAX_BYTES = 0`, `evict_lru` là
  no-op): user chọn giữ audio của mình. Đừng "dọn hộ" bằng cách bật lại 10 GB.
- **Pack phủ cả chương ⇒ `covered = true`.** Bundle chỉ trả lời cho đúng đoạn
  được hỏi (`items[0].i === index`), pack thì chứa mọi đoạn, nên "đọc từ đây"
  trên pack là một lần ghi `currentTime` (ngoại lệ có chủ ý của luật "`from=` là
  file khác"); bỏ nhánh này thì reader tưởng pack không phủ đoạn đó và rơi về
  stream từng câu dù audio đã nằm trên máy.
- **Chỉ trừ `total` cho file mà manifest đã index.** Bundle nằm trên đĩa nhưng
  vắng row (index dựng lại từ walk thiếu) vẫn bị xoá — nhưng trừ `files/bytes`
  của nó làm cờ `disk` clamp về 0 dù store còn dữ liệu (đã xảy ra: ui báo cache
  rỗng trong khi 1 bundle vẫn nằm đó). `delete_chapter`/`delete_range` chỉ trừ
  phần đã đếm; `files/bytes` trả về là thứ *thực sự* xoá. Test
  `test_deleting_a_range_leaves_the_size_of_the_rest_alone` ghim điều này.
- **Confirm dialog nằm ở React root riêng nên nó *đóng* panel Radix**: sau khi
  xác nhận xoá (một chương hay một khoảng), panel TTS/thiết lập tự đóng vì
  Radix coi cú pointer-down trên overlay của confirm là "interact outside". Đây
  là hành vi sẵn có, chưa sửa; e2e phải mở lại panel trước khi đọc danh sách
  (`reader-cache-range-delete.e2e.mjs`).

- **Vị trí đọc lưu *tỉ lệ cuộn*, không phải pixel.** Chương nằm trong iframe: đọc
  `contentWindow`'s `scrollingElement.scrollTop` (chế độ lật: `scrollLeft`) và ghi
  `scrollTop / (scrollHeight - clientHeight)`. Đổi cỡ chữ, bề rộng cửa sổ hay font
  là pixel trỏ sang dòng khác; tỉ lệ vẫn đúng. Đo mỗi `requestAnimationFrame`, và
  **vẫn ghi khi đang đọc aloud** (người đọc hay cuộn trước giọng).
- **Khôi phục vị trí phải chạy cả khi URL có `?n=`.** Nhánh "có `n` trong URL" từng
  `return` sớm nên link "Đọc tiếp" (`/read?path=…&n=…`) mở đúng chương nhưng về
  **đầu chương** — im lặng, vì chương đúng. Nay vị trí trong chương đọc từ sidecar
  ở cả hai nhánh, và `restoreTick` đánh thức effect khi sidecar về *sau* khi chương
  đã render (`frameReady` không đổi thì effect không chạy lại). Test
  `reader-scroll-memory.e2e.mjs`.
- **Đọc lại đúng câu = seek trong paragraph.** `partSeconds(item, part)` =
  (sample các câu trước / tổng sample) × `dur`; bundle thì seek, đường stream thì
  bỏ `part` chunk đầu. Chỉ khôi phục `item` là quay về đầu đoạn — với đoạn 4 câu
  người đọc mất đúng 3 câu. `pos.part` lưu cùng vị trí.
- **Ghim không phải highlight.** Ghim lưu `{id, ch, item, sc, quote, at}`, hợp
  danh sách theo `id` ở server và xoá bằng khoá `unbookmark`; highlight tìm lại
  chỗ bằng `quote` + `parts[]` nên **không** được rỗng `quote`. Xoá ghim bằng cách
  *bỏ id khỏi danh sách* là mất ghim của thiết bị kia (server merge, không replace).
- **Thanh tiến độ và số `%` phải vẽ qua ref, không `setState`.** Re-render
  `ReaderPage` mỗi vòng cuộn là remount iframe chương (`key={docUrl}`) — mất chỗ
  đọc, mất audio. `progressOf(sc)` ghi `style.transform`/`textContent`.
- **E2e reader giả lập phải chờ tài liệu "yên"** trước khi cuộn: `ReaderPage` đổi
  `docUrl`/`frameReady` sau lần paint đầu, tài liệu bị thay và `scrollTop` về 0 —
  cuộn quá sớm là mất công mà không báo lỗi. `reader-bookmarks.e2e.mjs` chờ 1,5 s
  sau khi `p` hiện rồi mới cuộn (và kiểm lại tỉ lệ sau 400 ms).
- **Cache tra cứu không được làm hỏng tra cứu.** Thư mục cache đọc/ghi không được
  (read-only, đầy đĩa) → coi như trượt cache. Test
  `test_the_lookup_cache_never_breaks_a_lookup` đặt một *file* đúng chỗ thư mục.
  `tests/web_support.WebUITestCase` trỏ `paths.CACHE_DIR` vào tmp: nếu không, test
  sẽ ghi vào cache thật của người dùng **và** đọc phải câu trả lời do lần chạy
  trước để lại (thứ tự test thành kết quả).

- **WebView KHÔNG có `navigator.mediaSession`.** Đo trong app: `typeof
  navigator.mediaSession === "undefined"`, nên mọi thứ dựa vào Media Session API
  (metadata màn hình khoá, nút tai nghe, thông báo) **không bao giờ chạy** trên
  Android. Vì vậy `MainActivity` giữ một `MediaSessionCompat` thật, nhận nút rồi
  gọi `window.__pytbMediaKey(action)`, và trang đẩy trạng thái sang bằng
  `PytbMedia.setState(json)` (`lib/androidBridge.mjs` ↔ `mediaController.mjs`).
  Đừng "sửa" phần audio bằng cách thêm `navigator.mediaSession.setActionHandler`
  rồi kết luận là xong: trong app nó là no-op.
- **`env(safe-area-inset-*)` luôn = 0 trong WebView.** Thanh tab / thanh đọc /
  thanh nhạc từng nằm dưới thanh điều hướng hệ thống. Nay `MainActivity` đo inset
  thật và ghi `--safe-top` / `--safe-bottom` (+ `--android-insets` để kiểm), CSS
  dùng `var(--safe-bottom)` với mặc định là `env(...)`; mọi bề mặt dính đáy đều
  đi qua biến đó. Inset được đẩy **và** hỏi lại (`PytbMedia.insets()`) vì lần đẩy
  đầu rơi vào lúc WebView còn trắng.
- **`node.click()` từ DevTools không phải user gesture** → `audio.play()` bị chặn,
  triệu chứng "bấm nút mà không có tiếng". Muốn kiểm audio trên emulator phải
  `adb shell input tap <x*dpr> <y*dpr>` (`tools/android/media_probe.mjs` làm vậy).
- **`Runtime.evaluate` treo khi màn hình tắt**: renderer bị đóng băng nên CDP
  không trả lời → một script không deadline treo **25 phút** (đã xảy ra). Mọi
  lệnh adb/evaluate trong tool phải có timeout, và case "tắt màn hình" phải đánh
  thức (`keyevent 224` + `wm dismiss-keyguard`) trước khi đọc lại.
- **`window.Audio` phải bị "spy" nếu muốn đo**: reader tạo phần tử bằng
  `new Audio()` (không nằm trong DOM), nhạc nền thì có `<audio>` trong cây — đo
  cả hai, đừng chỉ `document.querySelector("audio")`.
- **Gõ tiếng Việt vào `python - <<'PY'` là bẫy**: chuỗi có `
` viết trong heredoc
  thành xuống dòng thật và làm hỏng file JS (đã xảy ra với `media_probe.mjs`).
  Sửa bằng `edit`, đừng sửa bằng heredoc.

- **Rule CSS "trần" đè mọi utility của Tailwind.** Tailwind v4 bọc utility trong
  `@layer utilities`; CSS **không nằm trong layer nào** thắng layer đó bất kể
  specificity. Vì thế `button, input, select, textarea { font: inherit }` viết
  trần trong `index.css` đã **vô hiệu hoá mọi `text-*` trên `<button>`** —
  ở thanh tab điện thoại, "Khác" hiện 16px cạnh bốn nhãn 11px, chữ to hơn, icon
  lệch. Mọi reset phải nằm trong `@layer base`. Muốn kiểm "cân đối" thì **đo**:
  `frontend/tests/nav-mobile.e2e.mjs` đòi 5 mục cùng width/height/font-size/ô
  icon/toạ độ icon + nhãn; đưa reset ra ngoài layer là test đỏ ngay.

- **App Android là *cross-site* với server LAN, nên mọi POST bị 403.** Bundle
  chạy ở `https://localhost`, API ở `http://<lan>:5000`; `guards._same_origin_only`
  thấy `Sec-Fetch-Site: cross-site` → **403**, trong khi GET vẫn 200 nên app trông
  bình thường. Đó chính là "read aloud không có tiếng": `POST /api/tts/stream`.
  Nay guard nhận đúng origin của app (`cors.APP_ORIGINS`) — **đừng** nới rộng
  danh sách đó, và đừng thêm `*`.
- **Trang https KHÔNG tải được `<audio src="http://…">`.** Chrome chặn hẳn và
  phần tử báo `MediaError 4`; `allowMixedContent` của Capacitor không cứu media.
  Nhạc nền vì thế tải file rồi phát `blob:` (`loadTrackSrc` trong
  `music/audioPlayback.mjs`); reader đã dùng blob nên không bị.
- **`tools/android/media_probe.mjs` phải chạy nền**, không pipe qua `tail`: `adb`
  giữ fd của pipe nên lệnh trông như treo thêm ~2 phút dù script đã in xong
  (đo: 14 s thật, 140 s khi pipe). `nohup … </dev/null >log 2>&1 & disown` rồi
  `grep` log. Và **đừng chạy hai lượt song song** — chúng bấm lên cùng một máy.

- **Icon Android sinh bằng script, không sửa tay từng file.** `tools/android/
  build_icons.py <ảnh 1024×1024>` ghi 5 mật độ `ic_launcher*.png` (vuông + tròn +
  foreground adaptive) + 11 `splash.png` + `values/ic_launcher_background.xml`.
  Màu nền lấy **từ viền ảnh gốc** để mask của launcher (tròn/squircle) cắt vào
  đúng màu nền, không lộ viền. Tên hiển thị có **hai** chỗ phải cùng giá trị:
  `res/values/strings.xml` (`app_name`) và `frontend/capacitor.config.json`
  (`appName`); `npx cap sync` không ghi đè `strings.xml`. Chi tiết:
  `docs/android-release.md` §"Tên hiển thị và icon".
- **Khoá ký release của APK nằm ngoài git và không được mất.** `frontend/android/
  keystore/pytb-release.jks` + `keystore.properties` (git-ignored, `app/build.gradle`
  đọc nếu có). Mất khoá = lần cập nhật sau phải gỡ app, tức mất sách đã tải
  offline trên máy người dùng. Đừng "dọn" thư mục `frontend/android/keystore/`.
- **Server vừa khởi động thì engine TTS còn lạnh.** `ensure_warm()` trả về ngay,
  nên trước đây `POST /api/tts/stream` trả **503** trong ~20 s đầu, và trên điện
  thoại đó là "bấm nút mà không có gì xảy ra". `ENGINE.wait_until_ready()` cho
  route chờ (tối đa 25 s) rồi mới trả frame. Test
  `test_a_cold_engine_is_waited_for_instead_of_refused` canh điều này — nó patch
  `webui.api.reader.tts.ENGINE`, không phải `reader.ENGINE` của shim.

- **Trong app, đọc aloud phải phát bằng `MediaPlayer` trong foreground service,
  không bằng thẻ `<audio>` của trang.** Màn hình tắt là WebView bị freeze: timer
  đứng, `requestAnimationFrame` đứng, nên "hết chương → nạp chương sau" không bao
  giờ chạy — trình duyệt desktop thì khác (tab có audio đang phát được miễn
  freeze). `PlaybackService` (`mediaPlayback` + `setWakeMode(PARTIAL_WAKE_LOCK)` +
  `MediaSession`) và `nativeAudio.ts` (adapter thay thế `<audio>`) là đường đó;
  đo được playhead 2,5 s → 67,1 s sau 60 s `mWakefulness=Asleep`.
- **`typeof window.PytbXxx.method === "function"` KHÔNG dùng được để dò
  `addJavascriptInterface`.** Engine báo `typeof` là `object` dù method có thật,
  nên phép dò tắt cả đường native trong im lặng (app vẫn đọc bằng `<audio>`, chỉ
  hỏng khi tắt màn hình). Phải **gọi thử** trong `try/catch`.
- **`MediaPlayer` trả `Error (-38,0)` với URL `/api/tts/chapter-audio`.** Cùng URL
  đó phát được khi gọi tay, nhưng đây là *virtual file* ghép hàng chục MP3 và
  NuPlayer không nuốt nổi khi mở qua HTTP. Chữa: `PlaybackService` tải về
  `cacheDir/chapters/<hash>.mp3` rồi `setDataSource(path)` (giữ 2 file LRU).
- **Chỉ một engine phát tại một thời điểm, và engine không được chọn phải *dừng*.**
  `planPlayback()` (`audio/playEngine.mjs`) quyết định native (`PytbAudio`) hay
  thẻ `<audio>` của trang; quên `nativeStop()`/`pause()` khi chuyển đường là
  "nhiều người cùng đọc" — đúng lỗi bấm next liên tục. Luật có unit test
  `frontend/tests/playback-engine.test.mjs` (79 ms) để không phải phát hiện bằng
  tai trên điện thoại.
- **`PlaybackService` phải có `sessionToken`.** `open()` tải chương rồi mới
  `prepare`; bấm next giữa lúc tải thì luồng cũ `prepare` một `MediaPlayer` thứ
  hai cho chương đã bỏ → hai giọng. Mọi `prepare`/download kiểm số phiên của mình.
- **Probe mobile phải có watchdog.** Một trang WebView bị freeze không trả lời
  CDP, nên vòng chờ không trần treo cả tiếng (đã xảy ra). `tts_nav_probe.mjs`
  đặt trần 90 s cho toàn bộ case và thoát kể cả khi fail.
- **Chương chưa cache thì *chờ render*, đừng rơi về stream từng câu.**
  `ensureChapterSource()` gọi `POST /api/tts/cache/start` rồi poll meta; route đó
  trả **503 `tts not ready (state=loading)`** khi model chưa nạp (đúng lúc server
  vừa bật) nên phải retry ~2 s kèm một lần gọi status để kích warm-up (đo: 200
  Sau 11 s). Và **mỗi vòng poll phải `forgetBundle()`** — `loadBundle` nhớ câu trả
  lời 409 đầu tiên, không xoá thì vòng chờ hết 180 s trong khi server đang render.
  Đo: chương 5 sách `重生之邻家双子初长成` sẵn sàng sau **34 s**, 11 đoạn, không
  có request stream nào.
- **Adapter native phải có watchdog, và `ended` xét trước `error`.** Không có
  `duration` (service chết giữa download/prepare) thì `playBundle` treo và **không
  có bộ vẽ nào chạy** — đúng triệu chứng "đang đọc mà không tô sáng, không tự
  cuộn". Và chương cuối sách: service thử `n+1` → server trả **400** → `error` ⇒
  reader rơi về stream và **đọc lại chương vừa xong**. Một chương đã xong là xong.
- **Phát khi tắt màn hình phải có queue trong native.** Page bị freeze nên không
  ai nạp chương kế: `playBundle` đưa trước 2 chương qua `PytbAudio.play(...,
  queueJson)`, service tự chuyển và **bỏ qua** chương lỗi. Khi mở lại,
  `useNativeChapterCatchUp` đuổi chương theo service, không thì có hai playhead.
- **Callback của `MediaPlayer` cũ vẫn bắn sau khi đã thay player.** Trang gọi
  `play()` hai lần cho cùng chương → `open()` release player đang `prepareAsync`
  → `onError` của nó gọi `stopSelf()` và giết phiên mới (triệu chứng: native
  "chết ngay sau khi bắt đầu", lỗi -38 dù URL tốt). `release()` phải detach
  listener trước, callback phải kiểm `mp != player`, và `open()` bỏ qua khi URL
  trùng phiên đang chuẩn bị.
- **"Nhiều giọng cùng lúc" không phải lỗi của trang mà của *vòng đời player*.**
  Đo được **4 `MediaPlayer` cùng `state:started` trong một process** sau 4 lần
  bấm "Đoạn sau". Ba luật: (1) `release()` chỉ tắt `player` của *instance* đang
  giữ, mà STOP có thể rơi vào một instance vừa được `startService` tạo (player
  `null`) ⇒ phải có danh sách **static** `LIVE` và `prepare()` tắt **hết** player
  khác trước khi `start()`; (2) `open()` chỉ gọi `startForeground()` sau khi tải
  xong chương ⇒ quá 5 s Android ném
  `ForegroundServiceDidNotStartInTimeException` và **giết cả app** (mất vị trí
  đọc), nên `onStartCommand` phải lên foreground **trước mọi action**; (3) đường
  stream từng câu (`playBlob`) phát bằng thẻ của trang nên phải `nativeStop()`
  trước, không thì service đọc dưới blob. Đo bằng `dumpsys audio | grep -c
  state:started`, và đếm **hai lần cách nhau 1,2 s** (player đang wind-down vẫn
  báo `started` một nhịp ⇒ một lần đếm là báo động giả).
- **Probe mobile không được có `await` không trần.** `Runtime.evaluate` vào
  WebView đang điều hướng **không bao giờ trả lời**; promise treo làm cả lượt
  chạy treo và GUI đứng im. Mỗi lệnh CDP phải có timeout riêng (`Promise.race`
  8 s), và `setTimeout` watchdog **không được `unref()`** (unref rồi thì process
  thoát trước khi watchdog bắn). Cùng lý do: `execFileSync` của `adb` phải có
  `timeout`.
- **Service đọc tiếp được là vì nó mang queue, nên trang *phải theo* nó.** Queue
  2 chương kế trong `PlaybackService` là cách duy nhất để đọc khi WebView bị
  freeze, nhưng nó cũng có nghĩa: khi màn hình đang bật, service tự vượt ranh
  giới chương **mà không có sự kiện nào** cho trang biết — tiếng ở chương N+1,
  chữ/card/highlight ở chương N, người dùng báo là "highlight hỏng". Trang hỏi
  `nativeState()` mỗi 1 s (`hooks/useNativeChapterCatchUp.ts`); luật "có theo
  không" nằm ở `audio/followService.mjs` (`followTarget`: chỉ khi service
  `active && playing`, chương nguyên dương trong sách, nhảy ≤ **2** vì queue chỉ
  sâu 2). Theo thì **không** `stop()` service (mất chỗ đang đọc) mà chuyển vị
  trí giây → đoạn qua `adoptIndex()` rồi phát lại từ đoạn đó
  (`audio/useServiceAdopt.ts`), và đặt `autoPlayRef` để effect `[chapter]` không
  gọi `tts.stop()`. Test: `frontend/tests/reader-follows-service.e2e.mjs` (giả
  lập service bằng `window.PytbAudio`, đòi request `n=2&from=3`).
- **Theo giọng đọc thì *không được dừng* cái đang đọc.** Bản 1.14 "theo" bằng
  `nativeStop()` + phát lại từ đoạn ⇒ trên máy thật: giọng đọc sang chương mới
  được vài từ, giao diện nhảy theo, rồi **mất tiếng** (phiên bị giết, chờ server
  trả file không kịp / chương chưa render thì không bao giờ). Nay
  `audio/useServiceAdopt.ts` chỉ *tô*: pump 250 ms đọc `nativeState().position`
  → `adoptIndex` → `highlightParagraph` + `setCurrentItem`, không đụng audio.
  Test: `frontend/tests/reader-follows-service.e2e.mjs` (đòi `stop` và `play`
  **không tăng**) và `tools/android/follow_probe.mjs` trên emulator.
- **`gradlew assembleDebug` không copy lại asset frontend** khi chỉ đổi file
  trong `frontend/` (mergeAssets coi là up-to-date) ⇒ APK mới vẫn chạy bundle
  cũ, và mọi kết luận "vẫn chưa fix" là về code cũ. Kiểm bằng hash
  `ReaderPage-*.js` trong WebView so với `frontend/android/app/src/main/assets/
  public/assets/`; sửa bằng `./gradlew clean assembleDebug`. Thêm nữa, Android
  **restore dữ liệu app khi cài lại** (`allowBackup`) nên WebView có thể quay lại
  với shell cũ trong cache service worker.
- **`playableNatively` chỉ nhận URL tuyệt đối**, nên e2e nào muốn kiểm đường
  native phải đặt `localStorage["pytb.apiBase"]` — và **không** dùng
  `window.location.origin` trong `addInitScript` (script đó chạy cả trên
  `about:blank`, origin là chuỗi `"null"`, và app gọi `http://null/api/…`).
- **WebView Android không có Fullscreen API.** `document.documentElement
  .requestFullscreen()` là `undefined` trong app, nên nút toàn màn hình
  "không làm gì" chứ không báo lỗi. Toàn màn hình ở đó = ẩn system bars, và chỉ
  native làm được: `PytbMedia.setFullscreen("1"|"0")` → `WindowInsetsControllerCompat
  .hide/show(systemBars())` + `requestApplyInsets` để `--safe-bottom` về 0. Phía
  page là `applyFullscreen()` trong `lib/androidBridge.mjs` (unit test
  `android-bridge.test.mjs`).
- **Không có dữ liệu người dùng sau khi gỡ app** trừ khi manifest có
  `android:hasFragileUserData="true"` (+ `allowBackup`), thứ làm hộp thoại gỡ hiện
  ô "Keep app data" trên Android 10+. Sách offline, ghim, ghi chú đều nằm trong
  thư mục riêng của app nên mất là mất thật.
- **Comment XML không được nằm giữa các attribute của một tag.** Chèn
  `<!-- … -->` vào trong `<application …>` làm `processReleaseMainManifest`
  chết với "Error parsing AndroidManifest.xml"; đặt comment **trên** tag.
- **Tailwind v4 xoay bằng thuộc tính `rotate`, không phải `transform`.** Test nào
  đọc `getComputedStyle(x).transform` của `rotate-90` sẽ thấy `none` và kết luận
  sai là "không xoay"; đọc `rotate` trước, `transform` chỉ là fallback.
- **`MotionPanel` (trước là `features/reader/ReaderPanel.tsx`) là vỏ dialog dùng
  chung** — panel đọc, sheet điện thoại của app, hộp phím tắt đều đi qua nó, nên
  sửa hiệu ứng chỉ sửa một chỗ. Import cũ `features/reader/ReaderPanel` vẫn còn
  (shim tái xuất) cho 7 panel của reader.

- **Highlight không lưu toạ độ, nó lưu chữ** (`quote` + `pre`/`post` + `parts[]` mỗi
  đoạn) và được *tìm lại* mỗi lần vẽ. Ba cái bẫy, xem `docs/reader-highlights.md`:
  (1) **vùng chọn trên Android hay trả biên là element** (`(em,1)`, `(p,3)`) chứ
  không phải text node — phải so biên bằng `Range.comparePoint`, đừng so
  `position.node === container` (code cũ cho ra part rỗng = "bấm màu không ra gì",
  hoặc quote phình tới cuối đoạn); (2) **không dùng "indexOf đầu tiên"** cho câu
  lặp — chấm điểm ngữ cảnh (`pre`/`post`) và ưu tiên đoạn được gợi ý, vì `trim()`
  của `pre` từng làm khớp hoàn hảo ra 0 điểm; (3) **vẽ ngay từ response của POST**
  (`setQueryData`) rồi refetch nền — chờ danh sách về thì trên LAN có khoảng trống
  thấy được, và refetch lỗi là mất vết màu. Test:
  `frontend/tests/reader-highlight-stability.e2e.mjs` (5 ca, đã thử phá từng cái).

## 11. Trạng thái hiện tại (cập nhật khi commit)

- HEAD: **audio offline** — server tạo một file Opus **24 kbps**/chương
  (`src/pytb/tts/offline.py`, `cache/tts-offline/`, 5 route trong
  `webui/api/tts_offline.py`), client tải vào Cache API `pytb-tts-offline` với
  index `v2.offline.audio` và phát thẳng từ đó; panel "Audio offline" báo dung
  lượng cả sách trước khi tải, chọn khoảng chương/kbps, **không trần dung
  lượng**. Pack = **0,21× bundle** (2,98 MB cho chương 17,8 phút) ⇒ sách 57,6 h
  còn ~0,58 GB thay vì 2,69 GB (`docs/tts-offline-plan.md` §10).
  Trước đó: **APK Android** (Capacitor) build + chạy trong emulator — asset đóng
  trong app, API trỏ tới server LAN qua Cài đặt → Máy chủ, chương render bằng
  `srcdoc` để giữ same-origin; kèm `docs/android-offline.md` §2.
  Trước đó: reader **nhớ chỗ trong chương** (P0/P1 của `docs/reader-experience-plan.md`:
  `pos.sc` + `pos.part`, thanh tiến độ, ETA, đọc đêm, phím `+ - 0 b`, dấu đã đọc
  trong mục lục, ghim tách khỏi highlight, cache tra cứu 30 ngày, đọc lại đúng
  **câu**). Trước đó: reader có **33 kiểu chữ** — 29 font nhúng sẵn (64 file `.woff2`,
  **885 kB**, chỉ subset latin+vietnamese) + 4 stack hệ thống; hai stylesheet do
  `tools/fonts/build_fonts.py` sinh ra.
- Entry bundle: `index-*.js` **443,53 kB / gzip 142,44**, `index-*.css`
  **89,80 / 13,94 gzip** (64 luật `@font-face`; file font nằm ngoài JS/CSS);
  `VoicesPage-*.js`
  chỉ **10,06 / 3,88 gzip** vì route lazy; `motion-features-*.js` 101,03 /
  **34,35 gzip** (deferred).
- Test: **780 OK, 1 skip**. Frontend: **172 unit OK**, `tsc` + `vite build` sạch,
  e2e **94 test** (91 cũ + 3 của `reader-offline-audio.e2e.mjs`); lần chạy đầy đủ
  gần nhất 87 pass / 1 skip / 2 fail (`AudioLines` trên Chromium headless không
  có tiếng). Lượt này chạy riêng `reader-offline-audio` (3/3),
  `reader-tts-resume` (6/6), `reader-chapter-pacing` (3/3), `reader-keys` (5/5);
  `reader-tts-highlight-flicker` 1 fail khi chạy song song 3 file rồi pass lại
  cả hai lần (flake theo tải, không phải regression).
- Ratchet (`docs/hygiene-baseline.json`): `large_modules 0`, `long_functions 24`,
  `broad_except 76`, `silent_except 14`, `print_calls 9`, `undocumented 26`, `todo 0`,
  `frontend_big_modules 4` (>600 dòng), `frontend_god_files 0` (>1200 dòng) — hai chỉ
  số cuối quét `frontend/src`, vì `tsc` không quan tâm độ dài file. Trước khi dọn:
  6 và 1 (`ReaderPage.tsx` 2179 dòng, nay **1 105** — đã tách `panels/ReaderHeader.tsx`
  và `hooks/useReaderScroll.ts`; vẫn trên trần 600 nên `frontend_big_modules` = 4).
  `useReaderTts.ts` từng bị đẩy lên 622 dòng khi thêm nhánh audio offline → tách
  `audio/chapterSource.ts` (`resolveChapterSource` + `paragraphIndexFor`), nay
  **592**; đừng thêm vào file đó mà không tách tiếp.
- Nợ đã biết: file quá lớn — kế hoạch chia tách từng bước ở
  `docs/cleanup-large-files.md` (Python: `pytb/tts/engine.py` 1180 dòng, cách trần
  ratchet 1200 đúng 20 dòng; `job.run_translation` 461 dòng) và
  `docs/cleanup-frontend.md` (`ReaderPage.tsx` 2179 dòng/28 state/9 panel,
  `LibraryPage.tsx` 1066, `lib/api.ts` 1058, `useReaderTts.ts` 592 — **không có
  cổng nào canh kích thước frontend**, P0 của kế hoạch đó là thêm cổng); F7 rate limit; nửa `webui/` chưa chuyển sang `src/pytb_web`; shim
  tương thích chưa xoá; 2 test `AudioLines` trong
  `frontend/tests/background-audio.e2e.mjs` fail trên mọi revision (headless
  Chromium không có tiếng) — trần mong đợi là 72 pass / 2 fail. Route `music`
  từng shift **0,135** thật (không phải flake): danh sách nhạc cao 368 px lúc
  `isLoading` rồi 1258 px khi 15 bài về, đẩy card "Trình phát" từ y=720 xuống
  y=1610. Đã sửa bằng `MusicTrackListSkeleton` (6 hàng × **đúng 65 px** như hàng
  thật, đủ cao để card trình phát nằm dưới màn hình trong lúc tải) → đo lại 0.
  Chạy full song
  song (không `--test-concurrency`) thì thỉnh thoảng thêm 1 test timeout bất kỳ
  do tải; đó là flake, không phải regression — chạy lại riêng test đó để xác nhận.
