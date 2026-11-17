# -*- coding: utf-8 -*-
"""Annotated contexts for disputed fanqie PUA codepoints."""
import os, re, json

TEMP = os.environ['TEMP']
m = json.load(open(os.path.join(TEMP, 'fq_glyph_map.json'), encoding='utf-8'))
cmap = {int(k, 16): v['char'] for k, v in m.items()}

def get_content(path):
    t = open(path, encoding='utf-8', errors='replace').read()
    mm = re.search(r'"content":"((?:[^"\\]|\\.)*)"', t)
    if not mm:
        return ''
    return re.sub(r'\\u([0-9a-fA-F]{4})', lambda x: chr(int(x.group(1), 16)), mm.group(1))

def annotate(s):
    out = []
    for ch in s:
        cp = ord(ch)
        if 0xE000 <= cp <= 0xF8FF:
            mc = cmap.get(cp, '?')
            out.append('[%s=%s]' % (hex(cp), mc))
        else:
            out.append(ch)
    return ''.join(out)

for target in [0xe475, 0xe473, 0xe48a, 0xe546, 0xe45f, 0xe4de]:
    print('===== %s' % hex(target))
    for name in ['reader1.html', 'reader2.html']:
        s = get_content(os.path.join(TEMP, name))
        n = 0
        for i, ch in enumerate(s):
            if ord(ch) == target:
                n += 1
                if n <= 4:
                    print('  %s' % annotate(s[max(0, i - 14):i + 15]))
        if n:
            print('  total in %s: %d' % (name, n))
