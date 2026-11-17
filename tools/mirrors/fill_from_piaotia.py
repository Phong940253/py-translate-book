# -*- coding: utf-8 -*-
"""Fill missing raw chapters from the piaotia mirror (PT文学, piaotia.com).

xszj serves an anti-piracy decoy for part of this book (see
tools/purge_decoy.py); those chapters are deleted from raw/ and refilled
here.  chapters.json remains the source of truth for order and titles —
piaotia only provides body text.

Chapter numbers differ between sites (xszj keeps 上架感言, piaotia does
not), so chapters are matched by *title*, never by number.

Usage:
    python tools/mirrors/fill_from_piaotia.py \
        --workdir data/383110 \
        [--from 25 --to 231] [--dry-run] [--delay 0.5]

Writes the same raw format as crawler.crawl (title on line 1, paragraphs
prefixed with two ideographic spaces) and updates progress.json.
"""

from __future__ import annotations

import argparse
import html as html_mod
import json
import os
import re
import sys
import time
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

TOC_URL = "https://www.piaotia.com/html/15/15731/"
UA = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9",
    "Referer": TOC_URL,
}

JUNK_MARKERS = (
    "请记住本站",
    "记住本站",
    "最新网址",
    "手机版阅读",
    "加入书签",
    "章节错误",
    "更新最快",
    "pt文学",
    "PT文学",
    "天才一秒记住",
    "http://www.piaotia",
    "返回目录",
    "返回书页",
)


def new_session() -> requests.Session:
    s = requests.Session()
    s.headers.update(UA)
    return s


def _decode(r: requests.Response) -> str:
    if not r.encoding or r.encoding.lower() in ("iso-8859-1",):
        r.encoding = r.apparent_encoding or "utf-8"
    return r.text


def fetch_toc(session: requests.Session) -> list[tuple[str, str]]:
    """Return [(toc_title, url), ...] in document order."""
    r = session.get(TOC_URL, timeout=20)
    r.raise_for_status()
    soup = BeautifulSoup(_decode(r), "html.parser")
    out, seen = [], set()
    for a in soup.find_all("a", href=True):
        txt = a.get_text(strip=True)
        href = a["href"]
        if not re.match(r"^第\d+章", txt) or not href.endswith(".html"):
            continue
        url = urljoin(TOC_URL, href)
        if url in seen:
            continue
        seen.add(url)
        out.append((txt, url))
    return out


def derive_page_title(toc_title: str) -> str:
    """xszj TOC title -> the title xszj's page <title> would carry.

    '第54章 第53章、笨蛋美人'      -> '第53章、笨蛋美人'
    '第25章 、俞弦才是我心里的校花' -> '第25章、俞弦才是我心里的校花'
    '第232章 好女孩坏女孩都不能浪费！' -> '第232章 好女孩坏女孩都不能浪费！'
    """
    m = re.match(r"^第(\d+)章\s*(.*)$", toc_title.strip())
    if not m:
        return toc_title.strip()
    site_no, rest = m.group(1), m.group(2).strip()
    if re.match(r"^第\d+章[、,．.]", rest):
        return rest
    if rest.startswith(("、", ",", "，")):
        return f"第{site_no}章{rest}"
    return f"第{site_no}章 {rest}"


def norm_title(t: str) -> str:
    """Aggressive normalization for cross-site title matching.

    Drops the 第N章 prefix and *annotation* parentheticals (（求首订）,
    （400字求月票~） …) but keeps meaningful ones such as （上）/（下）,
    which distinguish paired chapters.
    """
    t = re.sub(r"（[^）]*求[^）]*）|\([^)]*求[^)]*\)", "", t)
    t = re.sub(r"^第\d+章[、\s]*", "", t)
    t = re.sub(r"[^\w一-鿿]+", "", t, flags=re.UNICODE)
    return t.lower()


def _relaxed_title(t: str) -> str:
    """Extra-loose key: parentheticals removed entirely (fallback only)."""
    t = re.sub(r"（[^）]*）|\([^)]*\)", "", t)
    t = re.sub(r"^第\d+章[、\s]*", "", t)
    t = re.sub(r"[^\w一-鿿]+", "", t, flags=re.UNICODE)
    return t.lower()


def parse_chapter(html_text: str) -> tuple[str, list[str]]:
    """Return (h1_title, paragraphs) from a piaotia chapter page.

    The page has no content container: the chapter is a text blob of
    <br /><br />-separated lines between the toplink nav and the
    bottomlink nav, so we cut by those anchors instead of by selector.
    """
    end = html_text.find('<div class="bottomlink"')
    if end < 0:
        end = html_text.find("bottomlink")
    region = html_text[:end] if end > 0 else html_text

    h1 = BeautifulSoup(region, "html.parser").find("h1")
    h1_title = h1.get_text(" ", strip=True) if h1 else ""

    start = region.find("</H1>")
    if start < 0:
        start = region.find("</h1>")
    seg = region[start + 5:] if start >= 0 else region

    seg = re.sub(r"<script\b[^>]*>.*?</script>", "", seg, flags=re.S | re.I)
    seg = re.sub(r"<style\b[^>]*>.*?</style>", "", seg, flags=re.S | re.I)
    seg = re.sub(r"<!--.*?-->", "", seg, flags=re.S)
    # anti-scrape junk inserted mid-text: <)))> << — strip before tag removal,
    # otherwise "<[^>]+>" swallows everything up to the next real ">"
    seg = re.sub(r"<\)+>", "", seg)
    seg = re.sub(r"<{2,}", "", seg)
    seg = re.sub(r"<br\s*/?>", "\n", seg, flags=re.I)
    seg = re.sub(r"</p\s*>", "\n", seg, flags=re.I)
    seg = re.sub(r"<[^>]+>", "", seg)
    seg = html_mod.unescape(seg)

    paras = []
    for ln in seg.split("\n"):
        ln = ln.replace("\xa0", " ").replace("\u3000", " ").strip()
        if not ln:
            continue
        if len(ln) <= 120 and any(m in ln for m in JUNK_MARKERS):
            continue
        if not re.search(r"[\w·]", ln):  # punctuation-only lines like "()"
            continue
        paras.append(ln)
    return h1_title, paras


def fetch_chapter(session: requests.Session, url: str) -> tuple[str, list[str]]:
    r = session.get(url, timeout=20)
    r.raise_for_status()
    return parse_chapter(_decode(r))


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s)


def _body_chars(path: str) -> int:
    if not os.path.exists(path):
        return -1
    with open(path, encoding="utf-8") as f:
        lines = [ln.strip() for ln in f.read().splitlines() if ln.strip()]
    return sum(len(ln) for ln in lines[1:])


def _load_json(path: str, default):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _save_json(path: str, obj) -> None:
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True, help="crawl workdir with chapters.json + raw/")
    ap.add_argument("--from", dest="from_ch", type=int, default=None)
    ap.add_argument("--to", dest="to_ch", type=int, default=None)
    ap.add_argument("--delay", type=float, default=0.5)
    ap.add_argument("--dry-run", action="store_true", help="only report mapping coverage")
    ap.add_argument("--min-chars", type=int, default=400)
    args = ap.parse_args()

    workdir = os.path.abspath(args.workdir)
    rawdir = os.path.join(workdir, "raw")
    os.makedirs(rawdir, exist_ok=True)

    meta = _load_json(os.path.join(workdir, "chapters.json"), None)
    if not meta or not meta.get("chapters"):
        raise SystemExit("missing chapters.json")
    by_order = {int(c["ordernum"]): c for c in meta["chapters"]}

    lo = args.from_ch if args.from_ch is not None else 1
    hi = args.to_ch if args.to_ch is not None else max(by_order)
    targets = []
    for order in sorted(by_order):
        if lo <= order <= hi:
            path = os.path.join(rawdir, f"{order:04d}.txt")
            if _body_chars(path) < 0:
                targets.append(order)
    print(f"targets: {len(targets)} missing chapters in {lo}..{hi}")

    session = new_session()
    try:
        toc = fetch_toc(session)
        print(f"mirror TOC: {len(toc)} chapters")

        # strict title matches -> (mirror index, title, url)
        strict: dict[str, list[tuple[int, str, str]]] = {}
        for idx, (txt, url) in enumerate(toc):
            strict.setdefault(norm_title(txt), []).append((idx, txt, url))

        # strict title matches over the WHOLE requested range (not just the
        # missing targets) so already-crawled neighbours serve as anchors
        strict_hits: dict[int, tuple[int, str, str]] = {}
        for order in range(lo, hi + 1):
            if order not in by_order:
                continue
            derived = derive_page_title(by_order[order]["title"])
            hits = strict.get(norm_title(derived))
            if not hits:
                continue
            if len(hits) > 1 and order in set(targets):
                print(f"  note ch{order}: {len(hits)} title matches, using first")
            strict_hits[order] = hits[0]

        # Chapters whose title differs between sites (author renamed it, or
        # the sites disagree) can't be matched by text — interpolate their
        # mirror position between the nearest strict-matched neighbours.
        # Never fall back to substring matching: a key like '' matches
        # everything and once mapped three chapters onto the same URL.
        anchors = sorted(strict_hits)
        plan = []  # (order, derived_title, mirror_title, url)
        unmapped = []
        used_urls: dict[str, int] = {}
        for order in targets:
            derived = derive_page_title(by_order[order]["title"])
            if order in strict_hits:
                idx, mtxt, murl = strict_hits[order]
            else:
                prevs = [a for a in anchors if a < order]
                nexts = [a for a in anchors if a > order]
                if not prevs and not nexts:
                    unmapped.append((order, derived))
                    continue
                if prevs and nexts:
                    p, n = max(prevs), min(nexts)
                    pi, ni = strict_hits[p][0], strict_hits[n][0]
                    idx = pi + round((order - p) * (ni - pi) / (n - p))
                    via = f"anchors ch{p}->#{pi} ch{n}->#{ni}"
                elif prevs:
                    p = max(prevs)
                    idx = strict_hits[p][0] + (order - p)
                    via = f"anchor ch{p}"
                else:
                    n = min(nexts)
                    idx = strict_hits[n][0] - (n - order)
                    via = f"anchor ch{n}"
                if not 0 <= idx < len(toc):
                    unmapped.append((order, derived))
                    continue
                mtxt, murl = toc[idx]
                print(f"  interpolated ch{order}: mirror#{idx} {mtxt!r} ({via})")
            if murl in used_urls:
                unmapped.append((order, f"{derived} -> duplicate URL of ch{used_urls[murl]}"))
                continue
            used_urls[murl] = order
            plan.append((order, derived, mtxt, murl))

        print(f"mapped: {len(plan)} | unmapped: {len(unmapped)}")
        for order, t in unmapped:
            print(f"  UNMAPPED ch{order}: {t}")

        if args.dry_run:
            return 1 if unmapped else 0

        progress_path = os.path.join(workdir, "progress.json")
        done = set(_load_json(progress_path, []))
        ok, failed = 0, []
        for i, (order, derived, mtxt, murl) in enumerate(plan, 1):
            raw_path = os.path.join(rawdir, f"{order:04d}.txt")
            try:
                h1_title, paras = fetch_chapter(session, murl)
                # drop a repeated title line at the top (mirror titles may
                # differ from ours, so also catch any short 第N章 line)
                while paras and (
                    (norm_title(paras[0]) and norm_title(paras[0]) == norm_title(derived))
                    or (len(paras[0]) <= 60 and re.match(r"^第\d+章", paras[0].strip()))
                ):
                    paras = paras[1:]
                if len(paras) < 3:
                    raise RuntimeError(f"only {len(paras)} paragraphs")
                chars = sum(len(p) for p in paras)
                if chars < args.min_chars:
                    raise RuntimeError(f"too short: {chars} chars")
                tmp = raw_path + ".part"
                with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                    f.write(derived + "\n")
                    for p in paras:
                        f.write("\u3000\u3000" + p + "\n")
                os.replace(tmp, raw_path)
                done.add(str(order))
                ok += 1
                print(f"[{i}/{len(plan)}] ch{order:04d} ok {chars} chars | {derived[:30]}")
            except Exception as e:  # noqa: BLE001 - report and continue
                failed.append((order, str(e)[:160]))
                print(f"[{i}/{len(plan)}] ch{order:04d} FAIL {e}")
            time.sleep(args.delay)

        # merge with whatever the (possibly concurrent) crawler has written
        done |= set(_load_json(progress_path, []))
        _save_json(progress_path, sorted(done, key=int))
        print(f"==== done: ok={ok} fail={len(failed)} unmapped={len(unmapped)}")
        for order, err in failed:
            print(f"  FAIL ch{order}: {err}")
        return 1 if (failed or unmapped) else 0
    finally:
        session.close()


if __name__ == "__main__":
    raise SystemExit(main())
