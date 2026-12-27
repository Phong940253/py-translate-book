"""An EPUB3 nav listed only in the manifest still gives a table of contents."""

import os
import tempfile
import unittest
import zipfile

from webui.reader_book import parse_book

_PAGE = "<html><body><h1>{0}</h1><p>Some text of {0}.</p></body></html>"
_OPF = """<package xmlns="http://www.idpf.org/2007/opf" version="3.0">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>T</dc:title></metadata>
<manifest>
<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
<item id="a" href="a.xhtml" media-type="application/xhtml+xml"/>
</manifest><spine><itemref idref="a"/></spine></package>"""
_NAV = """<html xmlns:epub="http://www.idpf.org/2007/ops"><body><nav epub:type="toc"><ol>
<li><a href="a.xhtml">From nav</a></li></ol></nav></body></html>"""


class TestNavOutsideSpine(unittest.TestCase):
    def test_the_toc_is_read(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "b.epub")
            with zipfile.ZipFile(path, "w") as zf:
                zf.writestr("META-INF/container.xml",
                            '<container><rootfiles><rootfile full-path="OPS/p.opf"/>'
                            "</rootfiles></container>")
                zf.writestr("OPS/p.opf", _OPF)
                zf.writestr("OPS/nav.xhtml", _NAV)
                zf.writestr("OPS/a.xhtml", _PAGE.format("One"))
            doc = parse_book(path)
        self.assertEqual(len(doc.chapters), 1)
        self.assertEqual(len(doc.toc), 1)


if __name__ == "__main__":
    unittest.main()
