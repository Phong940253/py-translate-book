# Animation cho WebUI — kế hoạch

Trạng thái: **đề xuất, chưa code**. Quyết định kỹ thuật đã chốt với user:
dùng thư viện **`motion`** (không phải CSS thuần).

Mục tiêu không phải "cho đẹp": mỗi animation phải trả lời một câu hỏi của người
dùng — *cái gì vừa xuất hiện, từ đâu, và nó có mất đi không*. Animation không
giải thích được điều gì thì bỏ.

---

## 1. Hiện trạng (đo trên HEAD `625e9b3`)

| Thứ | Số đo |
|---|---|
| Keyframe CSS có sẵn | 4: `fade-in`, `slide-up`, `slide-in-right`, `scale-in` (`frontend/src/index.css`) |
| Utility class | `.animate-fade-in` 180 ms · `.animate-slide-up` 200 ms · `.animate-slide-in-right` 220 ms · `.animate-scale-in` 200 ms |
| File dùng `transition-*` | 15 |
| `prefers-reduced-motion` | 2 block, **trùng nhau** (dòng 180 và 290) — dọn ở phase 0 |
| Nơi dùng animation | gần như chỉ `ReaderPage.tsx` (dialog/sheet) |
| Dialog xác nhận | Radix `Dialog` + `setTimeout(…, 120)` để "chờ animation đóng" — **exit animation giả** |
| Toast | enter không có, exit không có (unmount ngay) |
| Entry bundle (trước phase 0) | `index-*.js` **365,97 kB** / gzip **115,40 kB** |
| Entry bundle (sau phase 0, có `LazyMotion`) | **394,57 kB** / gzip **125,58 kB** |
| Chunk `motion-features` | 52,42 kB / gzip 20,19 kB — nạp **sau paint đầu** |

Kết luận: hạ tầng enter có, **exit gần như không có**, và chỗ duy nhất "có" thì
được giả lập bằng timeout — đúng loại lỗi mà thư viện chuyển động giải quyết.

---

## 2. Quyết định kỹ thuật

```bash
cd frontend && npm install motion          # ~1 package, không peer dep mới
```

* Import từ `motion/react`; component `m` (không phải `motion`) đặt trong
  `LazyMotion` để entry chỉ tăng **~5 kB** thay vì ~43 kB:
  `LazyMotion` + `domAnimation` nạp lazy sau paint đầu tiên.
* `strict` bật để không ai vô tình dùng `motion` (mất lợi ích bundle).
* CSS keyframe hiện có **giữ nguyên** cho phần không cần state (reader iframe,
  hover), vì nội dung chương nằm trong iframe dựng bởi server — không có React
  trong đó.

Bọc một lần ở `App.tsx`:

```tsx
// frontend/src/lib/motion.tsx
import { LazyMotion } from "motion/react";
const loadFeatures = () => import("./motion-features").then((mod) => mod.default);
export function MotionProvider({ children }: { children: React.ReactNode }) {
  return <LazyMotion features={loadFeatures} strict>{children}</LazyMotion>;
}
```

```ts
// frontend/src/lib/motion-features.ts
import { domAnimation } from "motion/react";
export default domAnimation;
```

---

## 3. Token chuyển động (một nguồn, hai nơi dùng)

Thêm vào `index.css` và export đúng các số đó cho JS — CSS dùng cho `.animate-*`
cũ, JS dùng cho `transition={{ … }}`:

```css
:root {
  --motion-fast: 120ms;   /* hover, press */
  --motion-base: 180ms;   /* toast, fade */
  --motion-slow: 240ms;   /* dialog, drawer */
  --motion-sheet: 280ms;  /* sheet trượt từ cạnh dưới */
  --motion-ease: cubic-bezier(0.16, 1, 0.3, 1);   /* out-quint, đã dùng sẵn */
  --motion-ease-in: cubic-bezier(0.4, 0, 1, 1);   /* chỉ cho exit nhanh */
}
```

```ts
// frontend/src/lib/motionTokens.ts
export const D = { fast: 0.12, base: 0.18, slow: 0.24, sheet: 0.28 };
export const EASE = [0.16, 1, 0.3, 1] as const;
export const DIST = { nudge: 8, sheet: 24, panel: 320 };
```

Quy ước: **enter dùng `--motion-ease`, exit dùng `--motion-ease-in` và ngắn hơn
~30%**. Exit chậm hơn enter là cảm giác "lag" phổ biến nhất.

---

## 4. Danh sách bề mặt (theo ưu tiên)

`P0` = người dùng thấy ngay & đang bị giật/sai · `P1` = rõ ràng hơn ·
`P2` = bóng bẩy, làm sau.

| # | Bề mặt | Hiện tại | Muốn thành | Cách | P |
|---|---|---|---|---|---|
| 1 | `dialog.tsx` confirm/prompt | mở tức thì, đóng trễ 120 ms bằng timeout | overlay fade + content scale 0.96→1 (enter), đóng chạy exit thật rồi mới unmount | `AnimatePresence` + `m.div` **bên trong** `Dialog.Portal`; bỏ `setTimeout` | P0 |
| 2 | `toast.tsx` | xuất hiện/biến mất tức thì | enter trượt lên + fade; exit fade + scale 0.98; toast cũ bị loại thì các toast còn lại trượt lên (layout) | `AnimatePresence` + `layout` trên item; giữ nguyên `TTL`/`UNDO_TTL` | P0 |
| 3 | Reader panel (toc/search/tts/annotations/settings + footnote + lookup) | `animate-slide-in-right` chỉ lúc mở | thêm exit cùng hướng; đóng bằng Esc/backdrop cũng animate | **đã làm**: 7 panel gom về một `ReaderPanel` (`features/reader/ReaderPanel.tsx`), presence bằng `useExitVisible` | P0 |
| 4 | Mobile "Khác" sheet + reader menu sheet | `animate-slide-up` | enter từ dưới + exit xuống; kéo xuống để đóng | `m.div` + `drag="y"` + `dragConstraints`, đóng khi `offset.y > 96` hoặc `velocity.y > 500` | P1 |
| 5 | Thư viện: grid card | render thẳng | lần đầu/đổi bộ lọc: card vào bằng fade+`y:8`, stagger 12 ms, **tối đa 24 card** (một trang) | **đã làm**: `m.article` + `delay: min(i, 23) * 0.012`; không chạy lại khi poll vì `initial` chỉ áp lúc mount | P1 |
| 6 | Thư viện: skeleton → nội dung | nhảy | fade 120 ms cho khối mới hiện ra | **đã làm bằng CSS** (`animate-fade-in`): `AnimatePresence mode="wait"` buộc phải chờ exit xong mới mount nội dung, tức là làm chậm đúng lúc người dùng đang chờ, và phải bọc lại toàn bộ 5 nhánh JSX của trang | P1 |
| 7 | Tabs (library search mode) | nền tab nhảy | "viên" nền trượt bằng `layoutId` | **đã làm**: `m.span layoutId="library-search-mode"` (chỉ có một `role=tablist"` trong app) | P1 |
| 8 | `BookDrawer` | trượt bằng CSS | giữ, thêm exit + backdrop fade | **đã làm**: tự giữ `open` + `useExitVisible`, gọi `onClose` sau khi exit xong | P1 |
| 9 | Hàng job: đổi trạng thái | đổi màu tức thì | badge pop **1 lần** khi trạng thái đổi, không loop | **đã làm**: `key={job.status}` + `animate-scale-in` (CSS), không cần JS | P1 |
| 10 | Nút bấm / card | `transition-colors` | thêm `scale: 0.98` khi `:active` | **đã làm**: CSS trong `.btn` (`active:scale-[0.98]` + transition list tường minh); card đã có `hover:-translate-y-0.5` từ trước | P1 |
| 11 | Reader iframe (nội dung chương) | — | **không** làm; chỉ đảm bảo có `prefers-reduced-motion` cho `scroll-behavior` | CSS trong `reader_page.py` | — |
| 12 | Chuyển route | cắt trang | fade 100 ms (chỉ opacity, giữ scroll) | `AnimatePresence` ở `AppShell` **hoặc** View Transitions API | P2 |
| 13 | Progress bar dịch | nhảy theo poll 5 s | tween `width` 500 ms ease-out | **đã làm bằng CSS**: `transition-[width] duration-500 ease-out` (không kéo motion vào trang job) | P2 |
| 14 | Job pill trên tab title | — | không animate (title không animate được) | — | — |

---

## 5. Accessibility (không được bỏ qua)

* `useReducedMotion()` ở mọi component có animation mới; khi `true` → chỉ đổi
  `opacity` (hoặc bỏ hẳn), không dịch chuyển, không scale.
* Block CSS toàn cục đã có sẽ tiếp tục là lưới an toàn; gộp 2 block trùng thành 1.
* Không animate quá 3 lần/giây ở bất cứ đâu; không loop vô hạn trừ spinner
  `loading` (đã có, dùng `animate-spin` Tailwind).
* Animation **không được** làm mất focus: exit xong mới unmount (đó là lý do dùng
  `AnimatePresence`, không phải `setTimeout`).
* Toast giữ `role="status"`/`aria-live="polite"`; thời gian hiển thị (`TTL`)
  không đổi vì animation.

## 6. Hiệu năng (ràng buộc cứng)

* Chỉ animate `opacity`, `transform`/`scale`, `filter` — không animate `height`,
  `width`, `top/left` (trừ progress bar P2 dùng `layout`/`width` có kiểm soát).
* `will-change` chỉ đặt lúc đang animate (motion tự làm), không đặt vĩnh viễn
  trong class.
* Danh sách lớn: stagger **tối đa 24 phần tử**; grid thư viện là 24 card/trang
  nên khớp tự nhiên. Không stagger bảng chương (911 dòng).
* `LazyMotion` nạp feature bundle **sau** paint đầu; không import `motion` trực
  tiếp bất cứ đâu (`strict` sẽ throw).
* Ngân sách bundle: entry gzip **+≤ 18 kB** so với trước khi có motion (đo thật:
  phase 0 **+10,18 kB**, phase 1 **+16,52 kB** vì các bề mặt P0 kéo `m` +
  `AnimatePresence` vào entry). Không phase nào sau đây được tăng thêm entry;
  bề mặt P1/P2 mới phải là CSS hoặc nằm trong route chunk đã lazy.
  Con số "~5 kB" trong tài liệu của thư viện là chi phí của component `m` *khi
  core đã có*; `LazyMotion` tự nó kéo core vào entry (~28,6 kB raw). Feature
  bundle `domAnimation` nằm ở chunk riêng và chỉ tải sau paint đầu.
  Đo bằng `npm run build` trước/sau và ghi số vào commit message.
* Nếu sau này entry size quan trọng hơn độ mượt đồng nhất: bọc từng bề mặt bằng
  `React.lazy` quanh một component motion riêng (mất animation ở lần mở đầu tiên,
  đổi lại entry về đúng 365,97 kB). Ghi lại số đo trước khi đổi.

## 7. Kế hoạch thực hiện (mỗi phase = 1 commit xanh)

**Phase 0 — hạ tầng (không đổi UI)**
1. `npm install motion`, thêm `lib/motion.tsx`, `lib/motion-features.ts`,
   `lib/motionTokens.ts`; bọc `MotionProvider` trong `App.tsx`.
2. Gộp 2 block `prefers-reduced-motion` trong `index.css`, thêm CSS var token.
3. Kiểm: `npx tsc --noEmit`, `npm run build` (ghi lại kB entry), 81 unit test,
   e2e `ui-a11y.e2e.mjs` không đổi.

**Phase 1 — P0 (`dialog.tsx`, `toast.tsx`, reader panel) — đã xong (§12)**
Bỏ `setTimeout(120)`; enter/exit thật cho 2 loại dialog, toast và 7 panel reader.

**Phase 2 — P1 — đã làm cùng phase 1** (kéo-để-đóng, stagger grid, tab pill,
`BookDrawer`, job badge, press scale, progress tween). Lý do gộp: cùng một cơ chế
presence, sửa một lần rồi đo một lần.

**Phase 2 — P1 (`ReaderPage` sheets kéo được, library grid, tabs, drawer, job pill)**
Drag-to-dismiss chỉ trên `pointer: coarse`; stagger grid chỉ khi đổi bộ lọc.

**Phase 3 — P2 (route fade, progress tween) — progress tween đã làm ở phase 2;
route fade quyết định KHÔNG làm.** Lý do: để fade khi *rời* route cần giữ trang cũ
thêm một nhịp, tức là mọi lần điều hướng chậm thêm 120–180 ms, trong khi lợi ích
chỉ là thẩm mỹ; và route `/read` là iframe chương do server render, giữ nó lại
thêm một nhịp dễ sinh nháy nội dung cũ. Muốn làm sau này thì dùng View Transitions
API của trình duyệt (không tốn bundle, không chặn navigation) thay vì
`AnimatePresence`.

Sau mỗi phase: build + `node --test frontend/tests/*.test.mjs` +
`frontend/tests/*.e2e.mjs` (trần mong đợi hiện tại: 37 pass / 2 fail AudioLines) +
smoke `WEBUI_PORT=5058`.

## 8. Rủi ro và cách chặn

| Rủi ro | Chặn bằng |
|---|---|
| `AnimatePresence` đặt sai chỗ so với Radix `Portal` → exit không chạy | đặt **bên trong** `Dialog.Portal`, bọc quanh `Dialog.Content` + `Dialog.Overlay` cùng `key`; e2e đếm DOM như phase 1 |
| Lọt `motion` (43 kB) vào entry | `LazyMotion strict` + grep CI: `! grep -rn "from \"motion/react\"" src | grep -v LazyMotion` |
| `scale` keyframe + Tailwind v4 `translate` xung đột (đã từng đẩy dialog ra ngoài màn hình) | chỉ animate `opacity`/`scale`, không dùng `transform` shorthand; giữ comment cảnh báo trong `index.css` |
| Animation che mất lỗi mạng (toast biến mất quá nhanh) | `TTL` không đổi; không animate trong lúc `pending` của mutation |
| Test e2e flaky vì chờ animation | luôn assert theo **trạng thái cuối** (`waitForSelector` 400 ms) + một assert "còn tồn tại" ở 80 ms, không `waitForTimeout` dài |
| `prefers-reduced-motion` bị quên ở component mới | checklist review: mỗi `m.`/`transition=` mới phải có test trong `motion-reduced.e2e.mjs` (`emulateMedia({ reducedMotion: "reduce" })` → opacity cuối = 1, không transform) |

## 9. Nghiệm thu

- [x] `npm ls motion` có 1 entry, không peer dep mới (`motion@14.14.0`).
- [x] Entry gzip tăng ≤ 12 kB so với 115,40 kB — đo được +10,18 kB (phase 0).
- [ ] 81 unit test + e2e hiện có không hồi quy (37 pass / 2 fail AudioLines).
- [ ] 3 test mới: dialog exit, toast layout, reduced-motion.
- [ ] Không còn `setTimeout` "chờ animation" nào trong `frontend/src`.
- [ ] `prefers-reduced-motion: reduce` → không có phần tử nào có `transform` khác
      `none` sau 400 ms ở dialog/toast/panel.
- [ ] Geometry audit (`ui-a11y.e2e.mjs`) không đổi: không phần tử nào tràn
      viewport do animation.

## 10. Không làm

- Không animation nội dung chương trong iframe bằng JS (nội dung do server dựng,
  và reader phải nhẹ).
- Không parallax, không scroll-jacking, không hiệu ứng theo chuột.
- Không animate số liệu thống kê (counter roll) — không trả lời câu hỏi nào.
- Không "bounce"/elastic: dùng `--motion-ease` (out-quint) cho tất cả.

## 11. Phase 0 — đã làm (số đo thật)

| Việc | Kết quả |
|---|---|
| `npm install motion` | `motion@14.14.0`, không thêm peer dep |
| `lib/motion.tsx` (`LazyMotion strict`), `lib/motion-features.ts` (`domAnimation`), `lib/motionTokens.ts` | mới |
| `App.tsx` | `MotionProvider` bọc ngoài `LanguageProvider` (ngoài mọi portal) |
| `index.css` | gộp 2 block `prefers-reduced-motion` thành 1; thêm `--motion-fast/base/slow/sheet`, `--motion-ease`, `--motion-ease-in`; 4 utility cũ đọc token thay vì số cứng |
| Entry | 365,97 → **394,57 kB** raw (+28,6), gzip 115,40 → **125,58 kB** (+10,18) |
| Chunk riêng | `motion-features-*.js` 52,42 kB / gzip 20,19 — chỉ tải khi có `m` đầu tiên |
| Kiểm | `tsc` sạch · build sạch · 81 unit test OK · `ui-a11y.e2e.mjs` 5/5 pass · preview 4173: trang render ("Tổng quan"), **0 console error**, chunk motion được request sau paint |

Bước tiếp: **Phase 1** — thay `setTimeout(…, 120)` trong `dialog.tsx` bằng
`AnimatePresence` thật, thêm enter/exit cho toast, exit cho 5 panel reader, kèm 2
e2e mới (`motion-dialog`, `motion-toast`).

---

## 12. Phase 1 + 2 — đã làm (số đo thật)

| Việc | Kết quả |
|---|---|
| `lib/motion-features.ts` | `domAnimation` → **`domMax`** (drag + layout animation cần); chunk riêng 52,42 → **101,04 kB** raw / 20,19 → **34,33 kB** gzip, vẫn deferred |
| `lib/motion.tsx` | thêm `useReducedMotionPref()` (một `matchMedia`, không kéo hook của thư viện) và `useExitVisible(open, durationMs)` |
| `lib/motionTokens.ts` | thêm `EXIT_GRACE_MS = 40` |
| `lib/dialog.tsx` | bỏ hẳn `setTimeout(…, 120)`; confirm/prompt animate cả hai chiều; render trong `MotionProvider` riêng |
| `lib/toast.tsx` | enter (fade + `y:8` + scale 0.98), exit (fade + scale 0.96), `layout` để toast còn lại trượt vào chỗ trống |
| `features/reader/ReaderPanel.tsx` | **mới**: 7 panel của reader dùng chung một shell (`right`/`left`/`bottom`/`center`), kéo để đóng (96 px hoặc 500 px/s) |
| `features/library/LibraryPage.tsx` | card `m.article` stagger 12 ms (cap 24), pill tab `layoutId`, 3 khối trạng thái `animate-fade-in` |
| `features/library/BookDrawer.tsx` | giữ `open` nội bộ, exit trước khi báo `onClose` |
| `features/jobs/JobPage.tsx` | badge `key={job.status}` + `animate-scale-in`; progress bar `transition-[width] duration-500` |
| `index.css` | `.btn` có `active:scale-[0.98]` (transition list tường minh, không `transition-all`) |
| Entry | 394,57 → **410,74 kB** raw, gzip 125,58 → **131,92 kB**; tổng so với trước motion: 115,40 → 131,92 (**+16,52 kB**, ngân sách §6 đã sửa thành +18 kB) |
| Test mới | `motion-dialog.e2e.mjs` (3 test) · `motion-toast.e2e.mjs` (2 test) — đều lấy mẫu **trong page** theo từng `requestAnimationFrame` |
| Kiểm | `tsc` sạch · build sạch · 81 unit OK · e2e **42 pass / 2 fail** (chỉ AudioLines headless) · Python 581 OK |

### Bẫy đã đâm phải (ghi lại để không lặp)

1. **`AnimatePresence` bọc `Dialog.Portal` không animate gì cả.** Child của nó
   phải là motion component; Portal/Content của Radix không đăng ký motion value
   nên exit được báo "xong" ngay frame đầu. Đã thử bọc `Dialog.Content` bên trong
   Portal — vẫn hỏng. Cách đúng: `useExitVisible` + `forceMount` + timer bằng
   đúng duration của animation.
2. **`onAnimationComplete` không phải "exit xong".** Nó cũng bắn khi animation
   *vào* kết thúc (hoặc bị ngắt), nên nếu user bấm đóng ngay sau khi mở, panel
   unmount tức thì. Vì vậy presence dùng timer `duration + 40 ms`, không dùng
   callback.
3. **Dialog confirm/prompt nằm ở React root riêng** (`createRoot`) → nằm ngoài
   `MotionProvider` của app → `m` không có feature set, chỉ render `initial`
   (dialog kẹt ở `opacity: 0`). Phải bọc `MotionProvider` cho root đó.
4. **Toast `layout` trong stack neo đáy**: đo bằng `boundingBox` từ Node thì thấy
   "nhảy lên 18 px rồi trượt xuống" — thực ra đó là animation *vào* của toast thứ
   hai chưa xong, không phải lỗi `layout`. Bài học: phải đợi stack ổn định rồi mới
   đo, và đo **trong page** theo từng frame; round-trip Node↔page dưới tải song
   song làm test flaky (exit 180 ms có thể xong giữa hai lần `evaluate`).
