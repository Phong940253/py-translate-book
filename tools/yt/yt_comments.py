# -*- coding: utf-8 -*-
"""Fetch YouTube comments for the video via yt-dlp's extractor."""
import json
import os

import yt_dlp

OUT = r"C:\Users\phong\AppData\Local\Temp\opencode"

opts = {
    "skip_download": True,
    "write_comments": True,
    "extractor_args": {"youtube": {"max_comments": ["all", "all"]}},
    "quiet": True,
    "no_warnings": True,
    "cache-dir": os.path.join(OUT, "ytdlp_cache"),
}

with yt_dlp.YoutubeDL(opts) as ydl:
    info = ydl.extract_info("https://www.youtube.com/watch?v=FgekYLXB1fg", download=False)

print("channel:", info.get("channel"), "|", info.get("uploader"))
print("channel_url:", info.get("channel_url"))
comments = info.get("comments") or []
print("comments:", len(comments))

texts = []
for c in comments:
    t = c.get("text", "")
    texts.append(f"{c.get('author','')}: {t}")

with open(os.path.join(OUT, "yt_comments.txt"), "w", encoding="utf-8") as f:
    f.write("\n\n".join(texts))

# print comments mentioning novel-name-ish keywords
import re

kw = re.compile(r"tên|truyện|tiểu thuyết|nguồn|dịch|trung|quốc|笔趣|小说|fanqie|truyenfull|wattpad", re.I)
hit = [t for t in texts if kw.search(t)]
print("keyword hits:", len(hit))
for t in hit[:30]:
    print("---")
    print(t[:500])
