# -*- coding: utf-8 -*-
"""Adjudicate disputed glyph mappings: contexts + big side-by-side renders + advance widths."""
import os, re, json
from PIL import Image, ImageFont, ImageDraw
from fontTools.ttLib import TTFont

TEMP = os.environ['TEMP']

def get_content(path):
    t = open(path, encoding='utf-8', errors='replace').read()
    m = re.search(r'"content":"((?:[^"\\]|\\.)*)"', t)
    if not m:
        return ''
    return re.sub(r'\\u([0-9a-fA-F]{4})', lambda x: chr(int(x.group(1), 16)), m.group(1))

contents = {n: get_content(os.path.join(TEMP, n)) for n in ['reader1.html', 'reader2.html']}

disputes = {
    0xe4de: ['－', '一'],
    0xe473: ['甶', '白'],
    0xe475: ['曰', '日'],
    0xe48a: ['囯', '国'],
    0xe546: ['稜', '棱'],
    0xe45f: ['|', 'I'],
}

# contexts
for cp, cands in disputes.items():
    ch = chr(cp)
    print(f'== {hex(cp)} candidates={cands}')
    for name, s in contents.items():
        idxs = [i for i in range(len(s)) if s[i] == ch]
        for i in idxs[:5]:
            ctx = s[max(0, i - 10):i + 11].replace('\n', ' ')
            print(f'   [{name}] ...{ctx}...')

# blank cps check
blank = [0xe3f6, 0xe3fe, 0xe3ff, 0xe419, 0xe45b, 0xe4b6, 0xe4d4, 0xe4d8, 0xe51a, 0xe51f]
for cp in blank:
    used = [n for n, s in contents.items() if chr(cp) in s]
    print(f'blank {hex(cp)} used_in={used}')

# advance widths of disputed + all latin cps in fanqie font
fq = TTFont(os.path.join(TEMP, 'fqfont.otf'))
cmap = fq.getBestCmap()
hmtx = fq['hmtx']
print('== advances (fanqie):')
for cp in list(disputes):
    g = cmap.get(cp)
    if g:
        print(f'  {hex(cp)} glyph={g} adv={hmtx[g][0]}')

# half/fullwidth check for all map latin/digit entries
m = json.load(open(os.path.join(TEMP, 'fq_glyph_map.json'), encoding='utf-8'))
import unicodedata
print('== latin/digit width check (map char vs font advance):')
for k, v in sorted(m.items(), key=lambda kv: int(kv[0], 16)):
    cp = int(k, 16)
    c = v['char']
    if len(c) == 1 and (c.isascii() and (c.isalnum() or c in '|')):
        g = cmap.get(cp)
        adv = hmtx[g][0] if g else None
        # fullwidth forms have adv ~1000, ascii ~ 250-750
        expect = 'FW' if unicodedata.east_asian_width(c) in ('F', 'W') else 'HW'
        actual = 'FW' if adv and adv >= 900 else 'HW'
        flag = '' if expect == actual else '  <<< MISMATCH'
        print(f'  {k}={c} adv={adv} expect={expect} actual={actual}{flag}')

# big side-by-side renders: fanqie glyph | cand1 | cand2 (from noto)
noto = ImageFont.truetype(os.path.join(TEMP, 'noto_sc.otf'), 64)
fqf = ImageFont.truetype(os.path.join(TEMP, 'fqfont.otf'), 64)
rows = [(cp, cands) for cp, cands in disputes.items()]
img = Image.new('RGB', (3 * 120 + 160, len(rows) * 90), 'white')
d = ImageDraw.Draw(img)
for r, (cp, cands) in enumerate(rows):
    y = r * 90
    d.text((10, y + 5), chr(cp), font=fqf, fill='black')
    d.text((10, y + 72), hex(cp), fill='red')
    for i, c in enumerate(cands):
        d.text((140 + i * 120, y + 5), c, font=noto, fill='blue')
        d.text((140 + i * 120, y + 72), c, fill='blue')
out = os.path.join(TEMP, 'dispute_compare.png')
img.save(out)
print('saved', out)
