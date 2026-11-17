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
from translator.global_rules import GlobalRulesManager

m = GlobalRulesManager(path=p)
m.load()
print("manager whitelist has Dao Dao:", "Dao Dao" in m.whitelist)
print("manager glossary size:", len(m.glossary))
print("canonical 迟笨笨:", m.canonical_name("迟笨笨"))
print("detect sentence:", m.detect_pinyin_names("Dao Dao nói đúng là sự thật đấy."))
print("fixes:", m.pinyin_fixes(["Dao Dao"]))
