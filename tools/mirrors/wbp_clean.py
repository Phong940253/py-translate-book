# -*- coding: utf-8 -*-
"""Cleaning/repair module for wenxuebook mirror text + validation harness.

Rules derived by diffing mirror text vs fanqie archive on chapters 150-151.
"""
import html as H
import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# Chars that never occur in the archive (1-151) -> safe to delete globally.
DEL = set("!\"#$%&'()*,;<=>@[]{}_`/\\′¨‰￠¤￡§±×ˉ°÷μ")
# Kept: ~ ^ + . - : ? | · CJK fullwidth punctuation, digits, latin letters, space

# gap class for junk patterns: any char that is NOT hanzi and NOT CJK punctuation
G = r"[^\u4e00-\u9fff，。！？：；、“”‘’（）《》、…—]"
JUNKS = [
    rf"咸{G}{{0,5}}鱼{G}{{0,5}}看{G}{{0,5}}书",
    rf"更{G}{{0,5}}新{G}{{0,5}}最{G}{{0,5}}全",
    rf"[已己]{G}{{0,5}}发{G}{{0,5}}布{G}{{0,5}}最{G}{{0,5}}新{G}{{0,5}}章{G}{{0,5}}节",
    rf"发{G}{{0,5}}布{G}{{0,5}}最{G}{{0,5}}新{G}{{0,7}}章{G}{{0,7}}节",
    rf"第{G}{{0,5}}一{G}{{0,5}}看{G}{{0,5}}书{G}{{0,5}}网",
    rf"首{G}{{0,4}}发",
    rf"完{G}{{0,5}}本{G}{{0,5}}神{G}{{0,5}}站",
    rf"卡{G}{{0,5}}卡{G}{{0,5}}小{G}{{0,5}}说{G}{{0,5}}网",
    rf"无{G}{{0,5}}错{G}{{0,5}}内{G}{{0,5}}容",
    rf"免{G}{{0,5}}费{G}{{0,5}}阅{G}{{0,5}}读",
    rf"狐{G}{{0,5}}恋{G}{{0,5}}文{G}{{0,5}}学",
    rf"三{G}{{0,4}}叶{G}{{0,4}}屋",
    rf"求{G}{{0,4}}书{G}{{0,4}}帮",
    rf"比{G}{{0,4}}奇{G}{{0,4}}中{G}{{0,4}}文{G}{{0,4}}网",
    rf"齐{G}{{0,4}}盛{G}{{0,4}}小{G}{{0,4}}说(?:{G}{{0,4}}网)?",
    rf"秒{G}{{0,4}}章{G}{{0,4}}节{G}{{0,10}}小{G}{{0,4}}说(?:{G}{{0,4}}网)?",
    rf"20{G}{{0,8}}小{G}{{0,4}}说(?:{G}{{0,4}}网)?",
    rf"萝{G}{{0,4}}拉{G}{{0,4}}小{G}{{0,4}}说(?:{G}{{0,4}}网)?",
    rf"最{G}{{0,4}}新{G}{{0,4}}章(?:{G}{{0,6}}节)?",
    rf"更{G}{{0,4}}新{G}{{0,4}}最?{G}{{0,4}}快",
    rf"追{G}{{0,6}}(?:更|书|新)",
    # domains: letter-chain ending in tld (junk inserts symbols between letters)
    rf"[a-zA-Z](?:{G}{{0,3}}[a-zA-Z]){{3,}}{G}{{0,6}}(?:c{G}{{0,4}}o{G}{{0,4}}m|o{G}{{0,4}}r{G}{{0,4}}g|n{G}{{0,4}}e{G}{{0,4}}t)",
    rf"[a-zA-Z0-9?.\-+~]{{0,12}}[wW]{{2,3}}{G}{{0,5}}(?:c{G}{{0,4}}o{G}{{0,4}}m|o{G}{{0,4}}r{G}{{0,4}}g|n{G}{{0,4}}e{G}{{0,4}}t)",
]
JRE = [re.compile(p) for p in JUNKS]

# ---- repair whitelists (legit words that must NOT be flipped back) ----
LEGIT_JI_PREV = ("自", "知", "克", "异", "守")          # 自己/知己/克己/异己/守己
LEGIT_JI_PREV2 = ("不由",)                              # 身不由己
LEGIT_SHOU_PREV = ("颔", "昂", "翘", "回", "俯", "点")  # 颔首/昂首/翘首/回首/俯首
LEGIT_SHOU_NEXT = ("都", "先", "饰", "席", "领", "批", "页", "映")  # 首都/首先/首饰...
LEGIT_XI_PREV = ("东", "山", "陕", "巴", "向", "朝", "辽")          # 东西/西山/陕西/巴西...
LEGIT_XI_NEXT = ("红", "瓜", "边", "南", "北", "餐", "洋", "服", "装", "山", "沉", "城",
                 "湖", "部", "医", "药", "式", "藏", "班", "西", "安", "门", "宁", "区",
                 "郊", "侧", "院", "域", "泠", "家", "江", "塘", "站", "政", "坡")


def strip_tags(s):
    return H.unescape(re.sub(r"<[^>]+>", "", s))


def paras_from_run1_html(path):
    t = open(path, encoding="utf-8").read()
    m = re.search(r'<div class="content" id="content">(.*?)</div>', t, re.S)
    seg = m.group(1) if m else t
    ps = re.findall(r"<p[^>]*>(.*?)</p>", seg, re.S)
    return [strip_tags(p).strip() for p in ps if strip_tags(p).strip()]


def paras_from_json(path):
    return [p.strip() for p in json.load(open(path, encoding="utf-8")) if p.strip()]


def clean_para(s):
    for r in JRE:
        s = r.sub("", s)
    s = "".join(ch for ch in s if ch not in DEL)
    cjk = r"\u4e00-\u9fff，。！？：；、“”‘’（）《》、…—"
    # ASCII punct runs sandwiched between CJK (excl ~ ? to protect legit 了~ / 吗?)
    s = re.sub(rf"(?<=[{cjk}])\s*[.,;:^+\-'\"]{{1,}}\s*(?=[{cjk}])", "", s)
    # general scrub: non-CJK runs <=12 between CJK, removed only if they contain a
    # junk-ish marker (? ^ | ÷) and are more than a single bare char
    def _scrub(m):
        seg = m.group(0)
        if len(seg.strip()) >= 2 and re.search(r"[?^|÷]", seg):
            return ""
        return seg
    s = re.sub(rf"(?<=[{cjk}])[^\u4e00-\u9fff，。！？：；、“”‘’（）《》、…—\s]{{1,12}}(?=[{cjk}])", _scrub, s)
    # tail junk after CJK (needs >=2 chars or a rare symbol, so lone legit ? survives)
    s = re.sub(r"(?<=[\u4e00-\u9fff])[-?·,;:!'\"^.+=]{2,}[a-z]{0,3}\s*$", "", s)
    s = re.sub(r"(?<=[\u4e00-\u9fff])[·^=]{1,}[a-z]{0,3}\s*$", "", s)
    # tail junk after CJK punctuation (allow spaces/~ inside, keep closing quote)
    s = re.sub(r"(?<=[。！？…）】》”])\s*[-?·,;:!'\"^.+=~\s]{1,}[a-z]{0,3}([”’」』]*)\s*$", r"\1", s)
    # leading junk
    s = re.sub(r"^[\s.,;:^+\-'\"]{1,}(?=[\u4e00-\u9fff“”])", "", s)
    # spaces adjacent to CJK -> drop
    s = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", s)
    s = re.sub(r"\s{2,}", " ", s)
    return s.strip()


def clean_paras(paras):
    out = []
    for p in paras:
        c = clean_para(p)
        if c:
            out.append(c)
    return out


REPORT = []


def repair(s, report=False):
    """Invert mirror's char substitutions: 四->西, 已->己, 直->首."""
    def rpt(kind, st, pos):
        if report:
            REPORT.append(f"{kind}: ...{st[max(0, pos - 8):pos + 9]}...")

    def repl_ji(m):
        prev = m.string[max(0, m.start() - 3):m.start()]
        if prev.endswith(LEGIT_JI_PREV) or prev.endswith(LEGIT_JI_PREV2):
            return "己"
        rpt("JI flip", m.string, m.start())
        return "已"

    def repl_shou(m):
        prev = m.string[max(0, m.start() - 2):m.start()]
        nxt = m.string[m.start() + 1:m.start() + 2]
        if prev.endswith(LEGIT_SHOU_PREV) or nxt in LEGIT_SHOU_NEXT:
            return "首"
        rpt("SHOU flip", m.string, m.start())
        return "直"

    def repl_xi(m):
        prev = m.string[max(0, m.start() - 3):m.start()]
        nxt = m.string[m.start() + 1:m.start() + 2]
        if prev.endswith(LEGIT_XI_PREV) or nxt in LEGIT_XI_NEXT:
            return "西"
        rpt("XI flip", m.string, m.start())
        return "四"

    s = re.sub("己", repl_ji, s)
    s = re.sub("首", repl_shou, s)
    s = re.sub("西", repl_xi, s)
    return s


def joined(paras):
    return re.sub(r"\s+", "", "".join(paras))


def arch_text(path):
    t = open(path, encoding="utf-8").read()
    lines = t.split("\n")
    return re.sub(r"[\s\u3000]+", "", "".join(lines[1:]))


def main():
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    import difflib
    DATA = r"F:\learning\py-translate-book\data\7510071190824684568"

    def site_chapter(parts):
        paras = []
        for kind, path in parts:
            p = os.path.join(HERE, path)
            paras.extend(paras_from_run1_html(p) if kind == "html" else paras_from_json(p))
        return clean_paras(paras)

    for num, parts in [
        (150, [("json", "wbp_447889103.json"), ("json", "wbp_447889103_2.json")]),
        (151, [("html", "wb_ch151.html"), ("json", "wbp_447889119_2.json")]),
    ]:
        paras = site_chapter(parts)
        joined_clean = joined(paras)
        REPORT.clear()
        repaired = repair(joined_clean, report=True)
        arch = arch_text(DATA + rf"\raw\0{num}.txt")
        print(f"===== ch{num}: site_clean={len(joined_clean)} repaired={len(repaired)} arch={len(arch)}")
        sm = difflib.SequenceMatcher(None, arch, repaired, autojunk=False)
        print(f"   ratio={sm.ratio():.5f}")
        nops = 0
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == "equal":
                continue
            nops += 1
            if nops > 50:
                if nops == 51:
                    print("   ... more diffs truncated")
                continue
            a = arch[i1:i2]
            b = repaired[j1:j2]
            if tag == "replace":
                print(f"   REPL@arch{i1}: arch={a[:60]!r} -> site={b[:60]!r}  ({len(a)}/{len(b)})")
            elif tag == "insert":
                print(f"   INS@arch{i1}: site={b[:80]!r} ({len(b)})")
            elif tag == "delete":
                print(f"   DEL@arch{i1}: arch={a[:80]!r} ({len(a)})")
        print(f"   -- repair flips ({len(REPORT)}):")
        for line in REPORT[:40]:
            print("      " + line)
        print()

    # ch156 page dupe check
    try:
        p1 = paras_from_json(os.path.join(HERE, "wbp_448249145.json"))
        p2 = paras_from_json(os.path.join(HERE, "wbp_448249145_2.json"))
        p3 = paras_from_json(os.path.join(HERE, "wbp_448249145_3.json"))
        p4 = paras_from_json(os.path.join(HERE, "wbp_448249145_4.json"))
        for a, b, na, nb in ((p2, p3, "_2", "_3"), (p2, p4, "_2", "_4"), (p1, p2, "p1", "_2")):
            print(f"ch156 {na} vs {nb}: identical={joined(a) == joined(b)} ({len(joined(a))} vs {len(joined(b))})")
        print("  _2 first:", p2[0][:50])
        print("  _3 first:", p3[0][:50])
        print("  _2 last :", p2[-1][-50:])
        print("  _3 last :", p3[-1][-50:])
    except Exception as e:
        print("ch156 dupe check err:", e)


if __name__ == "__main__":
    main()
