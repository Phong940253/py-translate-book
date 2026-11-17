# -*- coding: utf-8 -*-
"""Decode daily-novel.net chapter HTML: replace <i class=icon-NN> with real chars."""
import os, re, json, sys, html as htmllib

TEMP = os.environ['TEMP']

def load_map():
    with open(os.path.join(TEMP, 'glyph_map_raw.json'), encoding='utf-8') as f:
        raw = json.load(f)
    # manual overrides from contact-sheet eyeball reading
    overrides = {0xe905: '根', 0xe914: '虐', 0xe93d: '臀'}
    m = {}
    for k, v in raw.items():
        cp = int(k, 16)
        m[cp] = overrides.get(cp, v['char'])
    return m

def icon_cp(classname):
    # icon-NN -> codepoint 0xe8ff + NN
    n = int(classname.split('-', 1)[1])
    return 0xe8ff + n

def decode_html(path, cmap):
    with open(path, encoding='utf-8', errors='replace') as f:
        t = f.read()
    # isolate chapter-content div
    i = t.find('id=chapter-content')
    if i < 0:
        i = t.find('id="chapter-content"')
    seg = t[i:] if i >= 0 else t
    # paragraphs are UNCLOSED (<p data-pid=N> ... next <p data-pid=)
    raw = re.split(r'<p data-pid=\d+>', seg)[1:]
    paras = []
    for chunk in raw:
        # cut at the end of the content div (last paragraph)
        end = chunk.find('</div>')
        if end >= 0:
            chunk = chunk[:end]
        paras.append(chunk)
    out_paras = []
    n_icons = 0
    for p in paras:
        # remove comment bubbles (buttons/svg) first
        p = re.sub(r'<button[\s\S]*?</button>', '', p)
        # replace icon placeholders
        def repl(m):
            nonlocal n_icons
            n_icons += 1
            cp = icon_cp(m.group(1))
            return cmap.get(cp, f'[?{hex(cp)}]')
        p = re.sub(r'<i class=(icon-\d+)></i>', repl, p)
        # strip any remaining tags
        p = re.sub(r'<[^>]+>', '', p)
        p = htmllib.unescape(p)
        p = p.replace('\xa0', ' ').strip()
        if p:
            out_paras.append(p)
    return out_paras, n_icons

def main():
    cmap = load_map()
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(TEMP, 'dn2.html')
    paras, n = decode_html(path, cmap)
    print(f'== {os.path.basename(path)}: {len(paras)} paragraphs, {n} icons replaced ==')
    for p in paras:
        print(p)

if __name__ == '__main__':
    main()
