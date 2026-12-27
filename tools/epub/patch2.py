# -*- coding: utf-8 -*-
"""Round-2 micro fixes."""
import io, os, re, sys, zipfile
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

EPUB = r"F:\learning\py-translate-book\高考日，我逃进校霸怀里.epub.translated.epub"
zin = zipfile.ZipFile(EPUB)
infos = zin.infolist()
data = {i.filename: zin.read(i.filename) for i in infos}
zin.close()

def get(n): return data[n].decode("utf-8")
def put(n, s): data[n] = s.encode("utf-8")
def ch(c): return f"EPUB/chap_{c:04d}.xhtml"

EDITS = [
    (121, 'nói: "Tớ không biết', 'nói: “Tớ không biết', 1),
    (127, "日子 (ngày tháng)", "ngày tháng", 1),
    (130, "Giang别", "Giang Biệt", 1),
    (135, '<p>" Giang Biệt gắp một miếng', '<p>Giang Biệt gắp một miếng', 1),
    (149, "Giang别", "Giang Biệt", 1),
    (152, "rồi ạ.”Chu Vận Như", "rồi ạ.” Chu Vận Như", 1),
    (155, "quanh họ.Bóng của họ", "quanh họ. Bóng của họ", 1),
    (158, "“Hả? vậy chúng ta", "“Hả? Vậy chúng ta", 1),
    (158, "“Á chà! tớ với cậu ấy", "“Á chà! Tớ với cậu ấy", 1),
    (158, "thật đấy! nhưng mà hai cái tai", "thật đấy! Nhưng mà hai cái tai", 1),
    (158, "Đây là thỏ! tai thỏ đấy!", "Đây là thỏ! Tai thỏ đấy!", 1),
    (158, "quá cơ! tớ phải mang ra", "quá cơ! Tớ phải mang ra", 1),
    (158, "không? bạn gái tớ tặng", "không? Bạn gái tớ tặng", 1),
    (158, "Hả...... chẳng ai hỏi cậu chuyện này cả!...", "Xì...... Chẳng ai hỏi cậu chuyện này cả!...", 1),
]

for n, old, new, want in EDITS:
    t = get(ch(n))
    cnt = t.count(old)
    if cnt != want:
        print(f"!! ch{n}: found {cnt} (want {want}) for {old[:40]!r}")
    if cnt:
        put(ch(n), t.replace(old, new))

if "--apply" not in sys.argv:
    print("dry run: nothing written, pass --apply to rewrite", EPUB)
    raise SystemExit(0)
OUT = EPUB + ".new"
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
print("written")

# verify
z = zipfile.ZipFile(EPUB)
print("testzip:", z.testzip())
issues = 0
for c in range(101, 159):
    t = z.read(ch(c)).decode("utf-8")
    body = t[t.find("<body"):]
    for pat, label in ((r'<p>"', "stray-straight-p"), (r"[\u4e00-\u9fff]", "CJK"), (r'[.!?][”](?=[A-ZÀ-Ỹ])', "merged-quote")):
        m = re.search(pat, body)
        if m:
            j = m.start()
            issues += 1
            print(f"  !! ch{c} {label}:", repr(body[max(0,j-40):j+40]))
print("remaining issues:", issues)

ps = [re.sub(r"<[^>]+>", "", x).strip() for x in re.findall(r"<p[^>]*>(.*?)</p>", z.read(ch(158)).decode("utf-8"), re.S)]
for i in (31, 46, 59, 60, 61, 84, 86):
    print(f"ch158[{i}]:", ps[i][:130])
ps = [re.sub(r"<[^>]+>", "", x).strip() for x in re.findall(r"<p[^>]*>(.*?)</p>", z.read(ch(152)).decode("utf-8"), re.S)]
for q in ps:
    if "ạ.”" in q or "A Biệt" in q:
        print("ch152:", q[:150])
