# Highlight trong reader: vì sao nó "lúc hiện lúc không"

Một vết bôi màu không được lưu bằng toạ độ DOM. Nó được lưu bằng **chữ**:

```
{ id, ch, item, quote, pre, post, color, note, parts[] }
```

`parts[]` là mỗi đoạn mà vùng chọn đi qua (một quote cho mỗi `<p>`); `pre`/`post` là
~30 ký tự hai bên. Mỗi lần chương được vẽ lại, `applyAnnotations` xoá mọi
`.rd-ann-mark` rồi **tìm lại** từng quote trong DOM (`readerDom.findQuote`) và bọc
span mới. Đó là lý do highlight sống được qua đổi cỡ chữ, đổi theme, và cả khi
chương được dựng lại từ EPUB.

## Ba lỗi làm nó chập chờn trên Android

### 1. Vùng chọn của WebView không phải lúc nào cũng là text node

Kéo tay nắm chọn chữ trên Android, rất thường Chrome/WebView trả về **biên là
element** — `(em, 1)` hay `(p, 3)` — thay vì `(textNode, charOffset)`. Code cũ chỉ
so `position.node === container`:

- container là element ⇒ không khớp text node nào ⇒ `start = 0` hoặc
  `end = độ dài đoạn`.
- Kết quả: part rỗng (**bấm Đánh dấu không ra gì**, thanh vẫn hiện), hoặc quote
  phình tới **cuối đoạn** (bôi màu lệch hẳn sang câu khác).

Nay `offsetIndexFor` dựng một `Range` tại đúng biên đó rồi đếm ký tự bằng
`Range.comparePoint` — đúng cho cả text node lẫn element, và cho cả biên nằm trong
`<em>`.

### 2. "Khớp đầu tiên" đặt màu lên câu khác

`findQuote` cũ lấy `indexOf(quote)` đầu tiên trong đoạn. Truyện có câu lặp (thoại,
"Câu hai.", tên nhân vật) nên vết màu nhảy về **câu xuất hiện trước**. Heuristic
`pre` cũ chỉ so chuỗi thô: `pre` đã `trim()` còn chữ trong sách thì có dấu cách ở
chỗ cắt → **khớp hoàn hảo vẫn tính 0 điểm**, nên nó không bao giờ phân biệt được.

Nay mỗi lần xuất hiện được **chấm điểm theo ngữ cảnh** (`contextScore`: so phần
đuôi của `pre` và phần đầu của `post`, bỏ qua khoảng trắng), rồi:

1. đoạn được gợi ý (`item`) luôn thắng đoạn khác;
2. trong cùng một đoạn, điểm cao thắng; hoà thì lấy lần xuất hiện sớm hơn.

`parts[].item` cũng được dùng làm gợi ý, nên annotation nhiều đoạn không còn rơi
sang đoạn đầu tiên có cùng câu.

### 3. Chờ danh sách trả về mới vẽ

Sau khi lưu, hook cũ chỉ `invalidateQueries` rồi đợi vòng request mới vẽ màu. Trên
LAN điện thoại, khoảng trống đó thấy được ("bấm màu mà không thấy gì"), và nếu lần
refetch lỗi thì vết màu **mất luôn**.

Nay `createAnnotation` trả về annotation server vừa lưu (`id`, `created`), và hook
`setQueryData` ngay để vẽ tức thì, refetch chạy nền. `deleteAnnotation` gỡ khỏi
cache ngay (màu biến mất tức thì), `updateAnnotation` thay tại chỗ.

Đo trên app thật (release APK, emulator, server LAN): chọn chữ → bấm Đánh dấu →
vết màu xuất hiện sau **173 ms**, đúng đoạn, đúng chữ.

## Test canh

`frontend/tests/reader-highlight-stability.e2e.mjs` (5 ca, chạy bằng Playwright với
selection kiểu chạm — chỉ `selectionchange`, không `mouseup`):

| Ca | Bắt lỗi gì |
|---|---|
| biên là element | vùng chọn kết thúc ở `<em>` → quote không được phình tới cuối đoạn |
| biên là `<p>` | chọn cả đoạn → phải lưu được (không part rỗng) |
| câu lặp, lấy câu thứ hai | vết màu phải ở đúng lần xuất hiện thứ hai, và **không nhảy** sau khi refetch |
| vẽ lại 3 lần khi TTS bọc câu | vẫn đúng **một** vết màu, không phình chữ |
| refetch chậm 1,5 s | vết màu phải hiện < 1 s (không chờ danh sách) |

Đã thử phá: trả `offsetIndexFor` về chỉ-so-text-node ⇒ ca 1 đỏ; trả `findQuote` về
first-match ⇒ ca 3 đỏ; bỏ `setQueryData` ⇒ ca 5 đỏ.
