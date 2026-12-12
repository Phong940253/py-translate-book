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

## 8. Bù chương thiếu ở giữa sách (deqixss trả body của chương trước)

Cùng loại lỗi với §7b nhưng **không** thành một khối: deqixss có lúc trả **lại
body của chương trước** dưới tiêu đề chương mới. Lúc crawl, cặp đó trông như
"chương bị liệt kê hai lần" (cùng chữ) nên bước dedupe xoá bản sau — và chữ của
chương thật thì **chưa bao giờ có**. Sách `data/47` (重燃青葱时代) thiếu 8 chương
vì đúng kiểu này (165, 168, 174, 255, 325, 739, 805, 836 theo số của xszj).

Phát hiện: đối chiếu **tiêu đề** với TOC của xszj, rồi kiểm **chữ** — cửa sổ 40
ký tự của bản xszj phải tìm thấy trong bản ta. Chỉ lệch tiêu đề thì không kết
luận; `第X章` của hai mirror lệch nhau vài bậc ở nhiều đoạn.

```bash
# plan = [{"after": <ordernum trong chapters.json>, "title": "<tiêu đề như xszj>"}]
$PY tools/mirrors/fill_from_xszj.py --workdir data/47 --xszj-bid 385726 \
    --plan .tmp/fill_47.json --dry-run      # xem chương nào chèn sau chương nào
$PY tools/mirrors/fill_from_xszj.py --workdir data/47 --xszj-bid 385726 \
    --plan .tmp/fill_47.json --delay 2.5    # tải + đánh số lại raw lẫn chapters.json
$PY -m crawler.crawl --bid 47 --rebuild-only
```

`--plan` khớp theo **tiêu đề**, không theo số: TOC của xszj xáo thứ tự và số
chương của nó lệch bản ta. Chương chèn vào đã qua `deqixss.normalize_text`
(幺→么, 擡→抬, 著→着) như mọi chương khác.

Ba thứ phải dịch theo cùng lượt, nếu không thì **im lặng sai chương**:

```bash
# 1. bản dịch: chương chèn giữ nguyên tiếng Trung, nav giữ tiêu đề tiếng Việt
$PY tools/epub/realign_translated.py --source data/47/重燃青葱时代.epub \
    --translated var/books/重燃青葱时代.epub.translated.epub \
    --insert 167 --insert 170 --insert 176 --insert 259 \
    --insert 330 --insert 755 --insert 836 --insert 869

# 2. audio TTS: bundle key theo (ver, voice, book, ch) nên phải dời file + row
$PY tools/tts/renumber_cache.py --book 重燃青葱时代.epub.translated.epub \
    --insert 167 --insert 170 --insert 176 --insert 259 \
    --insert 330 --insert 755 --insert 836 --insert 869 [--dry-run]

# 3. checkpoint + vị trí đọc + bookmark (cùng phép dịch, nhưng theo *vị trí*)
#    to_chapter/last_completed_chapter += số chương chèn;
#    reader.json pos.ch và bookmarks[].ch = new_number(ch)
```

`--insert` là vị trí trong **cách đánh số mới**, lặp lại được (một khối liền
thì `--insert-at N --count K` vẫn chạy như cũ). Cả ba tool dùng chung một phép
đổi: chương cũ `k` đứng sau `anchor = vị trí_chèn - i` (i = số chương chèn tính
đến nó) thì thành `k + số anchor < k`. Lệch một bậc là chương N phát audio của
chương N-1 — không có lỗi nào hiện ra, chỉ có tiếng sai.

Kiểm sau khi làm (đã đo trên `data/47`: 981 → 989 chương):

- EPUB nguồn và bản dịch cùng **989** document; bản dịch có **981** chương tiếng
  Việt + **8** chương tiếng Trung, không chương nào trùng đoạn mở đầu.
- `nav.xhtml` của bản dịch vẫn tiếng Việt, chỉ 8 mục mới là tiếng Trung.
- Cache TTS: 488 bundle, dời 322 (166 chương đầu không đổi), **0** row nằm trên
  vị trí chèn, mọi `chapter.audio` khớp lại công thức `_base(voice, book, ch)`,
  mọi file `.mp3`/`.json` còn đủ — không phải render lại chương nào.
- Checkpoint `to_chapter`/`last_completed_chapter` 982 → 990 (990 = 989 chương +
  nav, đúng quy ước cũ); `reader.json` `pos.ch` 326 → 331 (vẫn đúng chương đang
  đọc), bookmark chương 131 không đổi.

### 8b. Vị trí đọc: sửa *sau* khi tab reader đã đóng

`POST /api/reader/state` ghi đè `pos` vô điều kiện (`update_state` không merge
`pos`, chỉ merge `bookmarks`), nên một tab reader còn mở ở **cách đánh số cũ**
sẽ ghi `pos.ch` cũ trở lại file ngay sau khi mình dời nó. Đo trên `data/47`:
dời `pos.ch` 326 → 331 xong, mở lại app thì file về **326** (tab đang mở ở
chương cũ tự lưu). Không hỏng gì — chỉ là người đọc rơi về sớm 4 chương (331−326
= số chương chèn trước đó) và tự cuộn tiếp — nhưng muốn dời cho đúng thì phải
đóng tab reader (hoặc chấp nhận), rồi sửa lại:

```bash
# cùng một phép đổi, chạy sau khi không còn tab reader nào ghi pos
$PY - <<'PY'
import json, os
p = "var/books/<book>.epub.translated.reader.json"
rd = json.load(open(p, encoding="utf-8"))
rd["pos"]["ch"] = 331      # new_number(ch cũ, anchors)
json.dump(rd, open(p + ".part", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
os.replace(p + ".part", p)
PY
```

`bookmarks[]` thì merge theo `id` (union) nên dời bookmark nhiều lần cũng không
hỏng; chỉ bookmark nằm **sau** điểm chèn mới cần dời, bookmark trước đó giữ
nguyên (131 trong sách này không đổi).

Server đang chạy cổng 5000 đọc lại EPUB từ đĩa theo `path` (không giữ bản 981
chương trong RAM), nên sau khi thay file nó đã trả **990** document mà không cần
restart — nhưng tab reader của người dùng vẫn giữ nội dung cũ tới lần F5.

## 9. xszj (小说之家) là nguồn chính cho sách 起点 đã hoàn thành — kèm 3 bẫy

Sách `我女友是up主` (蜜汁姬, 473 chương + ghi chú, 完本) crawl bằng
`--source xszj --bid 37677` (485 mục TOC, ~22 phút với `--delay 1`). xszj trả
`div#booktxt > p` theo đúng thứ tự đọc nên **không có lỗi đảo đoạn của ixdzs8**
(xem §1), nhưng có ba bẫy riêng, cả ba đã sửa trong `crawler/`:

### 9a. Trang chương dán lại đoạn của chương trước (`crawl.py`)

`raw/0123.txt` mở đầu bằng **toàn bộ 72 đoạn** của `raw/0122.txt`; `raw/0036.txt`
bằng **9 đoạn đầu** của `raw/0035.txt`. Không phải lỗi parse: trang chương của
mirror thật sự phục vụ lại screen 1 của chương trước (mọi chương ở đây dài 3
screen `(1/3)`), và hiếm khi đúng cả chương.

`strip_previous_chapter_overlap(prev, paras)` (dùng ngay trong vòng crawl, đọc
`raw/<n-1>.txt` để resume vẫn đúng) bỏ khối trùng **ở đầu** chương khi khớp
≥ 3 đoạn liên tiếp và luôn giữ lại ít nhất 1 đoạn. Đo trên sách này: 3 chương
(36, 123, 485). Muốn kiểm lại một workdir:

```bash
$PY - <<'PY'   # cặp chương nào còn mở đầu giống nhau >= 3 đoạn
import os
d = "data/37677/raw"; bodies = {}
for fn in sorted(os.listdir(d)):
    bodies[fn] = [p.strip() for p in open(os.path.join(d, fn), encoding="utf-8").read().splitlines()[1:] if p.strip()]
for x, y in zip(sorted(bodies), sorted(bodies)[1:]):
    a, b = bodies[x], bodies[y]; i = 0
    while i < min(len(a), len(b)) and a[i] == b[i]: i += 1
    if i >= 3: print(x, y, i)
PY
```

### 9b. TOC đánh số hai lần: "第11章 第十一章 …" (`titles.drop_duplicate_numbering`)

xszj tự đánh số mục lục, còn tác giả đánh số một phần sách bằng chữ Hán; **93**
mục vì thế đọc `"第11章 第十一章 磨了一中午的剑身"` và số chương vào EPUB hai lần.
Nhớ dùng **dạng của tác giả** (nó cũng là dạng `<title>` của trang chương), chỉ
bỏ lớp số bên ngoài.

Sửa một workdir đã crawl (raw + `chapters.json`; `strip_book_prefix.py` **không**
sửa file TOC, nó chỉ đọc file đó):

```bash
$PY - <<'PY'
import json, sys
sys.path.insert(0, ".")
from crawler.titles import drop_duplicate_numbering
p = "data/37677/chapters.json"
meta = json.load(open(p, encoding="utf-8"))
for c in meta["chapters"]:
    c["title"] = drop_duplicate_numbering(c["title"])
json.dump(meta, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
PY
$PY tools/strip_book_prefix.py --workdir data/37677 --apply   # dòng 1 của raw/*.txt
$PY -m crawler.crawl --source xszj --bid 37677 --rebuild-only
```

### 9c. Tiêu đề trang chương thiếu "第N章"

`<title>` của trang xszj là `"{tiêu đề}-{tên sách}第N章(1/3)-小说之家"`, tức phần
tiêu đề **không** có số chương, nên 485 chương đều ra EPUB không số. Luật trong
`clean_chapter_title`: nếu tiêu đề trang bằng tiêu đề TOC **sau khi bỏ số** thì
lấy tiêu đề TOC (giữ số). Ngược lại (trang nói khác/thêm chữ) thì vẫn ưu tiên
trang — như trước.

### 9d. Chương bị cắt còn 91 chữ: lấy nốt từ mirror khác

`第122章 咕——噜噜噜噜噜！（加更）` trên xszj = 72 đoạn của chương 121 + 4 đoạn
(cuối là `陈闻：“？”`) ⇒ sau khi dedupe chỉ còn 91 chữ, và **câu chốt của chương
(khoảnh khắc "咕——噜噜噜噜噜") biến mất**. Nguyên nhân: bản gốc đăng nhầm nội
dung chương trước vào chương này, phần *thật* của nó nằm ở screen 2 mà mirror
không trả. `https://www.xgzw.org/reads/1894/1894215/8948336_1.html` (trang 2 của
đúng chương đó) có 46 đoạn còn lại, đúng thứ tự — chép vào `raw/0123.txt` (giữ
dòng 1 = tiêu đề, vẫn tiền tố `　　`) rồi `--rebuild-only`.

Bài học: sau khi dedupe, **chương nào ngắn bất thường thì mở chữ ra đọc**, đừng
tin "không còn đoạn trùng là xong". Ngưỡng dùng ở đây: < 900 chữ so với trung vị
2 124 → kiểm tay 4 chương (3 chương còn lại là `完本感言` / `新书已发`, đúng là ngắn).

Sau tất cả: 485 chương, **1 255 021** chữ (~125,5 vạn; 起点 ghi 123 vạn + ghi chú),
không cặp chương nào trùng đoạn mở đầu, không thân chương nào trùng nhau, không
còn chữ trang trí (`我是一个失败者`, `请记住本站`, watermark `M.Ι.`).

## 10. Sách thứ hai từ xszj: `重生之逆流十年` (bid 287409, 438 mục, 170万字)

Cùng nguồn, ba bẫy **khác** với §9 — nên đừng coi "đã crawl xong một sách xszj"
là đã biết hết:

### 10a. Tiêu đề chương bị dán vào đoạn đầu (`strip_glued_title`)

`<h1>` nằm *trong* `<p>` đầu của body, nên dòng đọc là
`"第16章 上传模特照6月10号上午。"` — 23 chương. Luật cũ chỉ bỏ đoạn **bằng đúng**
tiêu đề, nên phần dính ở đầu đoạn vẫn còn. `strip_glued_title(title, paras)`
so ở dạng đã bỏ khoảng trắng/dấu bao, cắt đúng chỗ tiêu đề kết thúc rồi bỏ nốt
dấu đóng ngoặc (`）】》`) còn sót, giữ lại phần chữ thật. Sàn "còn lại ≥ 2 ký tự"
để đoạn chỉ là tiêu đề không bị cắt thành chuỗi rỗng.

### 10b. Body lặp lại tiêu đề, có/không có số chương (`drop_heading_paragraphs`)

`"六一书单推荐"` dưới tiêu đề `"第419章 六一书单推荐"`, và
`"第105章 年年姐姐亲亲~（…加更）"` dưới tiêu đề thiếu dấu `~`. So khớp theo
`_heading_key()` (bỏ khoảng trắng, ngoặc, dấu câu, `~～？！`), thử cả dạng **có**
và **không** số chương (`titles.without_numbering`).

### 10c. Rác "chia sẻ" của site

Book này có thêm 3 dòng rác mà book 37677 không có:
`小说之家为广大书友们提供…`, `（ 本书网址：https://xszj.org/b/287409 ）`, và
`(本章完)` dán vào cuối câu cuối. Lọc trong `crawler/xszj.py`
(`_FURNITURE_RX`, `_END_MARK_RX`) — cắt `(本章完)` **trước** khi so junk, vì nó
dính liền câu thật.

### 10d. Cách kiểm thứ tự đoạn khi nguồn kia là chữ phồn thể

`czbooks.net` (bản phồn thể) không so chữ được, nhưng **độ dài từng đoạn** thì
giữ nguyên qua chuyển tự 1:1. Lấy TOC czbooks (`/n/s6pagf`, 438 mục, cùng thứ
tự đọc), tách `div.content` theo `<br />`, rồi so dãy độ dài với `raw/<n>.txt`
(offset 1 = dòng tiêu đề của họ). Đo 6 chương rải đều (2, 60, 150, 250, 350, 430):
**98,7–100 %** đoạn khớp đúng vị trí ⇒ không đảo đoạn, không thiếu đoạn.

Kết quả cuối: 438 chương, **1 703 055** chữ, không chương nào mở đầu trùng chương
trước, không hai chương nào trùng thân, không rác site, không đoạn nào còn dính
tiêu đề. 25 chương kết thúc bằng câu không có dấu câu — đều là ghi chú tác giả
(`【扑街日记】`, `【米狐游工作室】`, dòng推书), không phải chương bị cắt.

## 11. Hai sách nữa từ xszj: `重回海岛悠然人生` (399507) và `贫道要考大学` (443442)

### 11a. Sách có **nhiều listing** trên xszj — listing chính có thể thiếu nửa sách

`重回海岛悠然人生` có hai listing: `b/390985` (180 mục, dừng ở 第188章) và
`b/399507` với tiêu đề `重回海岛悠然人生笔趣阁` (đủ 305 chương). Trang listing
chính tự cảnh báo: *"因同一小说有多个标题，章节不全可查看其同名小说最新章节"*.
Vì thế **đếm chương trước khi crawl**: đối chiếu với QQ阅读/完结状态, thiếu là
đổi bid ngay. Crawl listing clone rồi đặt lại tên sách:

```bash
$PY -m crawler.crawl --source xszj --bid 399507 --title 重回海岛悠然人生 --delay 1.5
```

### 11b. Đuôi sách thiếu (番外/完结感言) — qiumotxt

Listing clone dừng ở `第305章 一生都给你`; sách còn `第306章 最好的我们`,
`第307章 番外·十年`, `完结感言`. `qiumotxt.com` có đủ, chữ giản thể, sạch:
`/book/106542/<cid>.html` (`3008121`, `3008373`, `3008374`), chương dài bị chia
trang `_2`, `_3`… và **mỗi trang kết thúc bằng "本章节未完，请点击下一页继续阅读。"**
— đó là dấu hiệu phải lấy trang tiếp, không phải chữ của truyện. Rác cần bỏ:
`尊贵特权，7天免广告…` (dòng đầu) và `喜欢…请大家收藏：(qiumotxt.com)…` (dòng cuối).

Ghi thẳng vào `raw/0306.txt`…`raw/0308.txt` (**đúng tên 4 chữ số**, không phải
`306.txt` — sai tên thì `--rebuild-only` bỏ qua và EPUB thiếu chương mà không báo),
thêm 3 mục vào `chapters.json` + `progress.json`, rồi `--rebuild-only`.

### 11c. xszj đăng trùng chương và bỏ hẳn 2 chương (贫道要考大学)

TOC `b/443442` có **4 mục cho 2 chương**: `173, 174, 173, 174` (cùng nội dung,
cid khác), và **thiếu hẳn** `第175章 婉音姐才是铁人` + `第176章 排名` — nhảy từ
174 sang 177. Cách phát hiện (đừng tin "TOC đủ số"): so tiêu đề theo số chương và
so **dãy độ dài đoạn** của từng mục với một mirror khác; mục trùng lộ ra ngay
(2 cặp khớp 99–100 %), và số chương thiếu lộ ra ở chỗ offset nhảy.

Sửa: lấy 2 chương thiếu từ `cn.ttkan.co`
(`/novel/pagea/pindaoyaokaodaxue-zhuanjiaowenzhu_<số>.html`) — trang này có
gatekeeper JS, `requests` nhận **403 challenge** và `chrome --headless
--dump-dom` chỉ trả trang "正在验证浏览器"; phải dùng **Playwright thật**
(`frontend/node_modules/playwright`, `waitForFunction` chờ `#content` dài >
500 ký tự rồi `innerText`). Bỏ 3 dòng footer `章节报错` / `分享给朋友：` /
`Twitter LINE WhatsApp Email`.

### 11d. `<h1>` tách thành **hai** đoạn, hoặc lệch dấu

Book này có 18 chương mà body mở đầu bằng `"第78章"` rồi `"901家庭大合影"` (tiêu
đề bị chẻ đôi), và vài chương lệch dấu so với tiêu đề
(`4*100米` vs `4100米`, `也曾并肩……加油过` vs `也曾并肩加油过`). Đã xử lý trong
`drop_heading_paragraphs` (thêm dạng "chỉ có số chương" vào tập so khớp) và
`strip_glued_title` (thử cả dạng tiêu đề **có** và **không** số chương, bỏ qua
thêm `*×…`).

### 11e. Kiểm chứng: `czbooks.net` để so cấu trúc, `cn.ttkan.co` để so từng chữ

`czbooks` là phồn thể nên **chỉ so được cấu trúc** (độ dài đoạn) và bản của họ
đôi khi sửa dấu/chia đoạn khác ⇒ điểm khớp 60–95 %, **không đủ để kết luận hỏng**.
Muốn so từng chữ thì dùng mirror **giản thể** qua Playwright: `贫道要考大学`
chương 60/150/240/300 khớp **100 %** đoạn-theo-đoạn với xszj; `重回海岛悠然人生`
6 chương ngẫu nhiên khớp 96,9–98,7 % độ dài đoạn với czbooks (cùng thứ tự).

Kết quả: `重回海岛悠然人生` 308 chương / **1 465 085** chữ (305 truyện + 最好的我们
+ 番外·十年 + 完结感言); `贫道要考大学` 440 chương / **1 665 666** chữ (đang
连载, tới 第440章). Cả hai: không cặp chương nào mở đầu trùng nhau, không hai
chương trùng thân, không rác site, không đoạn nào còn dính tiêu đề.

## 12. Sách dài nhất từ xszj: `我和软萌女友的恋爱日常` (bid 65837, 1338 chương)

### 12a. Trang tác giả là chỗ tìm listing đúng (listing đầu có thể chỉ 10 chương)

`/z/<tên tác giả>` (佛系和尚) liệt kê **hai** listing của cùng sách:
`b/39723` chỉ có **10 chương** và `b/65837` (tiêu đề `叶凡宁希`) đủ **1338**
(1→1338 liền mạch, không trùng tiêu đề). Crawl listing đủ rồi đặt lại tên:

```bash
$PY -m crawler.crawl --source xszj --bid 65837 --title 我和软萌女友的恋爱日常 --delay 1.5
# 1338 chương, ~3 006 000 chữ, 75 phút
```

### 12b. Watermark quảng cáo **dán vào cuối đoạn** (1 110 lần)

Book này có hai tag luân phiên: `xＳ壹贰` (572 lần) và `Ｘxs一②` (538 lần), luôn
nằm ở **cuối** đoạn, dính liền câu: `这会儿不是正在考试吗？xＳ壹贰`. Chúng là chữ
thật của site, không phải của truyện. Đã thêm vào `_WATERMARK_RE` của
`crawler/xszj.py`; **chỉ khớp cả tag ở cuối câu** nên chữ thật `xs弹道`
(hypersonic) vẫn nguyên.

### 12c. Tiêu đề chương mang **số cũ** (2 chương)

`raw/1186.txt` mở đầu bằng `第1183章叶学长，你不是人啊！` trong khi tiêu đề chương
là `第1186章 …` (site sửa số nhưng quên heading). `drop_heading_paragraphs` nay bỏ
cả đoạn mà **bỏ số của chính nó** rồi mới khớp với tiêu đề (không có số).

### 12d. Hai bản của cùng một sách — biết mình đang có bản nào

`xszj` giữ bản **起点/纵横**: chương 1 mở bằng
`人生在世，最重要的是什么？钱？权？…亲人，爱人——` rồi mới vào cảnh bệnh viện.
Bản **七猫** (`qimao.com/shuku/214789`) và các mirror phồn thể (`timotxt.com`) đã
được biên tập lại: chương 1 vào thẳng `帝都，中心医院。` (93 đoạn thay vì 118), lời
thoại khác. Từ **chương 5 trở đi hai bản trùng nhau** (chương 5: 122/123 đoạn
cùng độ dài, chương 10: 100/102; tổng chữ lệch < 0,5 %).

Vì thế: muốn kiểm chứng bằng mirror khác thì so **tổng số chữ mỗi chương + offset
tích luỹ** (lệch 0–43 chữ trên chương 2 000–2 800 chữ là bình thường do mirror chia
đoạn khác và thay chữ bằng PUA), đừng đòi khớp từng đoạn — và **đừng** dùng chương
1–3 để kết luận "nguồn sai".

Kết quả: 1338 chương, **3 005 772** chữ (七猫 ghi 300万字), không watermark, không
cặp chương trùng mở đầu, không hai chương trùng thân, không đoạn nào còn dính
tiêu đề.
