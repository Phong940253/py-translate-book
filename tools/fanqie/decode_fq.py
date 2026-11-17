# -*- coding: utf-8 -*-
"""Decode fanqienovel reader HTML: replace PUA chars in content with real chars.
usage: decode_fq.py <reader.html> [map.json]"""
import os, re, json, sys, html as htmllib

TEMP = os.environ['TEMP']

def load_map(path=None):
    path = path or os.path.join(TEMP, 'fq_glyph_map.json')
    with open(path, encoding='utf-8') as f:
        raw = json.load(f)
    return {int(k, 16): v['char'] for k, v in raw.items()}

def unescape_json(s):
    s = re.sub(r'\\u([0-9a-fA-F]{4})', lambda m: chr(int(m.group(1), 16)), s)
    s = s.replace('\\n', '\n').replace('\\"', '"').replace("\\'", "'")
    return s

def decode_file(path, cmap):
    t = open(path, encoding='utf-8', errors='replace').read()
    m = re.search(r'"content":"((?:[^"\\]|\\.)*)"', t)
    if not m:
        return None, 0
    content = unescape_json(m.group(1))
    n_pua = 0
    out = []
    for ch in content:
        cp = ord(ch)
        if 0xE000 <= cp <= 0xF8FF:
            n_pua += 1
            out.append(cmap.get(cp, f'[?{hex(cp)}]'))
        else:
            out.append(ch)
    html = ''.join(out)
    # split into <p> paragraphs
    paras = re.findall(r'<p[^>]*>([\s\S]*?)</p>', html)
    if not paras:
        paras = [html]
    clean = []
    for p in paras:
        p = re.sub(r'<[^>]+>', '', p)
        p = htmllib.unescape(p).strip()
        if p:
            clean.append(p)
    return clean, n_pua

def main():
    path = sys.argv[1]
    cmap = load_map(sys.argv[2] if len(sys.argv) > 2 else None)
    paras, n = decode_file(path, cmap)
    if paras is None:
        print('no content field'); return
    print(f'== {os.path.basename(path)}: {len(paras)} paragraphs, {n} PUA replaced ==')
    for p in paras:
        print(p)

if __name__ == '__main__':
    main()
