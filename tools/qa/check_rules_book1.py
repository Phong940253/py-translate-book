# -*- coding: utf-8 -*-
import datetime
import json
import os
import sys

sys.path.insert(0, r"F:\learning\py-translate-book")
p = r"F:\learning\py-translate-book\重生第一天，我把校花带去了酒店.epub.translated.rules.json"
print("mtime:", datetime.datetime.fromtimestamp(os.stat(p).st_mtime))
data = json.load(open(p, encoding="utf-8"))
print("raw whitelist:", data.get("name_whitelist"))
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

from pytb.global_rules import GlobalRulesManager

m = GlobalRulesManager(path=p)
m.load()
print("manager whitelist has Dao Dao:", "Dao Dao" in m.whitelist)
print("manager glossary size:", len(m.glossary))
print("canonical 迟笨笨:", m.canonical_name("迟笨笨"))
print("detect sentence:", m.detect_pinyin_names("Dao Dao nói đúng là sự thật đấy."))
print("fixes:", m.pinyin_fixes(["Dao Dao"]))
