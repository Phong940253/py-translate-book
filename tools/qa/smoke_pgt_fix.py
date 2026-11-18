"""End-to-end smoke: mangled 'p>' output -> normalize -> bs4 merge.

Shows the corruption without the fix and its absence with the fix.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
# The domain package now lives in src/ — make it importable when this script is
# run directly (`python tools/qa/x.py`), matching docs/refactor-plan.md.
import os as _os
import sys as _sys

_root = _os.path.dirname(_os.path.abspath(__file__))
while not _os.path.isfile(_os.path.join(_root, "pyproject.toml")):
    _parent = _os.path.dirname(_root)
    if _parent == _root:
        break
    _root = _parent
for _path in (_root, _os.path.join(_root, "src")):
    if _path not in _sys.path:
        _sys.path.insert(0, _path)


from pytb.translator import Translator
from pytb.epub_utils import _merge_translated_document

ORIG = '<html><body><p>“你好。”</p><p>第二段。</p></body></html>'
# ebooklib wraps the assembled chapter in a full document before save_epub
# hands it to _merge_translated_document, so mirror that here.
MANGLED = '<html><head><title>t</title></head><body><p>“Chào.”p><p>Đoạn hai.</p></body></html>'


def main() -> None:
    bad = _merge_translated_document(ORIG, MANGLED)
    if isinstance(bad, bytes):
        bad = bad.decode("utf-8")
    print("UNFIXED p&gt;:", "p&gt;" in bad, "| </p> count:", bad.count("</p>"))

    fixed_in = Translator._normalize_model_output(MANGLED, ORIG)
    good = _merge_translated_document(ORIG, fixed_in)
    if isinstance(good, bytes):
        good = good.decode("utf-8")
    print("FIXED   p&gt;:", "p&gt;" in good)
    print("FIXED   balanced:", good.count("<p>") == good.count("</p>"))
    start = good.find("<body")
    print("FIXED   body:", good[start:good.find("</body>") + 7])


if __name__ == "__main__":
    main()
