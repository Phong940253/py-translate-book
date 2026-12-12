"""Offline unit tests for crawler (no network, no AI calls).

Covers:
  TC-C1: fetch_toc parses clist JSON + book title/author from HTML.
  TC-C2: fetch_chapter extracts clean paragraphs from article HTML.
  TC-C3: build_epub produces a readable EPUB with one file per chapter.
  TC-C4: shu69 TOC/chapter parsing (69shuba, Cloudflare source).
  TC-C5: xszj TOC/chapter parsing incl. multi-screen stitching.
  TC-C6: fanqie TOC/chapter parsing incl. PUA font decode.
"""
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ebooklib import epub as _epub

from crawler import crawl as crawl_cli
from crawler import deqixss, fanqie, ixdzs, shu69, xszj
from crawler.to_epub import build_epub


class _FakeResp:
    def __init__(self, text="", payload=None):
        self.text = text
        self._payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


TOC_HTML = """
<html><body>
<h1>反派：迎娶盲人未婚妻</h1>
<a class="bauthor" href="/author/x">牛头人战士</a>
</body></html>
"""

CHAPTER_HTML = """
<html><body>
<h1 class="page-d-name">第1章 标题</h1>
<article class="page-content"><h3>第1章 标题</h3>
<section><p>江海市。</p><p>  </p><p>天湖洞一号别墅内。</p></section>
</article>
</body></html>
"""

CHAPTER_HTML_JUNK = """
<html><body>
<h1 class="page-d-name">第11章 你这个大少爷还会做饭？</h1>
<article class="page-content"><h3>第11章 你这个大少爷还会做饭？</h3>
<section><p>app2;</p><p>第11章你这个大少爷还会做饭？</p><p>黄昏的下午。</p><p>app2;</p><p>chaptererror;</p></section>
</article>
</body></html>
"""

CHAPTER_HTML_DOUBLE_DUP = """
<html><body>
<h1 class="page-d-name">第261章 很自然带入角色的顾言</h1>
<article class="page-content"><h3>第261章 很自然带入角色的顾言</h3>
<section><p>app2;</p><p>第261章很自然带入角色的顾言</p><p>第261章很自然带入角色的顾言</p><p>君王？</p></section>
</article>
</body></html>
"""


class TestFetchToc(unittest.TestCase):
    def test_parses_clist_and_meta(self):
        payload = {
            "rs": 200,
            "data": [
                {"ctype": "1", "ordernum": "0", "title": "第一卷"},
                {"ctype": "0", "ordernum": "1", "title": "第1章 标题"},
                {"ctype": "0", "ordernum": "2", "title": "第2章 标题2"},
            ],
        }
        session = ixdzs.new_session()
        with patch.object(
            session, "get", return_value=_FakeResp(text=TOC_HTML)
        ), patch.object(
            session, "post", return_value=_FakeResp(text="{}", payload=payload)
        ):
            title, author, chapters = ixdzs.fetch_toc(session, "546610")
        self.assertEqual(title, "反派：迎娶盲人未婚妻")
        self.assertEqual(author, "牛头人战士")
        self.assertEqual(len(chapters), 2)  # volume header skipped
        self.assertEqual(
            chapters[0]["url"], "https://ixdzs8.com/read/546610/p1.html"
        )

    def test_clist_error_raises(self):
        session = ixdzs.new_session()
        with patch.object(
            session, "get", return_value=_FakeResp(text=TOC_HTML)
        ), patch.object(
            session,
            "post",
            return_value=_FakeResp(text="{}", payload={"rs": 500}),
        ):
            with self.assertRaises(RuntimeError):
                ixdzs.fetch_toc(session, "546610")


class TestFetchChapter(unittest.TestCase):
    def test_extracts_paragraphs(self):
        session = ixdzs.new_session()
        with patch.object(
            session, "get", return_value=_FakeResp(text=CHAPTER_HTML)
        ):
            title, paras = ixdzs.fetch_chapter(
                session, "https://ixdzs8.com/read/546610/p1.html"
            )
        self.assertEqual(title, "第1章 标题")
        self.assertEqual(paras, ["江海市。", "天湖洞一号别墅内。"])

    def test_missing_article_raises(self):
        session = ixdzs.new_session()
        with patch.object(session, "get", return_value=_FakeResp(text="<html></html>")):
            with self.assertRaises(RuntimeError):
                ixdzs.fetch_chapter(session, "https://ixdzs8.com/read/1/p1.html")

    def test_strips_template_junk_and_dup_title(self):
        session = ixdzs.new_session()
        with patch.object(
            session, "get", return_value=_FakeResp(text=CHAPTER_HTML_JUNK)
        ):
            title, paras = ixdzs.fetch_chapter(
                session, "https://ixdzs8.com/read/546610/p11.html"
            )
        self.assertEqual(title, "第11章 你这个大少爷还会做饭？")
        self.assertEqual(paras, ["黄昏的下午。"])

    def test_strips_double_dup_title(self):
        session = ixdzs.new_session()
        with patch.object(
            session, "get", return_value=_FakeResp(text=CHAPTER_HTML_DOUBLE_DUP)
        ):
            _, paras = ixdzs.fetch_chapter(
                session, "https://ixdzs8.com/read/546610/p261.html"
            )
        self.assertEqual(paras, ["君王？"])


SHU69_TOC_HTML = """
<html><head><meta charset="utf-8"></head><body>
<div class="catalog" id="catalog" data-eid="0">
 <h1 class="muluh1"><a href="https://www.69shuba.com/book/84642.htm">最新章节</a></h1>
 <ul>
  <li data-num="1"><a href="https://www.69shuba.com/txt/84642/39380099">第1章 重生校园时代，拯救校花陈着【新书</a></li>
  <li data-num="2"><a href="/txt/84642/39380100">第2章 没藏东西？这不还有一层衣服吗！【新</a></li>
 </ul>
</div>
</body></html>
"""

SHU69_META_HTML = """
<html><head><meta charset="utf-8"></head><body>
<h1>重生：开局逮到高冷校花超市偷窃</h1>
作者： 黄柏涵
</body></html>
"""

SHU69_CHAPTER_HTML = """
<html><head><meta charset="gbk"></head><body>
<div class="txtnav">
 <h1 class="hide720">第1章 重生校园时代，拯救校花陈着【新书求收藏】</h1>
 <div class="txtinfo hide720"><span>2024-11-20</span><span>作者： 黄柏涵</span></div>
 <div id="txtright"><script>loadAdv(2, 0);</script></div>
 第1章 重生校园时代，拯救校花陈着【新书求收藏】<br/><br/>
 “你说什么？当年投票竞选体育委员？”<br/><br/>
 咖啡厅里，人影绰绰。<br/><br/>
 (本章完)
</div>
</body></html>
"""


class TestShu69Toc(unittest.TestCase):
    def test_parses_catalog_and_relative_urls(self):
        chapters = shu69.parse_toc_html(SHU69_TOC_HTML, "84642")
        self.assertEqual(len(chapters), 2)
        self.assertEqual(chapters[0]["ordernum"], "1")
        self.assertEqual(
            chapters[0]["url"], "https://www.69shuba.com/txt/84642/39380099"
        )
        self.assertEqual(chapters[1]["url"], "https://www.69shuba.com/txt/84642/39380100")

    def test_challenge_raises(self):
        with self.assertRaises(RuntimeError):
            shu69.parse_toc_html("<html>Just a moment...</html>", "84642")

    def test_parses_meta(self):
        title, author = shu69.parse_meta_html(SHU69_META_HTML)
        self.assertEqual(title, "重生：开局逮到高冷校花超市偷窃")
        self.assertEqual(author, "黄柏涵")


class TestShu69Chapter(unittest.TestCase):
    def test_strips_h1_meta_ad_and_dup_title(self):
        title, paras = shu69.parse_chapter_html(SHU69_CHAPTER_HTML)
        self.assertEqual(title, "第1章 重生校园时代，拯救校花陈着【新书求收藏】")
        self.assertEqual(
            paras,
            ["“你说什么？当年投票竞选体育委员？”", "咖啡厅里，人影绰绰。"],
        )

    def test_gbk_bytes_decode(self):
        raw = "<meta charset=\"gbk\">".encode("ascii") + "第1章".encode("gb18030")
        self.assertIn("第1章", shu69._decode(raw))

    def test_challenge_raises(self):
        with self.assertRaises(RuntimeError):
            shu69.parse_chapter_html("<html>Just a moment...</html>")

    def test_strips_sequence_prefix_and_heading_variant(self):
        # <h1> prefixed with the catalogue sequence number, body heading written
        # with a different decoration (em dash) than the <h1>.
        html = """
        <div class="txtnav">
          <h1>45.第44章 什么？你没上厕所？憋不住了？</h1>
          <div class="txtinfo"><span>2025-01-02</span></div>
          第44章 什么？你没上厕所？憋不住了？<br/><br/>
          她的脸涨得通红。<br/><br/>
          第45章 是下一章的标题吗<br/>
        </div>
        """
        title, paras = shu69.parse_chapter_html(html)
        self.assertEqual(title, "第44章 什么？你没上厕所？憋不住了？")
        self.assertEqual(paras[0], "她的脸涨得通红。")
        # a later paragraph that merely starts with a chapter number stays
        self.assertEqual(paras[1], "第45章 是下一章的标题吗")

    def test_strips_emdash_heading_duplicate(self):
        html = """
        <div class="txtnav">
          <h1>第50章 来，跟我学，啊【第二更】</h1>
          第50章 来，跟我学，啊——【第二更】<br/><br/>
          黄柏涵清了清嗓子。<br/>
        </div>
        """
        title, paras = shu69.parse_chapter_html(html)
        self.assertEqual(title, "第50章 来，跟我学，啊【第二更】")
        self.assertEqual(paras, ["黄柏涵清了清嗓子。"])


    def test_recovers_from_dead_browser(self):
        html = SHU69_CHAPTER_HTML.replace('charset="gbk"', 'charset="utf-8"').encode("utf-8")
        session = _StubSession([OSError("urlopen error"), OSError("gone"), html])
        with patch("crawler.shu69.time.sleep"):
            title, paras = shu69.fetch_chapter(
                session, "https://www.69shuba.com/txt/84642/39380099"
            )
        self.assertEqual(session.closed, 2)  # broken session dropped each time
        self.assertEqual(session.ensured, 3)
        self.assertEqual(title, "第1章 重生校园时代，拯救校花陈着【新书求收藏】")
        self.assertEqual(paras[0], "“你说什么？当年投票竞选体育委员？”")

    def test_parse_errors_are_not_retried(self):
        session = _StubSession([b"<html>Just nothing</html>"])
        with self.assertRaises(RuntimeError):
            shu69.fetch_chapter(session, "https://www.69shuba.com/txt/84642/39380099")
        self.assertEqual(session.closed, 0)


class _StubSession:
    def __init__(self, results):
        self.results = list(results)
        self.closed = 0
        self.ensured = 0

    def ensure(self, url):
        self.ensured += 1

    def close(self):
        self.closed += 1

    def fetch_bytes(self, url, timeout=60):
        item = self.results.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class TestBuildEpub(unittest.TestCase):
    def test_epub_roundtrip(self):
        chapters = [
            {"title": "第1章 标题", "paragraphs": ["江海市。", "天湖洞一号别墅内。"]},
            {"title": "第2章 标题2", "paragraphs": ["第二章正文。"]},
        ]
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "book.epub")
            build_epub("书名", "作者", chapters, out)
            book = _epub.read_epub(out)
            self.assertEqual(book.get_metadata("DC", "title")[0][0], "书名")
            docs = [
                i
                for i in book.get_items()
                if i.file_name.startswith("chap_")
            ]
            self.assertEqual(len(docs), 2)
            self.assertIn("江海市", docs[0].content.decode("utf-8"))


class TestCliTitleOverride(unittest.TestCase):
    """--title renames the book when the source itself renamed it."""

    def _run_rebuild(self, workdir, title=None):
        argv = ["crawl", "--source", "ixdzs", "--bid", "999", "--workdir", workdir, "--rebuild-only"]
        if title is not None:
            argv += ["--title", title]
        with patch.object(sys, "argv", argv):
            crawl_cli.main()

    def test_rebuild_uses_overridden_title(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "raw"))
            with open(os.path.join(d, "raw", "0001.txt"), "w", encoding="utf-8") as f:
                f.write("第1章 开始\n　　正文一段。\n")
            meta = {
                "title": "旧书名",
                "author": "作者",
                "chapters": [{"ordernum": "1", "title": "第1章 开始", "url": "u"}],
            }
            with open(os.path.join(d, "chapters.json"), "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False)

            self._run_rebuild(d, title="新书名")

            self.assertTrue(os.path.exists(os.path.join(d, "新书名.epub")))
            with open(os.path.join(d, "chapters.json"), encoding="utf-8") as f:
                saved = json.load(f)
            self.assertEqual(saved["title"], "新书名")
            # override must not lose chapter metadata
            self.assertEqual(saved["author"], "作者")
            self.assertEqual(saved["chapters"][0]["ordernum"], "1")

    def test_rebuild_without_title_keeps_existing_title(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "raw"))
            with open(os.path.join(d, "raw", "0001.txt"), "w", encoding="utf-8") as f:
                f.write("第1章 开始\n　　正文一段。\n")
            meta = {
                "title": "旧书名",
                "author": "作者",
                "chapters": [{"ordernum": "1", "title": "第1章 开始", "url": "u"}],
            }
            with open(os.path.join(d, "chapters.json"), "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False)

            self._run_rebuild(d)

            self.assertTrue(os.path.exists(os.path.join(d, "旧书名.epub")))


XSZJ_TOC_HTML = """
<html><head><meta charset="utf-8"></head><body>
<div id="list"><dl><div id="content_1">
  <a href="/b/336003/c/1772342" rel="chapter"><dd>第1章 第01章 校花当众送奶茶</dd></a>
  <a href="/b/336003/c/1772347" rel="chapter"><dd>第2章 第02章 高冷校花居然是未婚妻</dd></a>
  <a href="/b/336003/c/1772404" rel="chapter"><dd>第10章 校花高冷女神人设要崩了</dd></a>
</div></dl></div>
</body></html>
"""

XSZJ_META_HTML = """
<html><head><meta charset="utf-8"></head><body>
<div id="info">
  <h1>好烦啊，高冷校花天天倒追我</h1>
  <p>作者：<a href="/z/%E4%B8%80%E5%8F%AA%E5%B0%8F%E6%B0%B4%E4%BA%BA" title="x">一只小水人</a></p>
</div>
</body></html>
"""

XSZJ_CHAPTER_PAGE1 = """
<html><head><meta charset="utf-8">
<title>第01章 校花当众送奶茶-好烦啊，高冷校花天天倒追我第1章(1/3)-小说之家</title>
</head><body>
<div id="content"><div id="booktxt">
  <p></p><p>　　“大家快看，苏校花来我们新生晚会了！！”</p>
  <p>　　虽然这个未婚</p><p>　　：</p>
</div></div>
<div class="bottem2"><a rel="prev" href="/b/336003/c/1772342?page=2">下一页</a></div>
</body></html>
"""

XSZJ_CHAPTER_PAGE2 = """
<html><head><meta charset="utf-8">
<title>第01章 校花当众送奶茶-好烦啊，高冷校花天天倒追我第1章(2/3)-小说之家</title>
</head><body>
<div id="content"><div id="booktxt">
  <p>　　妻张成已经十年没见了，年底就是婚期了。</p>
  <p>　　众人都看呆了。</p><p>　　：</p>
</div></div>
<div class="bottem2"><a rel="prev" href="javascript:void(0);">没有了</a></div>
</body></html>
"""


class _FakeResp:
    def __init__(self, text="", payload=None):
        self.text = text
        self._payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


class _FakeXszjSession:
    """GET keyed by url (page2 matched by its ?page= suffix)."""

    def __init__(self, responses):
        self.responses = responses  # list of (needle, html)
        self.calls = []

    def get(self, url, timeout=20):
        self.calls.append(url)
        for needle, html in self.responses:
            if needle in url:
                return _FakeResp(text=html)
        raise AssertionError(f"unexpected url {url}")


class _FakeSeqXszjSession:
    """Returns queued (needle, html) responses in order, one per call."""

    def __init__(self, queue):
        self.queue = list(queue)
        self.calls = []

    def get(self, url, timeout=20):
        self.calls.append(url)
        if not self.queue:
            raise AssertionError(f"queue exhausted for {url}")
        needle, html = self.queue.pop(0)
        assert needle in url, f"unexpected url {url}"
        return _FakeResp(text=html)


class TestXszjToc(unittest.TestCase):
    def test_parses_ordered_toc_and_strips_dup_seq(self):
        chapters = xszj.parse_toc_html(XSZJ_TOC_HTML, "336003")
        self.assertEqual(len(chapters), 3)
        self.assertEqual(chapters[0]["ordernum"], "1")
        self.assertEqual(chapters[0]["title"], "第01章 校花当众送奶茶")
        self.assertEqual(chapters[0]["url"], "https://xszj.org/b/336003/c/1772342")
        # no inner seq in the site title -> keep the full dd text
        self.assertEqual(chapters[2]["title"], "第10章 校花高冷女神人设要崩了")

    def test_strips_a_site_prefix_in_front_of_the_author_s_own_numbering(self):
        # book 37677 (我女友是up主): the author numbered part of the book in
        # Chinese numerals, so 93 catalogue entries read "第11章 第十一章 …".
        html = (
            '<html><body><div id="list"><dl>'
            '<a href="/b/37677/c/1"><dd>第11章 第十一章 磨了一中午的剑身</dd></a>'
            '<a href="/b/37677/c/2"><dd>第12章 兄弟，长得丑不是你的错</dd></a>'
            '</dl></div></body></html>'
        )
        chapters = xszj.parse_toc_html(html, "37677")
        self.assertEqual(chapters[0]["title"], "第十一章 磨了一中午的剑身")
        # an author title without its own numbering keeps the site's prefix
        self.assertEqual(chapters[1]["title"], "第12章 兄弟，长得丑不是你的错")

    def test_parses_meta(self):
        title, author = xszj.parse_meta_html(XSZJ_META_HTML, "336003")
        self.assertEqual(title, "好烦啊，高冷校花天天倒追我")
        self.assertEqual(author, "一只小水人")


XSZJ_CHAPTER_WATERMARK = """
<html><head><meta charset="utf-8">
<title>第02章 高冷校花居然是未婚妻-好烦啊，高冷校花天天倒追我第2章(1/1)-小说之家</title>
</head><body>
<div id="content"><div id="booktxt">
  <p>　　苏校花找的人，居然是新生代表，家世也很好。M.Ι.</p>
  <p>　　这要是接了奶茶，就成了眼中钉肉中刺了。Ｅ</p>
  <p>　　真是人比人气死人！！.</p>
</div></div>
</body></html>
"""


class TestDropHeadingParagraphs(unittest.TestCase):
    """xszj (book 287409) repeats the heading as the body's first paragraph,
    with or without the catalogue's numbering and with small punctuation
    differences ("年年姐姐亲亲~" under "第105章 年年姐姐亲亲")."""

    def test_the_heading_is_dropped_with_and_without_its_numbering(self):
        self.assertEqual(
            crawl_cli.drop_heading_paragraphs("第419章 六一书单推荐", ["六一书单推荐", "跟群里的大佬约好。"]),
            ["跟群里的大佬约好。"],
        )
        self.assertEqual(
            crawl_cli.drop_heading_paragraphs("第1章 菠萝手机是什么鬼？", ["第1章 菠萝手机是什么鬼？", "正文。"]),
            ["正文。"],
        )

    def test_a_tilde_or_wrapper_difference_still_counts_as_the_heading(self):
        self.assertEqual(
            crawl_cli.drop_heading_paragraphs(
                "第105章 年年姐姐亲亲（为盟主“张三”加更）",
                ["第105章 年年姐姐亲亲~（为盟主“张三”加更）", "这话听的颜池醋心里一紧。"],
            ),
            ["这话听的颜池醋心里一紧。"],
        )

    def test_a_heading_split_over_two_paragraphs_is_dropped(self):
        # book 443442 (贫道要考大学): <h1> arrives as "第78章" and then the
        # rest of the title on its own line.
        self.assertEqual(
            crawl_cli.drop_heading_paragraphs(
                "第78章 901家庭大合影", ["第78章", "901家庭大合影", "正文开始。"]
            ),
            ["正文开始。"],
        )

    def test_a_title_variant_with_a_star_still_counts(self):
        # "第202章 班长和小知了4100米之战" over a body heading
        # "第202章 班长和小知了4*100米之战"
        self.assertEqual(
            crawl_cli.drop_heading_paragraphs(
                "第202章 班长和小知了4100米之战",
                ["第202章 班长和小知了4*100米之战", "在陈拾安的一拖三下。"],
            ),
            ["在陈拾安的一拖三下。"],
        )

    def test_a_heading_with_stale_numbering_is_dropped(self):
        # book 65837 (我和软萌女友的恋爱日常): the page heading still carried the
        # numbering of an earlier revision ("第1183章…" over "第1186章 …").
        self.assertEqual(
            crawl_cli.drop_heading_paragraphs(
                "第1186章 叶学长，你不是人啊！",
                ["第1183章叶学长，你不是人啊！", "下午六点钟，天色已经有些昏沉。"],
            ),
            ["下午六点钟，天色已经有些昏沉。"],
        )

    def test_story_text_that_merely_starts_like_the_heading_is_kept(self):
        paras = ["“六一书单推荐”这个标题是他起的，其实内容是别的东西。"]
        self.assertEqual(crawl_cli.drop_heading_paragraphs("第419章 六一书单推荐", paras), paras)


class TestStripGluedTitle(unittest.TestCase):
    """xszj (book 287409, 重生之逆流十年) glues the heading onto the first
    paragraph: "第50章 晚饭抢鸡腿临近傍晚的时候， …"""

    def test_the_heading_is_split_off_the_first_paragraph(self):
        paras = ["第50章 晚饭抢鸡腿临近傍晚的时候，徐岁岁总算玩累了，手里提着小篮子。", "下一段。"]
        fixed = crawl_cli.strip_glued_title("第50章 晚饭抢鸡腿", paras)
        self.assertEqual(fixed[0], "临近傍晚的时候，徐岁岁总算玩累了，手里提着小篮子。")
        self.assertEqual(fixed[1], "下一段。")

    def test_spacing_differences_do_not_matter(self):
        paras = ["第100章你们这发展有点快了吧？！（首订满4200的加更）陈闻愣了一下，随即笑起来。"]
        fixed = crawl_cli.strip_glued_title("第100章 你们这发展有点快了吧？！（首订满4200的加更）", paras)
        self.assertEqual(fixed[0], "陈闻愣了一下，随即笑起来。")

    def test_story_text_that_is_not_the_heading_is_untouched(self):
        paras = ["2012年，6月7日，下午五点整。", "第二段。"]
        self.assertEqual(crawl_cli.strip_glued_title("第1章 菠萝手机是什么鬼？", paras), paras)
        # a paragraph that only starts with the same characters but is not the
        # heading must survive whole
        paras2 = ["“你别问这个了！”陈闻摆了摆手，转身就走。"]
        self.assertEqual(crawl_cli.strip_glued_title("第7章 你别问这个了", paras2), paras2)

    def test_the_heading_without_its_numbering_is_split_off(self):
        # book 443442: <h1> "第79章 知知拍了拍你" over a body starting
        # "知知拍了拍你 人果然不能一直闷在屋子里。"
        self.assertEqual(
            crawl_cli.strip_glued_title(
                "第79章 知知拍了拍你",
                ["知知拍了拍你 人果然不能一直闷在屋子里。", "下一段。"],
            ),
            ["人果然不能一直闷在屋子里。", "下一段。"],
        )

    def test_a_heading_with_nothing_left_after_it_is_left_to_the_caller(self):
        paras = ["第50章 晚饭抢鸡腿", "下一段。"]
        self.assertEqual(
            crawl_cli.strip_glued_title("第50章 晚饭抢鸡腿", paras), paras
        )


class TestStripPreviousChapterOverlap(unittest.TestCase):
    """xszj (book 37677) re-served the previous page in front of some chapters:
    the whole previous chapter (raw/0123.txt held all 72 paragraphs of
    raw/0122.txt) or just its opening lines (raw/0036.txt held 9 of
    raw/0035.txt's first 9)."""

    def test_whole_previous_chapter_is_dropped(self):
        prev = ["第一段。", "第二段。", "第三段。", "第四段。", "第五段。"]
        new = ["半夜，也不知道是几点钟。", "陈闻突然感觉自己的腿被轻轻踩了一脚。",
               "陈闻：“？”"]
        self.assertEqual(crawl_cli.strip_previous_chapter_overlap(prev, prev + new), new)

    def test_partial_opening_is_dropped(self):
        prev = ["一。", "二。", "三。", "四。", "五。", "六。"]
        own = ["又痛了？”陈闻皱眉。", "红糖水煮好了。"]
        self.assertEqual(crawl_cli.strip_previous_chapter_overlap(prev, prev[:3] + own), own)

    def test_two_shared_paragraphs_are_a_coincidence_not_a_duplicate(self):
        prev = ["“早。”", "“早。”", "甲说乙说。"]
        paras = ["“早。”", "“早。”", "新的一段。"]
        self.assertEqual(crawl_cli.strip_previous_chapter_overlap(prev, paras), paras)

    def test_a_chapter_that_repeats_all_of_its_neighbour_keeps_one_paragraph(self):
        prev = ["一。", "二。", "三。", "四。"]
        self.assertEqual(
            crawl_cli.strip_previous_chapter_overlap(prev, list(prev)), ["四。"]
        )

    def test_nothing_to_compare_leaves_the_chapter_alone(self):
        paras = ["一。", "二。", "三。", "四。"]
        self.assertEqual(crawl_cli.strip_previous_chapter_overlap([], paras), paras)
        self.assertEqual(crawl_cli.strip_previous_chapter_overlap(None, paras), paras)


class TestStripLeadingBlob(unittest.TestCase):
    """Safety net in crawler/crawl.py for mirrors that glue the body into one
    paragraph (unterminated <p>): the blob goes, its opening sentence stays."""

    def test_drops_blob_but_keeps_lost_prefix(self):
        p2 = "黄柏涵的询问对她来说不会产生任何情绪波动，毕竟她从来就没有真正在意过他。"
        p3 = "实际上在感情的世界里，情绪太过稳定并不是好事，因为它本质上代表着不在乎。"
        p4 = "所以许悦对黄柏涵是没有任何感觉的，哪怕他确实是个不错的人，也仅此而已。"
        prefix = "许悦站在阳台，看完黄柏涵的信息后，面无表情的放下手机。"
        rest = [p2, p3, p4] * 2  # a realistic blob is a whole chapter
        paras = [prefix + "".join(rest)] + rest
        fixed = crawl_cli.strip_leading_blob(paras)
        self.assertGreater(len(paras[0]), 200)
        self.assertEqual(fixed, [prefix] + rest)

    def test_leaves_normal_chapter_alone(self):
        paras = ["第一段。", "第二段。", "第三段。"]
        self.assertEqual(crawl_cli.strip_leading_blob(paras), paras)
        # a real long paragraph that merely starts with the next one is not a blob
        long_para = "啊。" + "很长的一段" * 60
        paras2 = [long_para, "啊。" + "很长的一段" * 60 + "尾巴。", "第三段。"]
        self.assertEqual(crawl_cli.strip_leading_blob(paras2), paras2)


class TestXszjChapter(unittest.TestCase):
    def test_title_from_tag_and_cut_marker(self):
        title = xszj.chapter_title_from_html(XSZJ_CHAPTER_PAGE1)
        self.assertEqual(title, "第01章 校花当众送奶茶")
        paras, nxt, cut = xszj.parse_chapter_page(XSZJ_CHAPTER_PAGE1)
        self.assertEqual(paras, ["“大家快看，苏校花来我们新生晚会了！！”", "虽然这个未婚"])
        self.assertEqual(nxt, "/b/336003/c/1772342?page=2")
        self.assertTrue(cut)  # lone ： marks the screen cut

    def test_stitches_split_sentence_across_screens(self):
        session = _FakeXszjSession(
            [
                ("page=2", XSZJ_CHAPTER_PAGE2),
                ("1772342", XSZJ_CHAPTER_PAGE1),
            ]
        )
        with patch("crawler.xszj.time.sleep"):
            title, paras = xszj.fetch_chapter(
                session, "https://xszj.org/b/336003/c/1772342"
            )
        self.assertEqual(title, "第01章 校花当众送奶茶")
        self.assertEqual(
            paras,
            [
                "“大家快看，苏校花来我们新生晚会了！！”",
                # the two halves around the ： marker are rejoined
                "虽然这个未婚妻张成已经十年没见了，年底就是婚期了。",
                "众人都看呆了。",
            ],
        )

    def test_strips_the_ad_tag_watermark_of_book_65837(self):
        # 我和软萌女友的恋爱日常: 1 110 paragraph ends carry "xＳ壹贰" or
        # "Ｘxs一②"; real text like "xs弹道" must survive.
        html = """
<html><head><meta charset="utf-8"><title>第1章 意外重生-我和软萌女友的恋爱日常第1章(1/1)-小说之家</title></head>
<body><div id="id"><div id="booktxt">
  <p>　　这会儿不是正在考试吗？xＳ壹贰</p>
  <p>　　“……”Ｘxs一②</p>
  <p>　　xs弹道也是最顶尖的。</p>
  <p>　　正是叶凡和宁希认识的那一年。xＳ壹贰</p>
</div></div></body></html>
"""
        paras, _nxt, _cut = xszj.parse_chapter_page(html)
        self.assertEqual(
            paras,
            ["这会儿不是正在考试吗？", "“……”", "xs弹道也是最顶尖的。", "正是叶凡和宁希认识的那一年。"],
        )

    def test_drops_share_furniture_and_end_marker(self):
        # book 287409 (重生之逆流十年) ships two "share this book" lines, the
        # book's own URL and a trailing "(本章完)" on a batch of chapters.
        html = """
<html><head><meta charset="utf-8"><title>第50章 晚饭抢鸡腿-重生之逆流十年第50章(1/1)-小说之家</title></head>
<body><div id="content"><div id="booktxt">
  <p>　　临近傍晚的时候，徐岁岁总算玩累了。</p>
  <p>　　“身子骨硬朗着呢，肯定能抱到我曾孙子。”(本章完)</p>
  <p>　　小说之家为广大书友们提供好看的网络小说全文免费在线阅读，如果您喜欢本站，请分享给更多的书友们！</p>
  <p>　　（ 本书网址：https://xszj.org/b/287409 ）</p>
</div></div></body></html>
"""
        paras, nxt, cut = xszj.parse_chapter_page(html)
        self.assertEqual(
            paras,
            [
                "临近傍晚的时候，徐岁岁总算玩累了。",
                "“身子骨硬朗着呢，肯定能抱到我曾孙子。”",
            ],
        )
        self.assertIsNone(nxt)
        self.assertFalse(cut)

    def test_strips_anticopy_watermark(self):
        # site appends "M.Ι." / "Ｅ" / "." to random paragraphs
        session = _FakeXszjSession(
            [("1772347", XSZJ_CHAPTER_WATERMARK)]
        )
        _, paras = xszj.fetch_chapter(
            session, "https://xszj.org/b/336003/c/1772347"
        )
        self.assertEqual(
            paras,
            [
                "苏校花找的人，居然是新生代表，家世也很好。",
                "这要是接了奶茶，就成了眼中钉肉中刺了。",
                "真是人比人气死人！！",
            ],
        )

    def test_unterminated_first_p_does_not_duplicate_body(self):
        # xszj leaves the first <p> open on some pages; html.parser then nests
        # the whole chapter inside it, and a naive get_text() emits the entire
        # body as one blob in front of the real paragraphs.
        page = """
        <html><head><title>t-小说之家</title></head><body>
        <div id="booktxt">
          <p>　　第263章 精彩纷呈的众生相圣诞节（中）</p>
          <p>　　许悦站在阳台，看完黄柏涵的信息后，面无表情的放下手机。<p>　　黄柏涵的询问对她来说不会产生任何情绪波动。</p>
          <p>　　实际上在感情的世界里，情绪太过稳定并不是好事。</p>
          <p>　　所以许悦对黄柏涵是没有任何感觉的。</p>
        </div></body></html>
        """
        paras, _nxt, _cut = xszj.parse_chapter_page(page)
        self.assertEqual(
            paras,
            [
                "第263章 精彩纷呈的众生相圣诞节（中）",
                "许悦站在阳台，看完黄柏涵的信息后，面无表情的放下手机。",
                "黄柏涵的询问对她来说不会产生任何情绪波动。",
                "实际上在感情的世界里，情绪太过稳定并不是好事。",
                "所以许悦对黄柏涵是没有任何感觉的。",
            ],
        )

    def test_unterminated_mid_chapter_p_does_not_duplicate(self):
        # same malformed markup, but the open <p> is mid-chapter (a later
        # screen), which used to glue the rest of the screen into one line
        page = """
        <html><head><title>t-小说之家</title></head><body>
        <div id="booktxt">
          <p>　　以陈着现在的积累和阅历，什么样的下属都能够妥善使用。</p>
          <p>　　有德有才像宋晴那样的，破格重用；<p>　　有德无才的，培养使用；</p>
          <p>　　无德无才的，限制使用。</p>
        </div></body></html>
        """
        paras, _nxt, _cut = xszj.parse_chapter_page(page)
        self.assertEqual(
            paras,
            [
                "以陈着现在的积累和阅历，什么样的下属都能够妥善使用。",
                "有德有才像宋晴那样的，破格重用；",
                "有德无才的，培养使用；",
                "无德无才的，限制使用。",
            ],
        )

    def test_empty_body_raises(self):
        session = _FakeXszjSession(
            [("1772342", "<html><body><div id='booktxt'></div></body></html>")]
        )
        with self.assertRaises(RuntimeError):
            xszj.fetch_chapter(session, "https://xszj.org/b/336003/c/1772342")

    def test_decoy_placeholder_retries_then_raises(self):
        # Qidian anti-piracy placeholder served instead of the real chapter
        decoy = """
        <html><head><title>第01章 校花当众送奶茶-x-小说之家</title></head><body>
        <div id="content"><div id="booktxt">
          <p>　　“我是一个失败者，几乎不怎么注意阳光灿烂还是不灿烂，因为没有时间。</p>
        </div></div></body></html>
        """
        session = _FakeXszjSession([("1772342", decoy)])
        with patch("crawler.xszj.time.sleep") as sleep:
            with self.assertRaises(RuntimeError) as ctx:
                xszj.fetch_chapter(session, "https://xszj.org/b/336003/c/1772342")
        self.assertIn("decoy", str(ctx.exception))
        self.assertEqual(len(session.calls), 3)  # tried all attempts
        self.assertEqual(sleep.call_count, 2)  # backoff between attempts

    def test_decoy_then_real_returns_real(self):
        decoy = """
        <html><head><title>t-小说之家</title></head><body>
        <div id="content"><div id="booktxt">
          <p>　　“我是一个失败者，几乎不怎么注意阳光灿烂还是不灿烂，因为没有时间。</p>
        </div></div></body></html>
        """
        real = XSZJ_CHAPTER_PAGE1
        session = _FakeSeqXszjSession(
            [("1772342", decoy), ("1772342", real), ("page=2", XSZJ_CHAPTER_PAGE2)]
        )
        with patch("crawler.xszj.time.sleep"):
            title, paras = xszj.fetch_chapter(
                session, "https://xszj.org/b/336003/c/1772342"
            )
        self.assertEqual(title, "第01章 校花当众送奶茶")
        self.assertTrue(paras)
        self.assertFalse(any("我是一个失败者" in p for p in paras))


FANQIE_TOC_HTML = """
<html><head><meta charset="utf-8"></head><body>
<script>
window.__INITIAL_STATE__={"page":{"bookName":"娇娇青梅一红眼，野戾太子爷轻哄",
"author":"七颗草莓","chapterListWithVolume":[
[{"itemId":"200","needPay":0,"title":"第2章“跟我回家好不好？”","realChapterOrder":"2"},
 {"itemId":"100","needPay":0,"title":"第1章重生","realChapterOrder":"1"}],
[{"itemId":"300","needPay":0,"title":"番外：执念生贪（3）","realChapterOrder":"3"}]]}};
</script></body></html>
"""

FANQIE_READER_HTML = (
    '<html><head><meta charset="utf-8"></head><body><script>\n'
    'window.__INITIAL_STATE__={"reader":{"chapterData":{'
    '"title":"第1章重生","needPay":0,"itemId":"100",'
    '"content":"<p>裴聿\\ue4de\\ue489深黑\\ue44c的\\ue515装，面色却惨\\ue473着。</p>'
    '<p>才回\\ue48a刚搬来这片\\ue3f8墅区。</p>"}}};\n'
    "</script></body></html>"
)


class _FakeFanqieSession:
    def __init__(self, html):
        self.html = html
        self.calls = []

    def get(self, url, timeout=20):
        self.calls.append(url)
        return _FakeResp(text=self.html)


class TestFanqieToc(unittest.TestCase):
    def test_parses_book_meta_and_flattens_volumes_in_order(self):
        title, author, chapters = fanqie.parse_toc_html(FANQIE_TOC_HTML)
        self.assertEqual(title, "娇娇青梅一红眼，野戾太子爷轻哄")
        self.assertEqual(author, "七颗草莓")
        self.assertEqual([c["ordernum"] for c in chapters], ["1", "2", "3"])
        # source title runs together: 第1章 + 重生 -> insert the missing space
        self.assertEqual(chapters[0]["title"], "第1章 重生")
        self.assertEqual(chapters[1]["title"], "第2章 “跟我回家好不好？”")
        # 番外 has no 第N章 prefix -> untouched
        self.assertEqual(chapters[2]["title"], "番外：执念生贪（3）")
        self.assertEqual(chapters[0]["url"], "https://fanqienovel.com/reader/100")

    def test_title_spacing_handles_titles_without_zhang(self):
        # 5 real fanqie titles omit 章 ("第38这是...") - still split number/title
        self.assertEqual(
            fanqie._norm_title("第38这是他亲手养大的女孩"), "第38 这是他亲手养大的女孩"
        )
        self.assertEqual(fanqie._norm_title("第1章重生"), "第1章 重生")
        # source already spaced after 章 - must not become "第77 章 ..."
        self.assertEqual(
            fanqie._norm_title("第77章 沈梨初是裴聿的眼珠子"), "第77章 沈梨初是裴聿的眼珠子"
        )
        self.assertEqual(fanqie._norm_title("第108章"), "第108章")
        self.assertEqual(fanqie._norm_title("番外：执念生贪（3）"), "番外：执念生贪（3）")
        self.assertEqual(
            fanqie._norm_title("if线：梨梨在Daddy身边长大（1）"),
            "if线：梨梨在Daddy身边长大（1）",
        )

    def test_fetch_toc_uses_page_endpoint(self):
        session = _FakeFanqieSession(FANQIE_TOC_HTML)
        title, author, chapters = fanqie.fetch_toc(session, "7478055015341378585")
        self.assertEqual(len(chapters), 3)
        self.assertEqual(
            session.calls[0], "https://fanqienovel.com/page/7478055015341378585"
        )


class TestFanqieChapter(unittest.TestCase):
    def setUp(self):
        fanqie._archive.clear()

    def test_decodes_pua_font_and_splits_paragraphs(self):
        title, paras = fanqie.parse_chapter_html(FANQIE_READER_HTML)
        self.assertEqual(title, "第1章 重生")
        self.assertEqual(
            paras,
            [
                "裴聿一身深黑色的西装，面色却惨白着。",
                "才回国刚搬来这片别墅区。",
            ],
        )
        # map really loaded: no PUA survived
        for p in paras:
            self.assertFalse(any("\ue000" <= ch <= "\uf8ff" for ch in p))

    def test_unknown_pua_is_kept_not_crashed(self):
        html = FANQIE_READER_HTML.replace("\\ue4de", "\\uf010")
        fanqie._unknown_pua.clear()
        _, paras = fanqie.parse_chapter_html(html)
        self.assertIn("\uf010", paras[0])

    def test_paid_chapter_raises(self):
        html = FANQIE_READER_HTML.replace('"needPay":0', '"needPay":1')
        with self.assertRaises(RuntimeError):
            fanqie.parse_chapter_html(html)

    def test_fetch_chapter_reads_reader_endpoint(self):
        session = _FakeFanqieSession(FANQIE_READER_HTML)
        title, paras = fanqie.fetch_chapter(
            session, "https://fanqienovel.com/reader/100"
        )
        self.assertEqual(title, "第1章 重生")
        self.assertEqual(len(paras), 2)
        self.assertEqual(session.calls, ["https://fanqienovel.com/reader/100"])


FANQIE_ARCHIVE_META = {"files": [{"name": "book-full.txt"}]}

FANQIE_ARCHIVE_TXT = (
    "别惹他的乖乖小甜梨\n原名：娇娇青梅一红眼，野戾太子爷轻哄\n作者：七颗草莓\n\n"
    "第1章重生\n裴聿一身深黑色的西装。\n面色却惨白着。\n\n"
    "第2章“跟我回家好不好？”\n她问他愿不愿意回家。\n"
)

FANQIE_ARCHIVE_TITLES = ["第1章 重生", "第2章 “跟我回家好不好？”", "第3章 缺失"]


class _FakeFanqieRoutes:
    """GET keyed by url substring: (needle, text, json_payload)."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def get(self, url, timeout=20):
        self.calls.append(url)
        for needle, text, payload in self.routes:
            if needle in url:
                return _FakeResp(text=text, payload=payload)
        raise AssertionError(f"unexpected url {url}")


class TestFanqieArchive(unittest.TestCase):
    def setUp(self):
        self._old_min = fanqie.ARCHIVE_MIN_BYTES
        fanqie.ARCHIVE_MIN_BYTES = 10  # tiny fixtures

    def tearDown(self):
        fanqie.ARCHIVE_MIN_BYTES = self._old_min

    def test_split_matches_headers_across_title_spacing(self):
        secs = fanqie.split_archive_text(FANQIE_ARCHIVE_TXT, FANQIE_ARCHIVE_TITLES)
        self.assertEqual(secs["第1章 重生"], ["裴聿一身深黑色的西装。", "面色却惨白着。"])
        self.assertEqual(secs["第2章 “跟我回家好不好？”"], ["她问他愿不愿意回家。"])
        self.assertNotIn("第3章 缺失", secs)  # preamble must not leak into a body

    def test_fetch_prefers_archive_and_skips_reader(self):
        session = _FakeFanqieRoutes(
            [
                ("/page/", FANQIE_TOC_HTML, None),
                ("archive.org/metadata", "", FANQIE_ARCHIVE_META),
                ("archive.org/download", FANQIE_ARCHIVE_TXT, None),
            ]
        )
        _, _, chapters = fanqie.fetch_toc(session, "7478055015341378585")
        title, paras = fanqie.fetch_chapter(session, chapters[0]["url"])
        self.assertIsNone(title)  # crawl.py falls back to the TOC title
        self.assertEqual(paras, ["裴聿一身深黑色的西装。", "面色却惨白着。"])
        # archive hit -> the reader page was never requested
        self.assertFalse(any("/reader/" in u for u in session.calls))

    def test_reader_page_fallback_when_archive_misses(self):
        session = _FakeFanqieRoutes(
            [
                ("/page/", FANQIE_TOC_HTML, None),
                ("archive.org/metadata", "", FANQIE_ARCHIVE_META),
                ("archive.org/download", FANQIE_ARCHIVE_TXT, None),
                ("/reader/", FANQIE_READER_HTML, None),
            ]
        )
        fanqie.fetch_toc(session, "7478055015341378585")
        # ch3 has no archive body -> reader page path (PUA decode)
        title, paras = fanqie.fetch_chapter(session, "https://fanqienovel.com/reader/300")
        self.assertEqual(title, "第1章 重生")
        self.assertEqual(paras[0], "裴聿一身深黑色的西装，面色却惨白着。")

    def test_reader_truncation_warns_but_returns(self):
        html = FANQIE_READER_HTML.replace(
            '"content"', '"chapterWordNumber":9000,"content"'
        )
        title, paras = fanqie.parse_chapter_html(html)
        self.assertEqual(len(paras), 2)  # kept; a warning is printed


DEQIXSS_BOOK_HTML = """
<html><body>
<h1 class="booktitle">重燃青葱时代</h1>
<meta property="og:novel:author" content="蜜汁姬" />
<div id="list-chapterAll">
  <a href="/books/47/26245.html">第1章 青梅的一巴掌</a>
  <a href="https://www.deqixss.com/books/47/26246.html">第2章 算你聪明</a>
  <a href="/books/47/26245.html">第1章 青梅的一巴掌</a>
</div>
<div id="booklist"><a href="/books/47/99999.html">首页推荐</a></div>
</body></html>
"""

DEQIXSS_CHAPTER = (
    "第1章 青梅的一巴掌<br /><br />"
    "　　「李珞！你这也太过分了！」<br /><br />"
    "　　【记住全网最快小说站101??????.??????】<br /><br />"
    "　　最⊥新⊥小⊥说⊥在⊥首⊥发！<br /><br />"
    "　　他怎幺也想不到，要幺就走。<br /><br />"
    "　　名著和著名作家，擡头看了看。<br /><br />本章完"
)


class TestDeqixssToc(unittest.TestCase):
    def test_reads_only_the_catalog_and_dedupes_by_cid(self):
        title, author, chapters = deqixss.parse_toc(DEQIXSS_BOOK_HTML, "47")
        self.assertEqual(title, "重燃青葱时代")
        self.assertEqual(author, "蜜汁姬")
        # the "latest chapters" block and the recommendation list are not the TOC
        self.assertEqual(len(chapters), 2)
        self.assertEqual([c["ordernum"] for c in chapters], ["1", "2"])
        self.assertEqual(chapters[1]["url"], "https://www.deqixss.com/books/47/26246.html")

    def test_missing_catalog_raises(self):
        with self.assertRaises(RuntimeError):
            deqixss.parse_toc("<html><body>nothing</body></html>", "47")


class TestDeqixssChapter(unittest.TestCase):
    def test_drops_ads_and_undoes_the_mirror_substitutions(self):
        title, paras = deqixss.parse_chapter(DEQIXSS_CHAPTER)
        self.assertEqual(title, "第1章 青梅的一巴掌")
        self.assertEqual(
            paras,
            [
                "「李珞！你这也太过分了！」",
                "他怎么也想不到，要么就走。",
                "名著和著名作家，抬头看了看。",
            ],
        )

    def test_body_stops_at_the_first_chapter_end_marker(self):
        fragment = "第2章 算你聪明<br /><br />　　正文一。<br /><br />本章完<br /><br />第3章 记忆宫殿<br /><br />　　正文二。"
        title, paras = deqixss.parse_chapter(fragment)
        self.assertEqual(title, "第2章 算你聪明")
        self.assertEqual(paras, ["正文一。"])

    def test_empty_body_raises(self):
        with self.assertRaises(RuntimeError):
            deqixss.parse_chapter("第1章 只有标题<br /><br />本章完")

    def test_normalize_keeps_real_zhu_words(self):
        self.assertEqual(
            deqixss.normalize_text("名著 著作 显著 著称；合著他"),
            "名著 著作 显著 著称；合着他",
        )

    def test_fetch_chapter_reads_aid_and_cid_from_the_url(self):
        calls = []

        class _S(deqixss.Session):
            def chapter(self, aid, cid):
                calls.append((aid, cid))
                return "第5章 标题<br /><br />　　正文。<br /><br />本章完"

        title, paras = deqixss.fetch_chapter(
            _S(), "https://www.deqixss.com/books/47/26249.html"
        )
        self.assertEqual(calls, [("47", "26249")])
        self.assertEqual(title, "第5章 标题")
        self.assertEqual(paras, ["正文。"])


if __name__ == "__main__":
    unittest.main()
