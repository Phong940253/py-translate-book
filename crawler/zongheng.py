"""Crawl finished books from the Zongheng public chapter API and reader pages."""

import re

import requests
from bs4 import BeautifulSoup

API = "https://bookapi.zongheng.com/api/chapter/getChapterList"
BASE = "https://book.zongheng.com"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


def new_session():
    session = requests.Session()
    session.headers.update(
        {"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"}
    )
    return session


def fetch_toc(session, bid):
    response = session.post(
        API,
        data={"bookId": str(bid)},
        headers={"Referer": f"https://www.zongheng.com/detail/{bid}?tabsName=catalogue"},
        timeout=30,
    )
    response.raise_for_status()
    payload = response.json()
    if payload.get("code") != 0:
        raise RuntimeError(f"Zongheng TOC failed: {payload.get('message', payload)}")

    chapters = []
    for volume in payload.get("result", {}).get("chapterList", []):
        for item in volume.get("chapterViewList", []):
            chapter_id = str(item["chapterId"])
            chapters.append(
                {
                    "ordernum": str(len(chapters) + 1),
                    "title": item["chapterName"].strip(),
                    "url": f"{BASE}/chapter/{bid}/{chapter_id}.html",
                }
            )
    if not chapters:
        raise RuntimeError(f"Zongheng returned no chapters for book {bid}")

    first = session.get(chapters[0]["url"], timeout=30)
    first.raise_for_status()
    soup = BeautifulSoup(first.text, "html.parser")
    title = soup.find("meta", attrs={"property": "og:novel:book_name"})
    author = soup.select_one(".bookinfo a i")
    return (
        title.get("content", "").strip() if title else str(bid),
        author.get_text(strip=True) if author else "",
        chapters,
    )


def fetch_chapter(session, url, timeout=30):
    response = session.get(url, timeout=timeout)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    title_node = soup.select_one(".title_txtbox")
    content = soup.select_one("div.content")
    if content is None:
        raise RuntimeError(f"Zongheng chapter body not found: {url}")
    title = title_node.get_text(" ", strip=True) if title_node else ""
    paragraphs = [
        p.get_text(" ", strip=True)
        for p in content.find_all("p")
        if p.get_text(" ", strip=True)
    ]
    if not paragraphs:
        text = content.get_text("\n", strip=True)
        paragraphs = [line.strip() for line in re.split(r"\n+", text) if line.strip()]
    if not paragraphs:
        raise RuntimeError(f"Zongheng chapter is empty: {url}")
    return title, paragraphs
