# -*- coding: utf-8 -*-
"""Assemble chapters 152-158 from cleaned wenxuebook pages; audit; optionally write raw files.

Usage: assemble_tail.py [--write]
"""
import io
import json
import os
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import wbp_clean as C  # noqa: E402

DATA = r"F:\learning\py-translate-book\data\7510071190824684568"
RAW = os.path.join(DATA, "raw")

CHAPTERS = {
    152: ([("html", "wb_ch152.html"), ("json", "wbp_448003635_2.json")], "第152章 “医生有什么用，你才是我的药。”", 2116),
    153: ([("html", "wb_ch153.html")], "第153章 “珍惜水资源，人人有责。”", 1000),
    154: ([("html", "wb_ch155.html"), ("json", "wbp_448157403_2.json")], "第154章 “在这里，你曾为我撑伞挡雨。”", 2157),
    155: ([("json", "wbp_448157406.json"), ("json", "wbp_448157406_2.json")], "第155章 “我很爱你，我最爱你。”（正文完）", 2312),
    156: ([("json", "wbp_448249145.json"), ("json", "wbp_448249145_2.json"),
           ("json", "wbp_448249145_3.json"), ("json", "wbp_448249145_4.json")], "番外 林清薇（是刀哦）", 4609),
    157: ([("json", "wbp_448396422.json"), ("json", "wbp_448396422_2.json")], "番外 “江家从此，就当没我这号人吧。”", 2701),
    158: ([("json", "wbp_448501481.json"), ("json", "wbp_448501481_2.json")], "两个小番外 关于兔子", 2607),
}
KEYWORDS = {152: "你才是我的药", 153: "珍惜水资源", 154: "撑伞", 155: "我最爱你",
            156: "林清薇", 157: "就当没我这号人", 158: "兔子"}
ENDSENT = "。！？…”’」』）】》"
# manual verified junk patches (bad -> good), applied to joined text after repair
PATCHES = {
    156: [("。3 ?^D", "。")],  # remnant of "20+0·小说网3 ?^D" junk after 门第。
}


def load_page(kind, fname):
    p = os.path.join(HERE, fname)
    paras = C.paras_from_run1_html(p) if kind == "html" else C.paras_from_json(p)
    return C.clean_paras(paras)


def assemble(num):
    parts, title, wc = CHAPTERS[num]
    paras = []
    boundary_info = []
    for kind, fname in parts:
        page = load_page(kind, fname)
        if paras and page:
            last = paras[-1].rstrip()
            if last and last[-1] not in ENDSENT:
                # fragment cut at page boundary -> merge with next page's first para
                paras[-1] = last + page[0]
                page = page[1:]
                boundary_info.append(f"merged@page[{fname}]")
        paras.extend(page)
    joined_clean = "\x00".join(paras)
    C.REPORT.clear()
    repaired = C.repair(joined_clean, report=True)
    for bad, good in PATCHES.get(num, []):
        repaired = repaired.replace(bad, good)
    out_paras = [p for p in repaired.split("\x00")]
    out_paras = [p.strip() for p in out_paras if p.strip()]
    return title, wc, out_paras, boundary_info, list(C.REPORT)


def audit(num, title, wc, paras, binfo, flips, text):
    print(f"########## 第{num}章 | {title[:50]}")
    print(f"  paras={len(paras)} chars={len(text)} target_wc={wc} ratio={len(text)/wc:.3f} boundary={binfo}")
    kw = KEYWORDS[num]
    print(f"  keyword[{kw}] present={kw in text} | 沈青提 x{text.count('沈青提')} 江别 x{text.count('江别')}")
    # anomaly chars
    bad = set(re.findall(r"[^\u4e00-\u9fff，。！？：；、“”‘’（）《》、…—\s0-9A-Za-z~^+|·.\-:?'\"【】’]", text))
    if bad:
        print("  !! unexpected chars:", "".join(sorted(bad))[:80])
        for m in list(re.finditer(r"[^\u4e00-\u9fff，。！？：；、“”‘’（）《》、…—\s0-9A-Za-z~^+|·.\-:?'\"【】’]{1,6}", text))[:10]:
            i = m.start()
            print(f"     ...{text[max(0,i-20):i+20]!r}...")
    # latin runs
    lat = sorted(set(re.findall(r"[A-Za-z]{2,}", text)))
    print("  latin runs:", lat[:30])
    # flips
    print(f"  flips ({len(flips)}):")
    for f in flips[:25]:
        print("     " + f)
    # remaining suspect chars (should be legit keeps)
    for ch in ("西", "首", "己"):
        occ = [m.start() for m in re.finditer(ch, text)]
        if occ:
            ctxs = [text[max(0, i-6):i+7] for i in occ[:12]]
            print(f"  kept {ch} x{len(occ)}: " + " / ".join(ctxs))
    # head/tail
    print("  HEAD:", paras[0][:70])
    print("  TAIL:", paras[-1][-70:])
    print()


def main():
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    write = "--write" in sys.argv
    results = {}
    for num in sorted(CHAPTERS):
        title, wc, paras, binfo, flips = assemble(num)
        text = "".join(paras)
        audit(num, title, wc, paras, binfo, flips, text)
        results[num] = (title, paras)
    if write:
        os.makedirs(os.path.join(HERE, "raw_backup_placeholders"), exist_ok=True)
        for num, (title, paras) in results.items():
            dst = os.path.join(RAW, f"0{num}.txt")
            if os.path.exists(dst):
                shutil.copy2(dst, os.path.join(HERE, "raw_backup_placeholders", f"0{num}.txt"))
            content = title + "\n" + "\n".join("\u3000\u3000" + p for p in paras) + "\n"
            with open(dst + ".part", "w", encoding="utf-8", newline="\n") as fh:
                fh.write(content)
            os.replace(dst + ".part", dst)
            print(f"WROTE {dst} ({len(content)} chars)")
    else:
        print("(dry run — add --write to save)")


if __name__ == "__main__":
    main()
