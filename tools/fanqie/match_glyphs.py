# -*- coding: utf-8 -*-
"""Identify manhua.ttf icon glyphs (e900..e9c2) by matching bitmaps
against Windows CJK reference fonts."""
import os, glob, json
from PIL import Image, ImageFont, ImageDraw
import numpy as np
from fontTools.ttLib import TTFont, TTCollection

TEMP = os.environ['TEMP']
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
    a = np.array(box, dtype=np.float32)
    a = 1.0 - a / 255.0
    return a

def load_fonts():
    cands = []
    wins = r'C:\Windows\Fonts'
    for name in ['simsun.ttc', 'simhei.ttf', 'msyh.ttc', 'msyhbd.ttc',
                 'simkai.ttf', 'simfang.ttf', 'dengxian.ttc', 'msjh.ttc',
                 'mingliu.ttc', 'kaiti.exe']:
        p = os.path.join(wins, name)
        if os.path.exists(p):
            cands.append(p)
    return cands

def font_char_list(path):
    """chars in U+3400..U+9FFF (CJK) that the font has"""
    chars = set()
    try:
        if path.lower().endswith('.ttc'):
            fc = TTCollection(path, lazy=True)
            fonts = fc.fonts
        else:
            fonts = [TTFont(path, lazy=True)]
        for f in fonts:
            for cp in f.getBestCmap():
                if 0x3400 <= cp <= 0x9FFF or 0xF900 <= cp <= 0xFAFF:
                    chars.add(cp)
    except Exception as e:
        print('cmap fail', path, e)
    return sorted(chars)

def main():
    manhua = ImageFont.truetype(os.path.join(TEMP, 'manhua.ttf'), GLYPH_PX)
    targets = {}
    for cp in range(0xe900, 0xe9c3):
        a = render(chr(cp), manhua)
        if a is not None:
            targets[cp] = a
    print('target glyphs:', len(targets))

    ref_fonts = load_fonts()
    print('ref fonts:', [os.path.basename(p) for p in ref_fonts])

    results = {}
    for path in ref_fonts:
        try:
            pil_font = ImageFont.truetype(path, GLYPH_PX)
        except Exception as e:
            print('skip', path, e)
            continue
        chars = font_char_list(path)
        print(os.path.basename(path), 'chars:', len(chars))
        # render all candidates
        arrs = []
        keep = []
        for u in chars:
            a = render(chr(u), pil_font)
            if a is not None:
                arrs.append(a)
                keep.append(u)
        if not arrs:
            continue
        M = np.stack(arrs)  # (K,32,32)
        Mf = M.reshape(len(keep), -1)
        Msum = Mf.sum(axis=1)
        for cp, tgt in targets.items():
            t = tgt.reshape(-1)
            inter = np.minimum(Mf, t).sum(axis=1)
            union = Msum + t.sum() - inter
            iou = inter / np.maximum(union, 1e-6)
            k = int(iou.argmax())
            score = float(iou[k])
            # second best among DIFFERENT char
            best_u = keep[k]
            iou2 = iou.copy()
            iou2[k] = -1
            k2 = int(iou2.argmax())
            score2 = float(iou2[k2])
            prev = results.get(cp)
            if prev is None or score > prev[0]:
                results[cp] = (score, chr(best_u), os.path.basename(path), score2, chr(keep[k2]))

    out = {}
    for cp in sorted(results):
        score, ch, f, score2, ch2 = results[cp]
        out[hex(cp)] = {'char': ch, 'score': round(score, 3), 'font': f,
                        'runner_up': ch2, 'score2': round(score2, 3),
                        'margin': round(score - score2, 3)}
        print(f'{cp:04X} -> {ch}  {score:.3f}  ({f})  alt:{ch2} {score2:.3f}')

    with open(os.path.join(TEMP, 'glyph_map_raw.json'), 'w', encoding='utf-8') as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1)
    print('saved glyph_map_raw.json')

if __name__ == '__main__':
    main()
