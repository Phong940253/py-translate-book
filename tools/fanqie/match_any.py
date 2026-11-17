# -*- coding: utf-8 -*-
"""Match PUA glyphs of an arbitrary font against Windows CJK fonts.
usage: match_any.py <font.ttf> <start_cp_hex> <end_cp_hex> <out_json>"""
import os, sys, json
from PIL import Image, ImageFont, ImageDraw
import numpy as np
from fontTools.ttLib import TTFont, TTCollection

GLYPH_PX = 40
NORM = 32

def render(ch, font):
    img = Image.new('L', (GLYPH_PX + 16, GLYPH_PX + 16), 255)
    d = ImageDraw.Draw(img)
    d.text((8, 4), ch, font=font, fill=0)
    arr = np.array(img)
    mask = arr < 200
    if not mask.any():
        return None
    ys, xs = np.where(mask)
    box = img.crop((xs.min(), ys.min(), xs.max() + 1, ys.max() + 1))
    box = box.resize((NORM, NORM), Image.LANCZOS)
    a = 1.0 - np.array(box, dtype=np.float32) / 255.0
    return a

def font_char_list(path):
    chars = set()
    try:
        if path.lower().endswith('.ttc'):
            fonts = TTCollection(path, lazy=True).fonts
        else:
            fonts = [TTFont(path, lazy=True)]
        for f in fonts:
            for cp in f.getBestCmap():
                if (0x3400 <= cp <= 0x9FFF or 0xF900 <= cp <= 0xFAFF
                        or 0x20 <= cp <= 0x7E or 0xFF01 <= cp <= 0xFF5E):
                    chars.add(cp)
    except Exception as e:
        print('cmap fail', path, e)
    return sorted(chars)

def main():
    font_path, start, end, out_path = sys.argv[1], int(sys.argv[2], 16), int(sys.argv[3], 16), sys.argv[4]
    tgt_font = ImageFont.truetype(font_path, GLYPH_PX)
    targets = {}
    for cp in range(start, end + 1):
        a = render(chr(cp), tgt_font)
        if a is not None:
            targets[cp] = a
    print('targets:', len(targets))

    wins = r'C:\Windows\Fonts'
    if len(sys.argv) > 5:
        ref_fonts = [sys.argv[5]]
    else:
        ref_fonts = [os.path.join(wins, n) for n in
                     ['simsun.ttc', 'simhei.ttf', 'msyh.ttc', 'msyhbd.ttc', 'simkai.ttf', 'simfang.ttf']
                     if os.path.exists(os.path.join(wins, n))]

    results = {}
    for path in ref_fonts:
        try:
            pil_font = ImageFont.truetype(path, GLYPH_PX)
        except Exception as e:
            print('skip', path, e); continue
        chars = font_char_list(path)
        print(os.path.basename(path), 'chars:', len(chars))
        arrs, keep = [], []
        for u in chars:
            a = render(chr(u), pil_font)
            if a is not None:
                arrs.append(a); keep.append(u)
        if not arrs:
            continue
        Mf = np.stack(arrs).reshape(len(keep), -1)
        Msum = Mf.sum(axis=1)
        for cp, tgt in targets.items():
            t = tgt.reshape(-1)
            inter = np.minimum(Mf, t).sum(axis=1)
            union = Msum + t.sum() - inter
            iou = inter / np.maximum(union, 1e-6)
            k = int(iou.argmax()); score = float(iou[k])
            iou2 = iou.copy(); iou2[k] = -1
            k2 = int(iou2.argmax())
            prev = results.get(cp)
            if prev is None or score > prev[0]:
                results[cp] = (score, chr(keep[k]), os.path.basename(path),
                               float(iou2[k2]), chr(keep[k2]))

    out = {}
    lows = []
    for cp in sorted(results):
        score, ch, f, score2, ch2 = results[cp]
        out[hex(cp)] = {'char': ch, 'score': round(score, 3), 'font': f,
                        'runner_up': ch2, 'score2': round(score2, 3)}
        if score < 0.62:
            lows.append((hex(cp), ch, round(score, 3), ch2, round(score2, 3)))
    with open(out_path, 'w', encoding='utf-8') as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1)
    print('saved', out_path, '| low-confidence:', len(lows), '/', len(out))
    for row in lows:
        print('  LOW', row)

if __name__ == '__main__':
    main()
