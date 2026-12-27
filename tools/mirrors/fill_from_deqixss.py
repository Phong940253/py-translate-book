"""Fill missing chapters from deqixss (得奇小说网) into a crawl workdir.

Why a script instead of a new crawler source: this is a one-off repair for
books whose primary mirror lost a block of chapters (see
``.tmp/missing_chapters_511279.md``). deqixss serves the chapter body from
``modules/article/ajax2.php`` and refuses requests that do not look like the
page's own XHR, so the token dance lives here rather than in ``crawler/``.

Two phases so the renumbering is inspectable before it happens:

    python tools/mirrors/fill_from_deqixss.py fetch --aid 438 \
        --plan .tmp/fill_511279.json --stage .tmp/fill_511279
    python tools/mirrors/fill_from_deqixss.py apply --workdir data/511279 \
        --stage .tmp/fill_511279 --insert-at 344

``fetch`` writes one ``NNNN.txt`` per chapter into the stage dir, in the same
format as ``crawler.crawl`` (title line, then ``　　``-prefixed paragraphs).
The plan is a JSON list of ``{"num": int, "cid": int}`` in reading order; one
page may carry several chapters (deqixss concatenates a merged pair under one
number), in which case the page is split on its ``(本章完)`` markers.

``apply`` shifts ``raw/<n>.txt`` for ``n >= insert_at`` up by the number of
staged chapters, drops the staged files in, and rewrites ``chapters.json`` and
``progress.json`` to match. The EPUB is *not* rebuilt — run
``python -m crawler.crawl --bid <id> --rebuild-only`` afterwards.
"""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from crawler.deqixss import clean_block  # noqa: E402
from crawler.rawfile import rebuild_rawdir, write_chapter, write_json  # noqa: E402

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120 Safari/537.36"
)
BASE = "https://www.deqixss.com"


class Session:
    def __init__(self) -> None:
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar)
        )

    def get(self, url: str, referer: str | None = None, xhr: bool = False) -> bytes:
        headers = {"User-Agent": UA}
        if xhr:
            headers["X-Requested-With"] = "XMLHttpRequest"
            headers["Origin"] = BASE
        if referer:
            headers["Referer"] = referer
        req = urllib.request.Request(url, headers=headers)
        with self.opener.open(req, timeout=40) as resp:
            return resp.read()

    def chapter(self, aid: int, cid: int) -> str:
        page = f"{BASE}/books/{aid}/{cid}.html"
        self.get(page)
        js_url = (
            f"{BASE}/scripts/chapter.js.php?aid={aid}&cid={cid}"
            f"&referrer={urllib.parse.quote(page, safe=':')}"
        )
        js = self.get(js_url, referer=page).decode("utf-8", "replace")
        token = re.search(r"chapterToken = '([^']+)'", js)
        stamp = re.search(r"timestamp = (\d+)", js)
        nonce = re.search(r"nonce = '([^']+)'", js)
        if not (token and stamp and nonce):
            raise RuntimeError(f"no token for cid={cid}: {js[:120]}")
        api = f"{BASE}/modules/article/ajax2.php?" + urllib.parse.urlencode(
            {
                "aid": aid,
                "cid": cid,
                "token": token.group(1),
                "timestamp": stamp.group(1),
                "nonce": nonce.group(1),
            }
        )
        raw = self.get(api, referer=page, xhr=True)
        payload = json.loads(raw.decode("utf-8"))
        if payload.get("status") != 1:
            raise RuntimeError(f"cid={cid}: {payload.get('message')}")
        return payload["data"]["content"]


TITLE_RX = re.compile(r"^第\s*\d+\s*章")
END_RX = re.compile(r"^[（(]?本章完[）)]?$")


def paragraphs(html: str) -> list[str]:
    """Split deqixss' ``<br /><br />`` body into clean paragraphs."""
    out = []
    for chunk in re.split(r"<br\s*/?>\s*<br\s*/?>", html):
        text = clean_block(chunk)
        if text:
            out.append(text)
    return out


def split_chapters(paras: list[str]) -> list[tuple[str, list[str]]]:
    """Split one page into ``(title, paragraphs)`` per ``(本章完)`` marker."""
    chapters: list[tuple[str, list[str]]] = []
    title = ""
    body: list[str] = []
    for p in paras:
        if END_RX.match(p):
            if title and body:
                chapters.append((title, body))
            title, body = "", []
            continue
        if TITLE_RX.match(p) and (not title or not body):
            title = p
            continue
        body.append(p)
    if title and body:
        chapters.append((title, body))
    return chapters


def cmd_fetch(args: argparse.Namespace) -> int:
    plan = json.load(open(args.plan, encoding="utf-8"))
    os.makedirs(args.stage, exist_ok=True)
    sess = Session()
    total = 0
    next_num = int(plan[0]["num"])
    planned = {int(item["num"]) for item in plan}

    def staged_path(num: int) -> str:
        return os.path.join(args.stage, f"{num:04d}.txt")

    for item in plan:
        cid = int(item["cid"])
        if os.path.exists(os.path.join(args.stage, f"{int(item['num']):04d}.txt")):
            print(f"  {int(item['num']):04d} already staged, skipping cid={cid}")
            next_num = max(next_num, int(item["num"]) + 1)
            # the page may have held a merged pair: its second chapter is
            # staged too and has no plan entry of its own
            while next_num not in planned and os.path.exists(staged_path(next_num)):
                next_num += 1
            continue
        # the token endpoint occasionally answers "获取章节内容失败" and the
        # host resets connections when asked too fast; retry both
        for attempt in range(6):
            try:
                chunks = split_chapters(paragraphs(sess.chapter(args.aid, cid)))
                break
            except (RuntimeError, urllib.error.URLError, OSError) as exc:
                if attempt == 5:
                    raise
                wait = 3.0 * (attempt + 1)
                print(f"  retry {attempt + 1}/6 cid={cid}: {exc} (wait {wait:.0f}s)")
                time.sleep(wait)
        if not chunks:
            raise SystemExit(f"cid={cid}: no chapter text")
        numbered = []
        for title, body in chunks:
            # one page can carry a merged pair, so the target number is the
            # next expected one rather than whatever the page claims
            num = next_num
            next_num += 1
            got = int(re.search(r"第\s*(\d+)\s*章", title).group(1))
            if got != num:
                raise SystemExit(
                    f"numbering mismatch: page cid={cid} has 第{got}章, "
                    f"expected 第{num}章 ({title})"
                )
            numbered.append((num, title, body))
        # Last chapter first: the planned number marks the page as done, so it
        # may only appear once the rest of the page is on disk.
        for num, title, body in reversed(numbered):
            write_chapter(staged_path(num), title, body)
            print(f"  {num:04d} {title}  ({len(''.join(body))} chars)")
            total += 1
        time.sleep(args.delay)
    staged = sorted(f for f in os.listdir(args.stage) if f.endswith(".txt"))
    print(f"staged {len(staged)} chapters in {args.stage}")
    if len(staged) != args.expect:
        print(f"WARNING: expected {args.expect} chapters, have {len(staged)}", file=sys.stderr)
        return 1
    return 0


def cmd_apply(args: argparse.Namespace) -> int:
    stage = args.stage
    nums = sorted(int(f[:-4]) for f in os.listdir(stage) if f.endswith(".txt"))
    if not nums:
        raise SystemExit(f"{stage}: nothing staged")
    if nums != list(range(nums[0], nums[-1] + 1)):
        raise SystemExit(f"{stage}: staged numbers are not contiguous: {nums}")
    shift = len(nums)
    start = args.insert_at
    if nums[0] != start:
        raise SystemExit(f"staged chapters start at {nums[0]}, expected {start}")

    meta_path = os.path.join(args.workdir, "chapters.json")
    rawdir = os.path.join(args.workdir, "raw")
    meta = json.load(open(meta_path, encoding="utf-8"))
    chapters = meta["chapters"]
    if args.dry_run:
        print(f"would shift raw/{start:04d}..  by +{shift}")
        for n in nums:
            print(f"would insert raw/{n:04d}.txt")
        return 0

    staged = {}
    for n in nums:
        with open(os.path.join(stage, f"{n:04d}.txt"), encoding="utf-8") as f:
            staged[n] = f.read()
    titles = {n: text.split("\n", 1)[0].strip() for n, text in staged.items()}
    present = {int(c["ordernum"]): (c.get("title") or "").strip() for c in chapters}
    if all(present.get(n) == titles[n] for n in nums):
        raise SystemExit(f"already applied: chapters {nums[0]}..{nums[-1]} are in chapters.json")

    keep = {}
    for fn in os.listdir(rawdir):
        if fn.endswith(".txt"):
            n = int(fn[:-4])
            keep[f"{n + shift if n >= start else n:04d}.txt"] = fn

    for c in chapters:
        if int(c["ordernum"]) >= start:
            c["ordernum"] = str(int(c["ordernum"]) + shift)
    chapters.extend(
        {"ordernum": str(n), "title": titles[n], "url": args.url_template.format(n=n)}
        for n in nums
    )
    chapters.sort(key=lambda c: int(c["ordernum"]))
    backup = rebuild_rawdir(rawdir, keep, {f"{n:04d}.txt": staged[n] for n in nums},
                            lambda: write_json(meta_path, meta))
    print(f"previous raw/ kept as {backup}")

    prog_path = os.path.join(args.workdir, "progress.json")
    last = max(int(c["ordernum"]) for c in chapters)
    write_json(prog_path, [str(i) for i in range(1, last + 1)])
    print(f"applied: inserted {shift} chapters at {start}, chapters.json now {len(chapters)}")
    print(f"raw files: {len(os.listdir(rawdir))} (max {last:04d})")
    print("next: python -m crawler.crawl --bid <id> --rebuild-only")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    f = sub.add_parser("fetch")
    f.add_argument("--aid", type=int, required=True, help="deqixss book id")
    f.add_argument("--plan", required=True, help='JSON list of {"num", "cid"}')
    f.add_argument("--stage", required=True, help="where to write NNNN.txt")
    f.add_argument("--delay", type=float, default=2.0)
    f.add_argument("--expect", type=int, default=12, help="chapter count to warn about")
    f.set_defaults(func=cmd_fetch)

    a = sub.add_parser("apply")
    a.add_argument("--workdir", required=True)
    a.add_argument("--stage", required=True)
    a.add_argument("--insert-at", type=int, required=True, dest="insert_at")
    a.add_argument(
        "--url-template",
        default="",
        help="url recorded in chapters.json for the inserted entries (default empty: "
        "the primary source has no page for them, same as manually appended raws)",
    )
    a.add_argument("--dry-run", action="store_true")
    a.set_defaults(func=cmd_apply)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
