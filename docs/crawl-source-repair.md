# Sửa nguồn crawl bị đảo thứ tự đoạn (69shuba thay cho ixdzs)

> Đã xảy ra với `data/511279` (都重生了谁谈恋爱啊). Từ chương 363 trở đi, mirror trả
> các **đoạn trong chương đúng chữ nhưng sai thứ tự** — chương dịch ra đọc như bị
> xáo trộn, mà không có dấu hiệu nào trong log (không thiếu chữ, không lỗi parse).
> Tài liệu này ghi cách phát hiện, cách thay nguồn, và những gì phải sửa cùng lượt
> để bản dịch không lệch.

## 1. Triệu chứng

- Người đọc báo "nội dung trong chương bị đảo lộn thứ tự" từ một chương nào đó.
- Log job **không** có lỗi: số đoạn khớp, không CJK sót, không marker rò.
- So với một nguồn thứ hai (69shuba) thì thấy rõ: cùng câu, khác thứ tự.

## 2. Cách đo (đừng tin cảm giác)

Đếm xem thứ tự đoạn của bản cũ có nằm trong thứ tự của bản mới hay không, bằng
cách khớp **theo thứ tự** (greedy subsequence match), không khớp vị trí tuyệt đối
(hai mirror chia đoạn khác nhau nên so vị trí là vô nghĩa):

```python
def order_score(old, new):
    i = hit = 0
    for p in old:                       # p đã chuẩn hoá whitespace
        j = i
        while j < len(new) and new[j] != p:
            j += 1
        if j < len(new):
            hit += 1
            i = j + 1
    return hit / max(len(old), 1)
```

`order_score < 0,8` là chương bị xáo trộn. Với `data/511279`: **183/404** chương
từ 363 đến 766 nằm dưới ngưỡng (35 chương lệch ngay từ đoạn đầu). Chương 363 cũ
có 121/125 đoạn khớp chữ với 69shuba nhưng chỉ **đoạn đầu tiên** đúng vị trí.

## 3. Thay nguồn bằng 69shuba

`crawler/shu69.py` cần Chrome thật (Cloudflare) — nhớ `CHROME_MAJOR` khớp bản
Chrome đang cài, nếu không `undetected_chromedriver` chết ngay khi khởi động.

69shuba có thêm mục **không phải chương** (`填坑节番外预告`, `完本感言`, `今日一更`…)
nằm giữa TOC, nên map theo vị trí sẽ lệch từ mục đó trở đi. Dùng
`--match-by-number` (map theo số `第N章`, và `--from/--to` khi đó là **số chương**):

```bash
# TOC của 69shuba được lưu vào data/<bid>/shu69_<shu-bid>_toc.json
$PY tools/mirrors/crawl_shu69_into.py --bid 511279 --shu-bid 49986 \
    --match-by-number --from 363 --force --delay 0.5
# -> ghi raw/0363.txt … raw/0766.txt, rồi dựng lại data/511279/<tên sách>.epub
```

404 chương mất ~14 phút. Cloudflare thỉnh thoảng chặn **một** chương
(`cloudflare challenge on chapter`); chạy lại đúng một chương rồi mới dựng EPUB:

```bash
$PY tools/mirrors/crawl_shu69_into.py --bid 511279 --shu-bid 49986 \
    --match-by-number --from 393 --to 393 --force
```

Sau khi dựng, kiểm lại: EPUB vẫn **769 document** (768 chương + `nav.xhtml`) và
`iter_chapters` cho chương 363 đúng thứ tự. Thiếu một `raw/*.txt` là số chương
tụt xuống và **mọi chương sau lệch một bậc** — đây là chỗ dễ hỏng nhất.

## 4. Những gì phải sửa cùng lượt

Thay nội dung nguồn không tự làm bản dịch đúng lại; phải:

1. **Chép EPUB mới vào `var/books/`** (chính tên file cũ — checkpoint ghi đường
   dẫn tuyệt đối, đổi tên là "sig mismatch" và job dịch lại từ chương 1).
2. **Hạ `last_completed_chapter`** trong `<output>.checkpoint.json` xuống
   `first_bad_chapter - 1`. Giữ `to_chapter`. Model/engine không nằm trong
   signature nên không cần đụng.
3. **Resume job** qua API (`POST /api/jobs/<id>/resume`): nó đặt
   `reset_checkpoint = false`, `disable_resume = false` và xoá `progress`;
   job sẽ `_restore_existing_output_content(translate_from=363)` — các chương
   1…362 chép nguyên từ output cũ, 363+ dịch lại **từ EPUB nguồn mới**.
4. **Xoá cache audio của các chương đã dịch lại**:
   `TTSChapterCache("cache/tts").delete_range(book, voice, 363, 769)`. Bundle
   key theo **số chương**, nên audio của bản dịch cũ vẫn nằm đó và sẽ được phát
   cho chữ mới (im lặng, sai chữ). Đây là truy vấn range có index, không walk store.
5. **`.ann.json`**: highlight neo theo `quote`, nên highlight nằm trong 363+ sẽ
   không tìm lại được chữ cũ. Không xoá (dữ liệu người dùng), chỉ ghi nhận.

`data/511279/progress.json` do tool tự cập nhật; `chapters.json` **giữ nguyên**
url của mirror cũ (file raw giờ trộn hai nguồn, provenance nằm ở
`shu69_49986_toc.json`) — đừng chạy `crawler.crawl --source ixdzs` cho range đó
nếu không muốn quay lại bản xáo trộn.

## 5. Bài học

- Mirror hỏng nội dung **theo thứ tự** là loại lỗi không có tín hiệu: chỉ so với
  nguồn thứ hai mới thấy. Khi người đọc nói "chương này đọc như bị xáo", hãy đo
  `order_score` trước khi kết luận là lỗi dịch.
- Đừng map catalogue theo vị trí khi mirror kia có mục không phải chương; map
  theo số chương và **báo** chương không có cặp thay vì đoán.
- Sau khi thay nguồn, số chương của EPUB phải giữ nguyên tuyệt đối — nếu không,
  checkpoint cũ trỏ sai chương.

## 7. Nguồn thay thế khi 69shuba không vào được: deqixss

69shuba (`.com`) không còn book id cũ (511279 trả 404), còn `69shuba.tw` đòi
**Turnstile tương tác** (`Please complete human verification to continue`) nên
`crawler/shu69.py` không qua được. Khi đó dùng **得奇小说网** (`deqixss`) —
nguồn thứ 6 của `crawler.crawl`, trang thường, TOC đúng thứ tự đọc:

```bash
$PY -m crawler.crawl --source deqixss --bid 47 --limit 3    # book id = aid
$PY -m crawler.crawl --source deqixss --bid 47 --delay 0.6  # cả sách, ~2,5 s/chương
$PY -m crawler.crawl --source deqixss --bid 47 --rebuild-only
```

Tìm aid: POST `searchkey=<tên sách>` vào `/modules/article/search.php`. Book
page `/books/<aid>/` chứa **hai** danh sách — "最新章节" (7 mục cuối) ở trên và
`div#list-chapterAll` (TOC thật); chỉ parse cái sau, nếu không TOC sẽ bắt đầu
từ chương cuối. Body không nằm trong HTML: `/scripts/chapter.js.php` trả
`chapterToken`/`timestamp`/`nonce`, rồi `/modules/article/ajax2.php` (XHR) trả
`json.data.content`. Host reset kết nối khi hỏi quá nhanh → module tự retry 5
lần có backoff, và cứ ~2–4 s/chương.

Ba thứ phải lọc, nếu không chúng đi thẳng vào prompt dịch (đã đo trên
`重燃青葱时代`, 981 chương):

1. **Quảng cáo chèn giữa đoạn** — 166 đoạn trong 163 chương, 32 kiểu:
   `【记住全网最快小说站101??????.??????】`, `（请记住…网站…）`,
   `本书首发…无错章节…`, `记住我们网`, và biến thể dán bằng `⊥`
   (`最⊥新⊥小⊥说⊥在⊥首⊥发！`). Dấu hiệu chung: có `???` ASCII (hội thoại thật
   dùng `？？？` full-width nên không đụng), hoặc `⊥`.
2. **Đổi chữ để né bản quyền** — `幺` thay `么` (**17 700** lần), `擡` thay
   `抬` (742), `麽` thay `么`, `著` thay trợ từ `着` (~80). Để nguyên thì model
   đọc `怎幺样` thành "yāo" chứ không phải 怎么样. `crawler/deqixss.py:normalize_text`
   sửa lại; giữ nguyên các từ 著 thật (`名著/著作/显著/著称/著述`) vì tiếng Trung
   không có ranh giới từ để phân biệt `合著他` với `著作`.
3. **TOC tự trùng** — 6–7 chương bị liệt kê hai lần với cùng nội dung (cùng chữ,
   chỉ khác cách chia đoạn). Đếm bằng overlap **tập đoạn** > 0,95 rồi xoá bản
   sau; ở sách này còn 981/988 mục. Vài số chương nhảy (166, 169, 256, 326, 596,
   816) là **cách đánh số của site**, không phải mất chữ — thứ tự đọc vẫn liền.

Còn lại là lỗi **thượng nguồn**, không sửa được từ đây: 2 chương có ký tự bị
thay (`π`, `←`) và vài chữ sai (`新乏`, `工监`) — bản của xszj cũng y hệt, tức
đây là chương "防盗" của tác giả. Cần nguồn thứ ba mới đối chiếu được.
