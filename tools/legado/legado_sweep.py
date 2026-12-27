# -*- coding: utf-8 -*-
"""Sweep legado book sources: search for the novel title, detect hits by raw bytes."""
import ast
import codecs
import concurrent.futures as cf
import io
import json
import os
import re
import sys
import threading
import time
import urllib.parse
from urllib.parse import urljoin, urlparse

import requests

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

HERE = os.path.dirname(os.path.abspath(__file__))
SRC_FILE = os.path.join(HERE, "legado_sources_clean.json")
OUT_FILE = os.path.join(HERE, "legado_hits.json")

FULL = "高考日我逃进校霸怀里"
KEYWORD = FULL


def make_needles(*titles):
    """``(bytes, title)`` in both encodings the sites answer in."""
    out = []
    for title in titles:
        for enc in ("utf-8", "gbk"):
            try:
                out.append((title.encode(enc), title))
            except UnicodeEncodeError:
                pass    # not a GBK title: a lossy needle would match other pages
    return out


NEEDLES = make_needles(FULL, "逃进校霸怀里")

MAX_WORKERS = 20
TIMEOUT = 10
CTX = threading.local()


def log(*a):
    print(*a, flush=True)


def get_session():
    if not hasattr(CTX, "s"):
        s = requests.Session()
        s.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                          "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
        })
        CTX.s = s
    return CTX.s


def parse_opts(spec):
    spec = spec.strip()
    for loader in (ast.literal_eval, json.loads):
        try:
            v = loader(spec)
            if isinstance(v, dict):
                return v
        except Exception:
            pass
    return None


def arith(node, names):
    """Value of a parsed ``(page-1)*20`` style expression.

    The expressions come from book sources downloaded from strangers, so they
    are never handed to ``eval``: even without builtins that runs any code.
    """
    if isinstance(node, ast.Expression):
        return arith(node.body, names)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, str)):
        return node.value
    if isinstance(node, ast.Name) and node.id in names:
        return names[node.id]
    if isinstance(node, ast.BinOp):
        left, right = arith(node.left, names), arith(node.right, names)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(left, int) and isinstance(right, int):
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
    raise ValueError("unsupported expression")


def expr_value(expr, key=None, page=1):
    """Evaluate legado {{ ... }} inner expression -> plain (unencoded) string."""
    if key is None:
        key = KEYWORD
    expr = expr.strip()
    if expr in ("key", "Key", "searchKey", "SearchKey", "pureKey"):
        return key
    if expr in ("page", "Page", "pageNum"):
        return str(page)
    try:
        return str(arith(ast.parse(expr, mode="eval"), {"page": page, "key": key}))
    except Exception:
        return key


def build_request(src):
    su = (src.get("searchUrl") or "").strip()
    base = (src.get("bookSourceUrl") or "").strip().rstrip("/")
    if not su or not base or "{{" not in su:
        return None
    if su.startswith("@") or "<js>" in su:
        return None

    method, body, charset = "GET", None, None
    url_part = su
    m = re.match(r"^(.*?),\s*(\{[\s\S]*\})\s*$", su)
    if m:
        o = parse_opts(m.group(2))
        if o is not None and any(k in o for k in ("method", "body", "charset", "headers")):
            url_part = m.group(1).strip()
            method = (o.get("method") or "GET").upper()
            body = o.get("body")
            charset = o.get("charset")
            if not url_part:
                return None

    # The charset option covers the query string too: a GBK site searched with
    # UTF-8 bytes finds nothing.
    enc = charset or "utf-8"
    try:
        codecs.lookup(enc)
    except LookupError:
        return None

    def enc_repl(mm):
        return urllib.parse.quote(expr_value(mm.group(1)).encode(enc, errors="ignore"), safe="")

    url_part = re.sub(r"\{\{([\s\S]*?)\}\}", enc_repl, url_part)
    url = url_part if url_part.startswith("http") else urljoin(base + "/", url_part)

    data = None
    headers = {}
    if body and method in ("POST", "PUT"):
        body2 = re.sub(r"\{\{([\s\S]*?)\}\}", enc_repl, body)
        data = body2.encode("ascii", errors="ignore")
        headers["Content-Type"] = "application/x-www-form-urlencoded"

    hdr = src.get("header")
    if isinstance(hdr, str) and hdr.strip().startswith("{"):
        try:
            h = json.loads(hdr)
            if isinstance(h, dict):
                for k, v in h.items():
                    if isinstance(v, str):
                        headers.setdefault(k, v)
        except Exception:
            pass
    return (url, method, data, headers)


def do_search(item):
    name, src = item
    try:
        built = build_request(src)
    except Exception:
        return None
    if not built:
        return None
    url, method, data, headers = built
    s = get_session()
    try:
        if method == "GET":
            r = s.get(url, headers=headers, timeout=TIMEOUT, allow_redirects=True)
        else:
            r = s.request(method, url, data=data, headers=headers, timeout=TIMEOUT, allow_redirects=True)
        content = r.content
        for nd, key_s in NEEDLES:
            if nd in content:
                txt = content.decode("utf-8", errors="ignore")
                i = txt.find(key_s)
                if i < 0:
                    txt = content.decode("gbk", errors="ignore")
                    i = txt.find(key_s)
                ctx = re.sub(r"\s+", " ", txt[max(0, i - 300):i + 400]) if i >= 0 else ""
                return {
                    "name": name,
                    "srcUrl": src.get("bookSourceUrl"),
                    "req": url[:300],
                    "status": r.status_code,
                    "len": len(content),
                    "ctx": ctx[:900],
                }
        return None
    except Exception:
        return None


def main():
    global KEYWORD, NEEDLES, OUT_FILE
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    if len(sys.argv) > 2:
        KEYWORD = sys.argv[2]
        NEEDLES = make_needles(KEYWORD)
        OUT_FILE = os.path.join(HERE, "legado_hits_" + re.sub(r"\W+", "_", KEYWORD) + ".json")
    log(f"keyword: {KEYWORD} -> {OUT_FILE}")
    srcs = json.load(open(SRC_FILE, encoding="utf-8"))
    log(f"loaded {len(srcs)} sources")

    tasks = []
    seen_host = set()
    skipped = 0
    for s in srcs:
        base = (s.get("bookSourceUrl") or "").strip()
        host = urlparse(base).netloc.lower()
        if not host:
            continue
        su = (s.get("searchUrl") or "")
        if not su or su.strip().startswith("@") or "<js>" in su or "{{" not in su:
            skipped += 1
            continue
        if host in seen_host:
            continue
        seen_host.add(host)
        tasks.append((s.get("bookSourceName") or "?", s))

    log(f"unique hosts with usable search: {len(tasks)} (skipped: {skipped})")
    if limit:
        tasks = tasks[:limit]
        log(f"LIMIT -> {len(tasks)}")

    hits = []
    done = 0
    t0 = time.time()
    with cf.ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
        futs = {ex.submit(do_search, t): t for t in tasks}
        for fut in cf.as_completed(futs):
            done += 1
            try:
                res = fut.result()
            except Exception:
                res = None
            if res:
                hits.append(res)
                log(f"  HIT #{len(hits)}: {res['name']} | {res['req'][:95]}")
                log(f"     ctx: {res['ctx'][:260]}")
            if done % 100 == 0:
                log(f"... {done}/{len(tasks)} ({time.time()-t0:.0f}s) hits={len(hits)}")

    log(f"DONE {done} in {time.time()-t0:.0f}s | hits={len(hits)}")
    with open(OUT_FILE, "w", encoding="utf-8") as f:
        json.dump(hits, f, ensure_ascii=False, indent=1)
    log("saved", OUT_FILE)
    for h in hits:
        log(" *", h["name"], "|", h["req"][:100])


if __name__ == "__main__":
    main()
