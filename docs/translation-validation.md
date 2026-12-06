# Dịch sót: vì sao dòng ngắn lọt qua và cách sửa lại một cuốn đã dịch

> Đo trên `var/books/重燃青葱时代.epub.translated.epub` (989 chương, job `9a642cf5`,
> webai/gemini): **494 đoạn tiếng Trung còn nguyên trong bản dịch, nằm ở 206 chương**.
> Người đọc thấy `「好。」`, `「唔——」`, `「唔————这个——」` nằm giữa các câu tiếng Việt.

## 1. Bốn cổng cũ và chỗ chúng hở

`RepairMixin._has_untranslated_content` (nay ở `src/pytb/translate/repair.py`) có bốn
lớp kiểm, và cả bốn đều bỏ qua một dòng ngắn:

| Cổng | Điều kiện | Vì sao `「好。」` lọt |
|---|---|---|
| nguồn còn CJK | nguồn ≥ `UNTRANSLATED_CJK_MIN_SOURCE_CHARS` (20) chữ Hán | nguồn chỉ 1 chữ |
| tỉ lệ CJK đầu ra | ≥ `UNTRANSLATED_CJK_LEAK_MIN_CHARS` (4) và > 20% | 1–3 chữ, dưới ngưỡng |
| echo (model trả lại nguồn) | nguồn ≥ 50 ký tự hiển thị | dòng ngắn không bao giờ được so |
| calque Hán-Việt | cần ≥ 4 marker | không áp dụng cho tiếng Trung để nguyên |

Nên **một dòng thoại ngắn không kích hoạt bất cứ cổng nào**, dù nó là tiếng Trung
100%. Test cũ chỉ dựng đoạn dài, vì thế lỗi này sống qua toàn bộ 989 chương.

Lỗi thứ hai cùng họ: model trả `原文 -> bản dịch` (87 đoạn / 44 chương), tức đầu ra
*đúng là tiếng Việt* nhưng dán kèm nguyên văn nguồn. Nó cũng qua mọi cổng vì CJK
trong đầu ra bị pha loãng bởi cả câu tiếng Việt.

## 2. Hai luật mới (`_cjk_output_is_a_leak`)

```
source có chữ Hán, và
  (a) đầu ra có chữ Hán mà KHÔNG có một chữ Latin nào  → cả đoạn chưa dịch
  (b) một chuỗi Hán ≥ 8 ký tự của nguồn xuất hiện nguyên văn trong đầu ra
      → model dán nguồn cạnh bản dịch
  (c) chữ Hán nằm BÊN TRONG dấu thoại 「」『』“”" → lời nói luôn dịch được
```

- (a) không cần đếm tỉ lệ nên bắt được `「好。」`, `「唔——」`, `「嗯？」`.
  `_LATIN_RE` phủ `A-Za-z` + Latin-1/Extended-A/Extended-Additional, nên **một chữ
  tiếng Việt là đủ** để đoạn đó không bị coi là chưa dịch (`Ừ` là `U+1EEA`).
- (b) `UNTRANSLATED_COPY_MIN_RUN = 8`: tiêu đề sách giữ nguyên (`三体`) ngắn hơn
  ngưỡng nên vẫn được tha; còn dán cả câu thì ≥ 8.
- (c) thêm sau khi đo lại: `「哦，谢谢。」Lý Lạc nhìn mấy chiêu trò…` chỉ còn 3 chữ
  Hán — dưới mọi ngưỡng, nhưng người đọc vẫn thấy tiếng Trung. Tên sách trong
  `《…》` **không** bị luật này bắt (đó là tiêu đề, không phải lời thoại).
- `_target_keeps_han()`: khi đích là `zh/ja/ko` thì không kiểm gì (đầu ra *phải* có
  chữ Hán).

Test canh: `tests/test_translator.py::TestUntranslatedDetection`
(`test_a_short_line_that_comes_back_in_chinese_is_rejected`,
`test_a_short_line_with_any_latin_letter_is_not_a_stub_leak`,
`test_pasted_source_and_translation_is_rejected`,
`test_a_kept_book_title_is_not_a_leak`,
`test_a_chinese_line_inside_quotes_is_rejected`,
`test_a_bracketed_title_in_chinese_is_still_tolerated`,
`test_a_chinese_target_is_not_checked`).

## 3. Quét một cuốn đã dịch mà không gọi model

Dùng đúng `_has_untranslated_content` với một engine rỗng — không tốn một request
nào, và không lệch luật so với lúc dịch:

```python
import sys, zipfile, re, logging
sys.path.insert(0, "src"); logging.disable(logging.WARNING)
from pytb.translator import Translator
from pytb.engines.base import TranslationEngine

class Stub(TranslationEngine):          # chỉ để dựng Translator
    def __init__(self): super().__init__(from_lang="Chinese", to_lang="Vietnamese")
    def supports_batch(self): return False
    def translate(self, text): return ""

t = Translator(Stub(), consistency_config={})
src = zipfile.ZipFile("data/47/重燃青葱时代.epub")
tr  = zipfile.ZipFile("var/books/重燃青葱时代.epub.translated.epub")
for i in range(1, 990):
    sp = re.findall(r"<p>(.*?)</p>", src.read(f"EPUB/chap_{i:04d}.xhtml").decode(), re.S)
    op = re.findall(r"<p>(.*?)</p>", tr.read(f"EPUB/chap_{i:04d}.xhtml").decode(), re.S)
    bad = sum(1 for a, b in zip(sp, op) if t._has_untranslated_content(a, b))
    if bad: print(i, bad)
```

So sánh **theo cặp đoạn** (số `<p>` hai bên phải bằng nhau), không so cả file: bản
dịch có thể đổi dấu `「」` thành `“”` mà nội dung đã đúng.

## 4. Dịch lại đúng những chương đó

```bash
$PY tools/epub/retranslate_chapters.py \
    --input  data/47/重燃青葱时代.epub \
    --output var/books/重燃青葱时代.epub.translated.epub \
    --chapters "$(python -c 'import json;print(",".join(map(str,json.load(open(".tmp/list.json")))))')" \
    --engine webai --model gemini-auto \
    --from-lang Chinese --to-lang Vietnamese \
    --description "dịch thuần Việt, văn phong trau chuốt, tiểu thuyết" \
    --delete-audio
```

Vì sao là tool riêng chứ không phải job: job dịch một *khoảng* và chép nguyên phần
trước đó từ output cũ, nên dịch lại 200 chương rải rác sẽ phải chạy resume 200 lần.

Bốn tính chất của tool:

1. **Dịch từ EPUB nguồn, ghi vào EPUB đã dịch** — cùng `Translator`, cùng
   `config.yaml`, cùng glossary `<output>.rules.json`, nên tên nhân vật không đổi.
2. **Bỏ qua chương đã sạch** (`_is_clean`): chạy lại tool chỉ thử lại những chương
   model vẫn để sót. `--force` để dịch lại bằng hết.
3. **Xoá audio của chương ngay sau khi ghi chương đó** (`_AudioDropper`), không phải
   ở cuối lượt: nếu lượt chạy bị ngắt giữa đường, không chương nào còn giữ *chữ mới
   + tiếng cũ* (bundle key theo số chương, không theo nội dung).
4. **Không ghi khi chưa validate**: cùng đường `translate_html` của pipeline, nên
   luật ở §2 áp dụng y nguyên — đó là cách 2 chương `0 Han chars` ở lần chạy đầu
   thành `3 Han chars` rồi `0` sau khi thêm luật (c).

Báo cáo cuối lượt in `N chapters still hold Han characters` — đó là danh sách cần
chạy lại (hoặc xem bằng script §3).

## 5. Sau khi dịch lại: audio TTS phải render lại

Xoá bundle là đủ để lần đọc sau render lại; muốn render trước thì:

```bash
python - <<'PY'
import json
chs = json.load(open(".tmp/list.json"))
json.dump({"重燃青葱时代.epub.translated.epub\x00Ngọc Huyền": chs},
          open(".tmp/tts_cut_chapters.json", "w"), ensure_ascii=False)
PY
$PY tools/tts/rerender_cut_chapters.py --workers 3
```

Lưu ý đã đo: `delete_chapter` xoá luôn các dòng `para` (byte range nằm *trong*
bundle của chương), nên render lại chương là tổng hợp lại **toàn bộ** đoạn của
chương đó, chỉ những đoạn *trùng lặp với chương khác* mới được dùng lại từ cache.
Vì thế 200 chương ≈ vài giờ với 3 worker; engine phải `state == "ready"` trước
`start_cache` (`tools/tts/rerender_cut_chapters.py` đã chờ sẵn).
