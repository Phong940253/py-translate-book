# Kế hoạch dọn code frontend (React)

> Phạm vi: **chỉ `frontend/src`**. Kế hoạch phần Python ở `cleanup-large-files.md`.
> Mục tiêu là *move-only*: tách file/hàm khổng lồ thành đơn vị đọc được trong một
> lần, **không đổi hành vi, không đổi DOM, không đổi `data-testid`, không đổi
> chuỗi `t()`**. Bộ e2e hiện có là hợp đồng: nó phải xanh trước và sau mỗi bước.

Số đo trên HEAD `f119d5f`.

## 0. Số đo

### File lớn nhất

| file | dòng | hình dạng |
|---|---|---|
| `features/reader/ReaderPage.tsx` | **2179** | 1 component `ReaderPage()` chiếm dòng 176–2179 (**~2000 dòng**), 28 `useState`, 26 `useEffect`, 17 `useCallback`, 9 `useQuery`, 9 `useMutation`, ~~1000 dòng JSX |
| `features/library/LibraryPage.tsx` | 1066 | 1 component `LibraryPage()` 115–1066 (~950 dòng) |
| `lib/api.ts` | 1059 | 71 hàm export, không chia nhóm; 0 component |
| `features/reader/useReaderTts.ts` | 1055 | 1 hook = 3 player: WAV theo câu, bundle cả chương, media session |
| `features/jobs/JobPage.tsx` | 699 | `RulesView` (102–202) + `JobPage()` 202–699 (~500) |
| `lib/copy.ts` | 614 | bảng chuỗi (dữ liệu, không sửa) |
| `features/music/MusicPage.tsx` | 597 | `MusicPage()` 59–565 (~500) + `ImportProgress` |
| `features/music/MusicPlayer.tsx` | 462 | 1 component, không có helper |
| `features/jobs/NewJobPage.tsx` | 457 | 1 component 85–457 (~370) |
| `features/reader/readerDom.ts` | 415 | hàm thuần trong iframe — ổn |
| `lib/offline.ts` | 399 | ổn |

Ba file tiếp theo đều dưới 400 (`ChapterTable` 317, `KeysPage` 314, `ImportDialog`
276): **không phải vấn đề**, đừng đụng.

### Ranh giới cụ thể trong `ReaderPage.tsx` (đây là bản đồ để tách)

| dòng | nội dung |
|---|---|
| 1235–1358 | `<header>` thanh trên (tên sách, nút công cụ, tiến độ) |
| 1359–1474 | `<iframe>` khung đọc + block map + bắt selection |
| 1475–1527 | panel **Mục lục** (`tocOpen`) |
| 1528–1550 | sheet **Footnote** (`footnote`) |
| 1551–1833 | panel **Đọc aloud / TTS** (`ttsOpen`) — **283 dòng**, to nhất |
| 1834–1890 | panel **Tìm trong sách** (`searchOpen`) |
| 1891–1945 | panel **Ghi chú & đánh dấu** (`annOpen`) |
| 1946–1963 | dialog **Giải thích** (`lookupOpen`) |
| 1964–2096 | panel **Cài đặt đọc** (`settingsOpen`) — 133 dòng |
| 2097–2140 | menu **Công cụ** cho điện thoại (`data-testid="reader-menu"`) |
| 2141–2179 | dialog **Phím tắt** (`data-testid="reader-shortcuts"`) |

Và các cụm hook đã có ranh giới rõ (số dòng là của khối, không phải của một hàm):

| dòng | cụm | tên hook đề xuất |
|---|---|---|
| 271–420 | `metaQuery`/`stateQuery`/`chapterQuery`/`annotationsQuery`, `chapter`, `total`, `blocksRef`, `jumpChapter` | `useReaderDoc` |
| 422–533 | `cacheStatus`, `inspectCache`, `chapterCacheQuery`, 6 mutation cache | `useTtsCacheControls` |
| 442–475 | `createAnn`/`deleteAnn`/`editAnn` + `annFocus` | `useAnnotations` |
| 534–640 | đồng bộ vị trí hai thiết bị + `applyRemotePosition` + thống kê đọc | `useReaderSync` |
| 732–930 | selection, footnote, `applyFrameTheme`, `handleFrameLoad`, `rebuildBlocks` | `useReaderSelection` |
| 994–1070 | bàn phím (kể cả listener trên `contentWindow` của iframe) | `useReaderShortcuts` |
| 1073–1160 | search state + `chapterHits`/`hitIndex` | `useReaderSearch` |

### Không có cổng nào canh kích thước frontend

`tools/qa/hygiene.py` chỉ quét `src/pytb`, `webui`, `apps` (Python). `tsc` không
quan tâm độ dài, e2e cũng vậy — nên `ReaderPage.tsx` lớn lên mà không có gì chặn.
Đó là lý do P0 dưới đây tồn tại.

Hợp đồng phải giữ nguyên trong suốt kế hoạch: **32 `data-testid`**, **736 chỗ gọi
`t()`**, `aria-label` tiếng Việt (e2e bám vào chúng, ví dụ `"Tạm dừng đọc"`,
`"Tiếp tục đọc"`, `"Đọc aloud / TTS"`).

## 1. Nguyên tắc

1. **Move-only**: một commit = một hook/panel. Không sửa logic, không đổi tên prop
   công khai, không "tiện tay" đổi style.
2. **Tách theo nguồn trạng thái, không theo số dòng.** Một hook = một nguồn sự thật
   (position, search, cache, media). Tách một khối JSX mà vẫn để 20 state ở
   `ReaderPage` là đổi chỗ chứ không phải dọn.
3. **Panel nhận props, không nhận closure.** Panel mới chỉ nhận đúng thứ nó dùng;
   nếu danh sách props dài quá ~10, nghĩa là state chưa được tách đúng chỗ.
4. **Không tách đôi thứ đi theo cặp**: `ReaderPanel` + `useExitVisible` + `forceMount`
   + `MotionProvider` phải nằm trong cùng một file panel (AGENTS §9 — `AnimatePresence`
   không animate được dialog của Radix, và dialog render ở root riêng phải tự bọc
   `MotionProvider`).
5. **Không tạo state mới, không đổi key react-query, không đổi thứ tự fetch** trong
   bước dọn dẹp. Đổi cache key là chuyện khác.
6. **Test theo bước**: `npx tsc --noEmit` + `node --test frontend/tests/*.test.mjs`
   luôn luôn; e2e của vùng đang sửa sau mỗi commit; cả bộ sau mỗi 2–3 commit.
7. **Hàm thuần phải ra `lib/`** để có unit test: bảng byte/TTS timeline, phân trang
   chương, format ngày… Hiện logic nhịp highlight chỉ được canh bằng e2e (chậm,
   flaky dưới tải) — tách ra là cách để nó có test 10 ms.

## 2. Thứ tự

| # | việc | vì sao ở vị trí này | ước lượng |
|---|---|---|---|
| **P0** | thêm cổng đo kích thước frontend vào `hygiene.py` | phải có số trước khi dọn, và không cho tái phát; rủi ro ~0 | 1 h |
| **P1** | `lib/api.ts` → `lib/api/*` | cơ học, rủi ro ~0, tạo tiền lệ "move-only" cho các bước sau | 1 h |
| **P2** | `useReaderTts.ts` → 4 file + 2 module thuần | sinh bug nhiều nhất, và tách ra là cách duy nhất để logic nhịp/byte có unit test | 1 ngày |
| **P3** | `ReaderPage.tsx` → 7 hook | state là gốc; làm trước khi tách JSX thì panel có props gọn | 1 ngày |
| **P4** | `ReaderPage.tsx` → 9 panel + 3 khối khung | JSX ~1000 dòng; mỗi panel một commit, dễ rollback | 1 ngày |
| **P5** | `LibraryPage.tsx` → 4–5 file | file lớn thứ hai; có CLS/layout-shift e2e canh | 0,5 ngày |
| **P6** | `JobPage`, `MusicPage`, `MusicPlayer`, `NewJobPage` | nhỏ hơn, làm sau cùng | 0,5–1 ngày |

## 3. Từng bước

### P0 — cổng đo (không đổi code sản phẩm)

Thêm vào `tools/qa/hygiene.py` (giữ một công cụ duy nhất, không thêm linter):

- `frontend_big_modules`: số file `frontend/src/**/*.{ts,tsx}` **> 600 dòng**;
- `frontend_god_files`: số file **> 1200 dòng**.

Baseline hôm nay: **6** và **1**. Chạy `--write` để khoá. Sau mỗi phase dưới đây,
con số này *phải* giảm; nếu nó tăng thì commit đó sai.

### P1 — `lib/api.ts` (1059 → 6 file ≤ 250 + `index.ts`)

| file | chứa |
|---|---|
| `lib/api/http.ts` | `request()`, xử lý lỗi, base url |
| `lib/api/types.ts` | `Job`, `LibraryEntry`, `ReaderMeta`, `TtsChunk`, … |
| `lib/api/jobs.ts` | job list/detail/create/start/stop/delete, chapters, chapter log (`?part=io`), SSE url |
| `lib/api/reader.ts` | doc/meta/toc/chapter/state/annotations/search |
| `lib/api/tts.ts` | voices/status/stream/chapter-audio/cache (inspect, delete-range, prerender) |
| `lib/api/library.ts` + `music.ts` + `config.ts` | thư viện, nhạc, cấu hình |
| `lib/api/index.ts` | **re-export tất cả** để 40+ chỗ `from "../lib/api"` không phải sửa |

Ràng buộc: `tests/test_links.py` đọc **literal `/api/...`** trong `frontend/src`
(nó walk cả thư mục nên không cần sửa test) — path phải vẫn là chuỗi literal
trong file mới, và query string vẫn phải nằm ngoài literal (bài học từ
`getJobChapterLog`: `` `${base}?part=io` `` chứ không phải `` `/log${suffix}` ``).

Xong khi: `wc -l lib/api.ts` = 0 (file bị xoá) hoặc chỉ còn re-export; `tsc` sạch;
`python -m unittest tests.test_links` xanh; bundle không đổi quá ±0,5 kB.

### P2 — `useReaderTts.ts` (1055 → 4 file ≤ 350 + 2 module thuần)

| đích | lấy từ | nội dung |
|---|---|---|
| `lib/ttsTimeline.ts` | `playBundle` 521–785 | **hàm thuần**: `canUseBytes(meta)`, `cardIndexAt(position, meta)`, `totalDuration(audioDuration, meta)`, `byteRanges(meta)` — tất cả quy tắc đã học: bảng byte phải tăng nghiêm ngặt + `Σ blen == bytes`, `total()` chỉ nhận `audio.duration` trong band 0,6–1,6, `exact` thì so trực tiếp `currentTime` với `start`, nhảy quá 3 đoạn là số rác |
| `reader/audio/useParagraphAudio.ts` | 359–434 | `fetchParagraph`, `primeCache`, `paragraphAudio` (WAV từng câu) |
| `reader/audio/useChapterBundle.ts` | 435–520, 521–785 | `playBlob`, `loadBundle`, `playBundle` (dùng `lib/ttsTimeline.ts`) |
| `reader/audio/useMediaSession.ts` | 1000–1055 | `registerMediaSource`, `claimMediaOwner`, `setMediaOwnerPlaybackState`, freeze watchdog — **chỉ một** owner được ghi `navigator.mediaSession` |
| `useReaderTts.ts` (còn) | 94–358, 786–930 | state machine: `playFrom`, `play`, `pause` (`pausedAtRef`, `droppedRef`), `resume` + `watchRestarted`, `seek`, `test`, `voice`/`rate` |

Interface trả về **giữ nguyên** (`state, error, debugText, currentItem, resumeItem,
voice, setVoice, rate, setRate, voices, status, statusQuery, play, pause, resume,
toggle, stop, seek, test, testing, speakFrom`) — `ReaderPage`/`ReaderPanel` không
phải sửa một dòng.

Thưởng kèm (làm trong cùng phase vì là lý do chính để tách): thêm
`frontend/tests/tts-timeline.test.mjs` (~10 test) khoá 4 quy tắc trên, để
`reader-chapter-pacing.e2e.mjs` không còn là nơi duy nhất canh nhịp highlight.

Test: `reader-tts-resume` (3), `reader-chapter-audio` (10), `reader-tts-highlight`,
`reader-chapter-pacing`, `background-audio` (biết trước 2 fail: headless không có tiếng),
`audio-playback.test.mjs`, `background-audio.test.mjs`.

### P3 — `ReaderPage.tsx`: tách 7 hook (~2179 → ~1100)

Thứ tự cố định, commit riêng từng cái:

1. `useReaderSearch.ts` (1073–1160) — đơn giản nhất, làm trước để thử quy trình.
2. `useTtsCacheControls.ts` (422–533) — 3 query + 6 mutation; đây là chỗ dễ sai
   nhất khi tách (invalidate phải giữ đúng key).
3. `useAnnotations.ts` (297–313, 442–475 + `annFocus`).
4. `useReaderDoc.ts` (271–420) — query + `blocksRef` + `jumpChapter`; **không** đụng
   `chapterRef`/`totalRef` (chúng là mirror cho callback, AGENTS §9).
5. `useReaderSync.ts` (534–640) — hai thiết bị: write chỉ `pos`+`settings`, chỉ tiến,
   guard 30 s; **cộng** thống kê đọc (nếu tách riêng thì được 2 hook, ưu tiên đúng).
6. `useReaderSelection.ts` (732–930) — selection nhiều `<p>` → `parts[]`, footnote,
   `applyFrameTheme`, `handleFrameLoad`.
7. `useReaderShortcuts.ts` (994–1070) — `Space`/`←→`/`↑↓`/`T`/`/`/`N`/`Esc`/`?`,
   **listener gắn cả vào `contentWindow`** của iframe (AGENTS §10c).

Test sau mỗi commit: `reader-keys` (4), `reader-selection`, `reader-sync`,
`reader-search-layout`, `reader-autoadvance`, `reader-typography`.

### P4 — `ReaderPage.tsx`: tách JSX (~1100 → ≤ 500)

| file mới (`features/reader/panels/`) | dòng hiện tại | ghi chú |
|---|---|---|
| `TocPanel.tsx` | 1475–1527 | danh sách chương + `tocQuery` |
| `FootnoteSheet.tsx` | 1528–1550 | |
| `TtsPanel.tsx` | 1551–1833 | 283 dòng: voice/rate/nghe thử/pre-render/xoá cache theo khoảng; có thể tách tiếp `TtsCacheBlock.tsx` |
| `SearchPanel.tsx` | 1834–1890 | |
| `NotesPanel.tsx` | 1891–1945 | |
| `LookupDialog.tsx` | 1946–1963 | |
| `SettingsPanel.tsx` | 1964–2096 | `--rd-*` token: đổi setting phải vẫn ghi vào `settings` + `localStorage` |
| `MobileMenu.tsx` | 2097–2140 | giữ `data-testid="reader-menu"`, mỗi hàng ≥ 40 px (e2e `ui-a11y` đo) |
| `ShortcutsDialog.tsx` | 2141–2179 | giữ `data-testid="reader-shortcuts"` |
| `ReaderHeader.tsx` | 1235–1358 | thanh trên |
| `ReaderStage.tsx` | 1359–1474 | `<iframe>` + block map + selection listener |
| `ReaderBottomBar.tsx` | sau 2179 | thanh dưới + `--tts-bar-height`/`--bgm-bar-height` do chính thanh công bố qua `ResizeObserver` |

Ràng buộc cứng: mỗi panel phải mang theo `ReaderPanel`/`useExitVisible`/`forceMount`
của nó; dialog nào render ở root riêng phải tự bọc `MotionProvider`.

Test: `motion-dialog`, `motion-toast`, `ui-a11y`, `reader-selection` (thanh nổi
xếp theo biến chiều cao + `--bar-gap`), `reader-typography` (khoảng đoạn `--rd-gap`).

### P5 — `LibraryPage.tsx` (1066 → ≤ 400 + 5 file)

- `useLibraryIndex.ts` — `libraryQuery`, polling/refresh, optimistic update.
- `LibraryToolbar.tsx` — chip lọc (phải `flex-nowrap` + cuộn ngang, AGENTS §10c),
  ô tìm, sắp xếp (`LibrarySort`).
- `ContinueShelf.tsx` — kệ "Đọc tiếp" (126 px; placeholder phải đúng chiều cao).
- `BookGrid.tsx` + `BookCard.tsx` (thẻ: cover 2:3, tiến độ, badge audio).
- `PreviewDrawer` đã có file riêng (`BookDrawer.tsx`) — không đụng.

Test: `library-page.e2e.mjs`, `layout-shift.e2e.mjs` (**CLS của route phụ thuộc dữ
liệu**, AGENTS §10c: skeleton phải cao đúng chiều cao thật), `ui-a11y`,
`statistics-layout.e2e.mjs` (nếu dùng chung card).

### P6 — phần còn lại

- `JobPage.tsx` (699 → ≤ 300): `jobs/RulesView.tsx` (102–202 → file riêng),
  `jobs/useJobStream.ts` (SSE + fallback poll 2 s), `jobs/JobParamsCard.tsx`,
  `jobs/JobSummaryCard.tsx`. Test: `job-pill`, `job-chapter-log`, `job-errors.test.mjs`.
- `MusicPage.tsx` (597 → ≤ 300): `music/TrackList.tsx` (giữ `MusicTrackListSkeleton`
  65 px/row), `music/ImportProgressPanel.tsx` (565–597). Test: `music-playlists`,
  `layout-shift` (route `music`).
- `MusicPlayer.tsx` (462 → ≤ 250): `music/useAudioElement.ts` (element ↔ `playerStore`,
  không duck nhạc khi đọc aloud — quyết định của user), `MusicPlayerBar.tsx` (JSX).
  Test: `music-volume.test.mjs`, `audio-playback.test.mjs`, `media-controller.test.mjs`.
- `NewJobPage.tsx` (457 → ≤ 250): `jobs/useJobForm.ts` (state + draft `localStorage`),
  `jobs/EngineFields.tsx`, `jobs/ChapterRangeFields.tsx`. Test: `job-edit-params.test.mjs`.

## 4. Đo và kiểm

```bash
cd /f/learning/py-translate-book/frontend

# kích thước (nguồn của P0)
find src -name "*.ts" -o -name "*.tsx" | xargs wc -l | sort -rn | head -12

npx tsc --noEmit && npm run build          # phải sạch, bundle ~411 kB / 132 gzip
timeout 240 node --test tests/*.test.mjs   # 88 unit (node hay treo → luôn timeout)
npx vite preview --port 4173 --strictPort  # cho e2e
E2E_BASE_URL=http://127.0.0.1:4173/ \
  timeout 400 node --test --test-concurrency=4 tests/*.e2e.mjs   # 76 test / 74 pass / 2 fail
python -m unittest               # 668 OK / 1 skip (backend không được đổi)
python tools/qa/hygiene.py       # baseline + 2 chỉ số frontend mới của P0
```

Tiêu chí "xong" của cả kế hoạch:

| chỉ số | hôm nay | sau khi xong |
|---|---|---|
| file > 600 dòng | 6 | **0** |
| file > 1200 dòng | 1 | **0** |
| file lớn nhất | 2179 | ≤ 500 (`ReaderPage.tsx`) |
| unit test frontend | 88 | ≥ 100 (thêm `tts-timeline`, `library` helpers) |
| e2e | 76 / 74 pass / 2 fail | không đổi (2 fail `AudioLines` là biết trước) |

## 5. Không làm

- **Không đổi thư viện state** (zustand/jotai) hay thêm lớp store mới. Không đổi
  key react-query. Đây là dọn code, không phải đổi kiến trúc.
- **Không viết lại thành "một component một file"**. 300–500 dòng/component là
  bình thường; cái đáng sợ là 2000 dòng/component.
- **Không đụng `lib/copy.ts`** (614 dòng, là bảng chuỗi; 736 `t()` đang đọc nó).
- **Không đụng `readerDom.ts` (415), `offline.ts` (399), `Copy`/`theme`/`toast`**:
  dưới ngưỡng, và `readerDom` là nơi dễ vỡ nhất (selection nhiều `<p>`).
- **Không đổi bộ e2e** để "cho dễ": nếu một bước làm test phải sửa, bước đó đã đổi
  hành vi.
- **Không tách `ReaderPage` theo kiểu "hooks folder cho đẹp"** mà không đo: mỗi lần
  tách phải làm `wc -l` của file chính giảm thật.

## 6. Trạng thái (đã làm)

P0 + P1–P5 xong một phần, mỗi bước một commit, e2e là hợp đồng:

| Bước | Commit | Kết quả |
|---|---|---|
| P0 | (trong P1) | `hygiene.py` đo `frontend_big_modules` (>600) và `frontend_god_files` (>1200) |
| P1 | `Frontend P1` | `lib/api.ts` 1059 → `lib/api/{http,types,jobs,reader,tts,library,music,config}.ts` + barrel; bundle 411,37 → 384,48 kB |
| P2 | `Frontend P2` | `useReaderTts.ts` 1055 → 585; `audio/{useParagraphAudio,useChapterBundle,useMediaSession,ttsTypes}.ts`; `lib/ttsTimeline.mjs` + 8 unit test |
| P3 | `Frontend P3 (slice 1,2)` | `hooks/{useTtsCacheControls,useReaderSearch,useReaderAnnotations,useReaderShortcuts,useReadingStats}.ts`; `ReaderPage.tsx` 2179 → 1142 |
| P4 | `Frontend P4` | 9 panel thành component trong `features/reader/panels/`; `settings.ts`, `chapterTitle.ts`, `formatEta.ts`, `lib/num.ts` tách ra |
| P5 | `Frontend P5 (slice 1)` | `useLibraryQuery.ts`; `LibraryPage.tsx` 1066 → 983 |

Còn lại: `ReaderPage.tsx` vẫn 1142 dòng (mục tiêu ≤ 500): `useReaderDoc` (query +
boot/điều hướng), `useReaderSync` (lưu vị trí đọc), `useReaderSelection` (bôi đen)
và iframe (`applyFrameTheme`/`handleFrameLoad`) chưa tách. P5 phần còn lại: lưới
card + menu ngữ cảnh của `LibraryPage`. P6: `JobPage` 699, `MusicPage` 597,
`MusicPlayer` 462, `NewJobPage` 457.

Số đo hiện tại so với mục tiêu §4: file > 600 dòng **4** (mục tiêu 0), file
> 1200 dòng **0** ✅, file lớn nhất 1142, unit test frontend **96** (mục tiêu ≥ 100),
e2e 77 test / 2 fail `AudioLines` (không đổi).
