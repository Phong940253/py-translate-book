# -*- coding: utf-8 -*-
"""Fetch YouTube video metadata, transcript and comments via innertube (no cookies).

Usage:
    python yt_video_info.py <url-or-id> [--pages N] [--transcript] [--out FILE]

--pages N    number of comment pages (about 20 comments per page, default 3)
--transcript also fetch the caption track (auto or manual) if available
--out FILE   save full text report to FILE (utf-8)
"""
from __future__ import annotations

import argparse
import io
import json
import re
import sys

import requests

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


def video_id(s: str) -> str:
    m = re.search(r"(?:v=|youtu\.be/|shorts/|embed/)([A-Za-z0-9_-]{11})", s)
    return m.group(1) if m else s.strip()


def parse_obj_after(text: str, marker: str):
    i = text.find(marker)
    if i == -1:
        return None
    j = text.find("{", i)
    if j == -1:
        return None
    obj, _ = json.JSONDecoder().raw_decode(text[j:])
    return obj


def walk(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from walk(v)


def first(node, pred):
    for d in walk(node):
        if pred(d):
            return d
    return None


def jstr(pattern: str, html: str):
    m = re.search(pattern, html)
    if not m:
        return None
    try:
        return json.loads('"' + m.group(1) + '"')
    except Exception:
        return m.group(1)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("url")
    ap.add_argument("--pages", type=int, default=3, help="comment pages (20/page)")
    ap.add_argument("--transcript", action="store_true")
    ap.add_argument("--out")
    args = ap.parse_args()

    if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass

    vid = video_id(args.url)
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.8"})
    r = s.get(f"https://www.youtube.com/watch?v={vid}&hl=vi", timeout=30)
    html = r.text
    out_lines = []

    def emit(*a):
        line = " ".join(str(x) for x in a)
        print(line)
        out_lines.append(line)

    emit("url: https://www.youtube.com/watch?v=" + vid)
    emit("title:", jstr(r'"title":"((?:[^"\\]|\\.)*)","lengthSeconds"', html))
    emit("channel:", jstr(r'"ownerChannelName":"((?:[^"\\]|\\.)*)"', html))
    emit("published:", jstr(r'"publishDate":"([^"]*)"', html))
    emit("=== DESCRIPTION ===")
    emit(jstr(r'"shortDescription":"((?:[^"\\]|\\.)*)"\s*,\s*"(?:isCrawlable|isLivePlayback)', html) or "(not found)")

    api_key = (re.search(r'"INNERTUBE_API_KEY":"([^"]+)"', html) or [None, None])[1]
    ver = (re.search(r'"INNERTUBE_CLIENT_VERSION":"([^"]+)"', html) or [None, None])[1]
    ctx = {"client": {"clientName": "WEB", "clientVersion": ver or "2.20240101.00.00",
                      "hl": "vi", "gl": "VN"}}

    if args.transcript and api_key:
        tm = re.search(r'"getTranscriptEndpoint":\{"params":"([^"]+)"', html)
        if tm:
            try:
                resp = s.post(
                    f"https://www.youtube.com/youtubei/v1/get_transcript?key={api_key}&prettyPrint=false",
                    json={"context": ctx, "params": tm.group(1)}, timeout=30)
                data = resp.json()
                segs = []
                for d in walk(data):
                    seg = d.get("transcriptSegmentRenderer")
                    if seg:
                        text = "".join(run.get("text", "")
                                       for run in seg.get("snippet", {}).get("runs", []))
                        segs.append(text)
                emit("=== TRANSCRIPT (%d segments) ===" % len(segs))
                emit(" ".join(segs))
            except Exception as e:
                emit("transcript error:", repr(e))
        else:
            emit("transcript: no getTranscriptEndpoint (no captions)")

    comments = []
    seen = set()
    if api_key:
        initial = parse_obj_after(html, "ytInitialData = ") or parse_obj_after(html, "ytInitialData=")
        token = None
        sec = first(initial, lambda d: d.get("sectionIdentifier") == "comment-item-section") if initial else None
        if sec:
            cc = first(sec, lambda d: isinstance(d.get("continuationCommand"), dict))
            if cc:
                token = cc["continuationCommand"].get("token")
        for page in range(args.pages):
            if not token:
                break
            prev_count = len(comments)
            try:
                resp = s.post(
                    f"https://www.youtube.com/youtubei/v1/next?key={api_key}&prettyPrint=false",
                    json={"context": ctx, "continuation": token},
                    headers={"X-Youtube-Client-Name": "1",
                             "X-Youtube-Client-Version": ver or "2.20240101.00.00"},
                    timeout=30)
                data = resp.json()
            except Exception as e:
                emit("comments page error:", repr(e))
                break
            for d in walk(data):
                p = d.get("commentEntityPayload")
                if not p:
                    continue
                text = (((p.get("properties") or {}).get("content") or {}).get("content")) or ""
                author = ((p.get("author") or {}).get("displayName")) or ""
                key = (author, text[:100])
                if key in seen or not text:
                    continue
                seen.add(key)
                comments.append((author, text))
            tokens = [d["continuationCommand"]["token"] for d in walk(data)
                      if isinstance(d.get("continuationCommand"), dict)
                      and d["continuationCommand"].get("token")]
            nxt = tokens[-1] if tokens else None
            token = nxt if nxt and nxt != token else None
            emit(f"  [comments] page {page + 1}: +{len(comments) - prev_count} "
                 f"(total {len(comments)}), more={'yes' if token else 'no'}")

    emit("=== COMMENTS (%d) ===" % len(comments))
    for author, text in comments:
        emit(f"[{author}] {text}")

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write("\n".join(out_lines))
        print("saved:", args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
