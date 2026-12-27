# -*- coding: utf-8 -*-
"""Post-polish the translated epub:
1) fix broken h2 titles (Chinese prefixes / untranslated) in ch101-151
2) ch152: mangled name typos; ch156: 'phátút' typo; ch157: Chinese h2
3) ch158: whole chapter lowercase -> capitalization + name fixes + content fixes + h2
4) normalize straight quotes -> curly in ch101-158 content (<p> / <h2> only)
5) nav.xhtml: revert to pre-run version (old wording) + sync entries 148-158 to chapter h2
"""
import io, os, re, sys, shutil, zipfile
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

EPUB = r"F:\learning\py-translate-book\高考日，我逃进校霸怀里.epub.translated.epub"
BAK_PRE = EPUB + ".pre-polish"
OLD_EPUB = r"F:\learning\py-translate-book\高考日，我逃进校霸怀里.epub.translated.epub.bak-ch152-20261017"

if not os.path.exists(BAK_PRE):
    shutil.copy2(EPUB, BAK_PRE)
    print("backup pre-polish:", BAK_PRE)

zin = zipfile.ZipFile(EPUB)
infos = zin.infolist()
data = {i.filename: zin.read(i.filename) for i in infos}
zin.close()
oldz = zipfile.ZipFile(OLD_EPUB)

def get(n): return data[n].decode("utf-8")
def put(n, s): data[n] = s.encode("utf-8")
def chfile(c): return f"EPUB/chap_{c:04d}.xhtml"

log = []
def fix_h2(ch, old, new, required=True):
    t = get(chfile(ch))
    if old not in t:
        log.append(f"!! h2 {ch}: OLD NOT FOUND")
        return
    put(chfile(ch), t.replace(old, new, 1))
    log.append(f"h2 {ch} fixed")

# ---------- 1+2. targeted h2 fixes ----------
fix_h2(101, "<h2>第101章 “Người, nhất định phải bắt cho tôi!”</h2>",
       "<h2>Chương 101: “Người, nhất định phải bắt cho tôi!”</h2>")
fix_h2(103, "<h2>第103章 “拿钱办事，懂？”</h2>",
       "<h2>Chương 103: “Nhận tiền làm việc, hiểu không?”</h2>")
fix_h2(105, "<h2>第105章 “Đi chết đi!”</h2>",
       "<h2>Chương 105: “Đi chết đi!”</h2>")
fix_h2(106, "<h2>第106章 “Có kiểm tra qua đầu óc không thế? Sao lại bắt đầu nói huyên thuyên thế này hu hu……”</h2>",
       "<h2>Chương 106: “Có kiểm tra qua đầu óc không thế? Sao lại bắt đầu nói huyên thuyên thế này hu hu……”</h2>")
fix_h2(109, "<h2>Chuơng 109: “Cậu lúc đó…… vì sao lại nói ghét tớ?”</h2>",
       "<h2>Chương 109: “Cậu lúc đó…… vì sao lại nói ghét tớ?”</h2>")
fix_h2(110, "<h2>第110章 “感觉……好久没见你了。”</h2>",
       "<h2>Chương 110: “Cảm giác…… lâu lắm rồi không gặp cậu.”</h2>")
fix_h2(112, "<h2>第112章 “在高考面前，男人算个屁。”</h2>",
       "<h2>Chương 112: “Trước mặt kỳ thi tuyển sinh đại học, đàn ông tính là cái thá gì.”</h2>")
fix_h2(121, "<h2>第121章 “你知道的， đây là điều kiện tôi đã hứa với họ.”</h2>",
       "<h2>Chương 121: “Cậu biết đấy, đây là điều kiện tôi đã hứa với họ.”</h2>")
fix_h2(122, "<h2>第122章 “江别——！”</h2>",
       "<h2>Chương 122: “Giang Biệt——!”</h2>")
fix_h2(125, "<h2>Đệ 125 chương “Người thật còn đẹp trai hơn trên tạp chí tài chính”</h2>",
       "<h2>Chương 125: “Người thật còn đẹp trai hơn trên tạp chí tài chính”</h2>")
fix_h2(131, "<h2>第131章 “Gọi ‘Tổng giám đốc Giang’, có phải quá xa cách rồi không?”</h2>",
       "<h2>Chương 131: “Gọi ‘Tổng giám đốc Giang’, có phải quá xa cách rồi không?”</h2>")
fix_h2(132, "<h2>第132章 “刚刚那位……是沈老师的男朋友吗？”</h2>",
       "<h2>Chương 132: “Vị vừa rồi…… là bạn trai của Thẩm lão sư à?”</h2>")
fix_h2(135, "<h2>第135章 “Thì ra, tôi là một người tốt chính trực mà……”</h2>",
       "<h2>Chương 135: “Thì ra, tôi là một người tốt chính trực mà……”</h2>")
fix_h2(143, "<h2>第143章 “你不记得昨晚，发生了什么吗？”</h2>",
       "<h2>Chương 143: “Cậu không nhớ tối qua đã xảy ra chuyện gì sao?”</h2>")
fix_h2(144, "<h2>Đệ 144 chương “Nợ cũ, nợ mới, tính sổ một lần.”</h2>",
       "<h2>Chương 144: “Nợ cũ, nợ mới, tính sổ một lần.”</h2>")
fix_h2(146, "<h2>146. 【Giang Biệt, em thích anh, rất thích anh.】</h2>",
       "<h2>Chương 146: 【Giang Biệt, em thích anh, rất thích anh.】</h2>")
fix_h2(147, "<h2>第147章 “Thẩm Thanh Đề, anh chỉ là…… quá thích em thôi……”</h2>",
       "<h2>Chương 147: “Thẩm Thanh Đề, anh chỉ là…… quá thích em thôi……”</h2>")
fix_h2(148, "<h2>Đường 148 Chương 【Tôi và Giang Biệt ở bên nhau rồi!!】</h2>",
       "<h2>Chương 148: 【Tớ và Giang Biệt ở bên nhau rồi đấy!!】</h2>")
fix_h2(151, "<h2>第151章 “Không có cậu, sẽ không có tớ của bây giờ.”</h2>",
       "<h2>Chương 151: “Không có cậu, sẽ không có tớ của bây giờ.”</h2>")
fix_h2(157, "<h2>番外 “江家从此，就当没我这号人吧。”</h2>",
       "<h2>Ngoại truyện: “Nhà họ Giang từ nay về sau, hãy coi như không có đứa con này đi.”</h2>")
fix_h2(158, "<h2>hai ngoại truyện nhỏ về thỏ</h2>",
       "<h2>Hai ngoại truyện nhỏ: Về chú thỏ</h2>")

# ---------- 3. ch152 / ch156 text fixes ----------
t = get(chfile(152))
n_before = t.count("Giang Bìeut") + t.count("thằng Bịu")
t = t.replace("Giang Bìeut", "Giang Biệt").replace("thằng Bịu", "A Biệt")
put(chfile(152), t)
log.append(f"ch152: fixed mangled names ({n_before} hits)")

t = get(chfile(156))
if "phátút ra" in t:
    t = t.replace("phátút ra tiếng thét xé lòng", "phát ra tiếng thét xé lòng")
    put(chfile(156), t)
    log.append("ch156: phátút -> phát ra")
else:
    log.append("!! ch156: 'phátút' not found")

# ---------- 4. ch158 paragraph cleanup ----------
t = get(chfile(158))
NAME_SUBS = [
    ("giang tổng", "Giang tổng"),
    ("giang biệt", "Giang Biệt"),
    ("thẩm thanh đề", "Thẩm Thanh Đề"),
    ("từ viện viện", "Từ Viện Viện"),
    ("hứa thanh", "Hứa Thanh"),
    ("tống cao sơn", "Tống Cao Sơn"),
    ("trình đồng", "Trình Đồng"),
    ("nhất châu", "Ninh Nhất Chu"),
]
FIXES = [
    ('"hà hà lúc lắc trông đáng yêu quá đi!"', '"Ha ha ha, lắc lư trông đáng yêu quá đi!"'),
    ('"được." đoạn, lại trầm giọng bảo', '"được." Ngừng lại một chút, rồi lại trầm giọng bảo'),
    ("rất đáng yêu... hơn nữa, lại còn rất ngon.", "rất đáng yêu... Hơn nữa, lại còn rất ngon."),
    ("không có. hơn nữa, còn", "không có. Hơn nữa, còn"),
    ("giãy giụa nội tâm một lúc nhỏ", "giãy giụa nội tâm một lát"),
    ("cúi chạm ngắn ngủi", "chạm ngắn ngủi"),
    ("xấu xả đáng yêu", "vừa xấu vừa đáng yêu"),
    ('"hả...... chẳng ai hỏi cậu chuyện này cả!...', '"Xì...... chẳng ai hỏi cậu chuyện này cả!...'),
    ('lên: "...... đây là... quà."', 'lên: "...... Đây là... quà."'),
    ("luôn! tớ thật sự", "luôn! Tớ thật sự"),
    ("cơ chứ!! cho nên tớ", "cơ chứ!! Cho nên tớ"),
    ("tự tay làm. kiểu như", "tự tay làm. Kiểu như"),
    ("giới hạn... nhân tiện tặng", "giới hạn... Nhân tiện tặng"),
]
for a, b in NAME_SUBS + FIXES:
    if a in t:
        t = t.replace(a, b)
    else:
        log.append(f"!! ch158 fix not found: {a[:40]!r}")

def fix_para(inner):
    # capitalize first letter if preceded only by punctuation/space/digits
    inner = re.sub(r'^([^A-Za-zÀ-ỹ]*)([a-zà-ỹ])',
                   lambda m: m.group(1) + m.group(2).upper(), inner, count=1)
    # capitalize after ': "' or ', "'
    inner = re.sub(r'([:;,] )"([a-zà-ỹ])',
                   lambda m: m.group(1) + '"' + m.group(2).upper(), inner)
    return inner

def repl_p(m):
    return m.group(1) + fix_para(m.group(2)) + m.group(3)
t = re.sub(r"(<p>)([^<]*?)(</p>)", repl_p, t, flags=re.S)
put(chfile(158), t)
log.append("ch158: paragraphs capitalized/fixed")

# ---------- 5. straight -> curly quotes (chapters 101-158, content only) ----------
def convert_quotes(text):
    out = []
    openq = True
    for c in text:
        if c == '"':
            out.append("“" if openq else "”")
            openq = not openq
        else:
            out.append(c)
    return "".join(out)

qstats = []
def process_blocks(t, tag):
    pat = re.compile(rf"<{tag}>([^<]*?)</{tag}>", re.S)
    out, last, conv, odd = [], 0, 0, 0
    for m in pat.finditer(t):
        inner = m.group(1)
        c = inner.count('"')
        out.append(t[last:m.start()])
        if c and c % 2 == 0:
            out.append(f"<{tag}>" + convert_quotes(inner) + f"</{tag}>")
            conv += c
        else:
            if c:
                odd += c
            out.append(m.group(0))
        last = m.end()
    out.append(t[last:])
    return "".join(out), conv, odd

for ch in range(101, 159):
    n = chfile(ch)
    t = get(n)
    t, conv1, odd1 = process_blocks(t, "p")
    t, conv2, odd2 = process_blocks(t, "h2")
    total = conv1 + conv2
    if odd1 or odd2:
        qstats.append((ch, "odd-skip", f"p:{odd1} h2:{odd2}"))
    attrs = len(re.findall(r"<p [^>]*>", t))
    if attrs:
        qstats.append((ch, "p-with-attrs-not-touched", attrs))
    if total:
        put(n, t)
        qstats.append((ch, "converted", total))

for row in qstats:
    log.append(f"quotes ch{row[0]}: {row[1]} {row[2]}")

# ---------- 6. nav: old base + sync 148-158 ----------
nav = oldz.read("EPUB/nav.xhtml").decode("utf-8")
NAV_NEW = {
    148: "Chương 148 【Tớ và Giang Biệt ở bên nhau rồi đấy!!】",
    149: "Chương 149 “Lần nào hôn cậu, cũng đều như vậy.”",
    150: "Chương 150 “Điều duy nhất anh luyến tiếc, chính là em.”",
    151: "Chương 151 “Không có cậu, sẽ không có tớ của bây giờ.”",
    152: "Chương 152 “Bác sĩ có ích gì, em mới là thuốc của anh.”",
    153: "Chương 153 “Trân trọng tài nguyên nước, mỗi người có trách nhiệm.”",
    154: "Chương 154 “Ở nơi này, cậu từng che ô chắn mưa cho tớ.”",
    155: "Chương 155 “Anh rất yêu em, anh yêu em nhất.” (Hết chính văn)",
    156: "Ngoại truyện Lâm Thanh Vi (Là dao đấy)",
    157: "Ngoại truyện “Nhà họ Giang từ nay về sau, hãy coi như không có đứa con này đi.”",
    158: "Hai ngoại truyện nhỏ: Về chú thỏ",
}
for ch, txt in NAV_NEW.items():
    pat = re.compile(rf"(<a [^>]*?chap_0{ch:03d}\.xhtml[^>]*>).*?(</a>)", re.S)
    nav2, cnt = pat.subn(lambda m: m.group(1) + txt + m.group(2), nav)
    if cnt != 1:
        log.append(f"!! nav {ch}: replaced {cnt} times")
    nav = nav2
put("EPUB/nav.xhtml", nav)
log.append("nav.xhtml: reverted to old + synced 148-158")

# ---------- 7. write new epub ----------
OUT = EPUB + ".new"
if "--apply" not in sys.argv:
    print("dry run: nothing written, pass --apply to rewrite", EPUB)
    raise SystemExit(0)
with zipfile.ZipFile(OUT, "w") as zout:
    for i in infos:
        zi = zipfile.ZipInfo(i.filename, date_time=i.date_time)
        zi.compress_type = i.compress_type
        zi.external_attr = i.external_attr
        zi.internal_attr = i.internal_attr
        zi.create_system = i.create_system
        zi.comment = i.comment
        zi.extra = i.extra
        zout.writestr(zi, data[i.filename])
os.replace(OUT, EPUB)
log.append("epub written")

print("\n".join(log))

# ---------- 8. verify ----------
print()
print("=== VERIFY ===")
z = zipfile.ZipFile(EPUB)
print("testzip:", z.testzip())
bad_h2 = 0
for c in range(101, 159):
    t = z.read(chfile(c)).decode("utf-8")
    m = re.search(r"<h2[^>]*>(.*?)</h2>", t, re.S)
    h2 = re.sub(r"<[^>]+>", "", m.group(1)).strip() if m else "(none)"
    if re.search(r"[\u4e00-\u9fff]", h2) or h2.count('"') or re.match(r"^(第|Đệ|Đường)", h2):
        bad_h2 += 1
        print(f"  !! ch{c} h2: {h2}")
print("bad h2 count (101-158):", bad_h2)
print()
for c in (143, 146, 148, 152, 157, 158):
    t = z.read(chfile(c)).decode("utf-8")
    m = re.search(r"<h2[^>]*>(.*?)</h2>", t, re.S)
    print(f"  ch{c} h2:", re.sub(r"<[^>]+>", "", m.group(1)).strip())
print()
# body CJK stats 101-158
bad_body = []
for c in range(101, 159):
    t = z.read(chfile(c)).decode("utf-8")
    body = t[t.find("<body"):]
    ps = re.findall(r"<p[^>]*>(.*?)</p>", body, re.S)
    txt = " ".join(re.sub(r"<[^>]+>", " ", x) for x in ps)
    n = len(re.findall(r"[\u4e00-\u9fff]", txt))
    if n:
        bad_body.append((c, n))
print("body CJK 101-158:", bad_body if bad_body else "clean (0)")
print()
nav = z.read("EPUB/nav.xhtml").decode("utf-8")
for attrs, txt in re.findall(r"<a ([^>]*)>(.*?)</a>", nav, re.S)[-11:]:
    print("   nav:", re.sub(r"<[^>]+>", "", txt).strip())
print()
t = z.read(chfile(158)).decode("utf-8")
ps = [re.sub(r"<[^>]+>", "", x).strip() for x in re.findall(r"<p[^>]*>(.*?)</p>", t, re.S)]
for i in (0, 1, 4, 15, 16, 30, 31, 41, 44, 59, 85, 86, 87):
    print(f"  ch158[{i}]:", ps[i][:130])
