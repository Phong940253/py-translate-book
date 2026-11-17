# -*- coding: utf-8 -*-
"""Apply manual + advance-based corrections to the fanqie glyph map."""
import os, json, unicodedata

TEMP = os.environ['TEMP']
raw = json.load(open(os.path.join(TEMP, 'fq_glyph_map.json'), encoding='utf-8'))

overrides = {
    '0xe4de': '一',   # contexts all 一; daily-novel confirms regular 一 in source
    '0xe473': '白',   # 惨白/白骨/瓷白/泛白/明白 (5 contexts) - not 甶
    '0xe475': '日',   # 照顾日常 - not 曰
    '0xe48a': '国',   # 才回国刚搬来 - not 囯
    '0xe45f': 'I',    # adv 287 = noto I 293 - 6 (pipe would be 264)
    '0xe539': 'm',    # adv 919 = noto m 926 - 7 (ｍ would be 994)
}

fixed = {}
changed = []
for k, v in raw.items():
    c = v['char']
    if k in overrides:
        new = overrides[k]
    else:
        n = unicodedata.normalize('NFKC', c)
        # fullwidth ascii picked by tie-break, but font advance proves halfwidth
        if len(c) == 1 and n != c and len(n) == 1 and n.isascii() and n.isalnum():
            new = n
        else:
            new = c
    if new != c:
        changed.append((k, c, new))
    d = dict(v)
    d['char'] = new
    fixed[k] = d

out = os.path.join(TEMP, 'fq_glyph_map_fixed.json')
json.dump(fixed, open(out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
print('fixed map saved:', out, '| entries:', len(fixed), '| changed:', len(changed))
for k, c, n in changed:
    print('  %s: %s -> %s' % (k, c, n))
