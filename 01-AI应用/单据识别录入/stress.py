# -*- coding: utf-8 -*-
"""
劣化压力测试：把合成票做成真实世界会遇到的糟糕画质，看识别在哪一步崩。

为什么做这个：
    合成票是"理想件"，识别率好看但说明不了真实可用性。真实票据常见的是
    拍歪了、失焦、微信压缩过、光线不足、分辨率低。与其等真票，不如先把
    已知的劣化维度一个个测过去，得出「什么质量还能用」的边界。

用法：
    python stress.py gen     生成 samples_stress/
    python stress.py run     跑评测，按劣化类型分组出准确率

说明：这测的是「抗劣化能力」，不等于真票准确率——版式没见过就是没见过，
再干净的劣化样本也替代不了真实票据。
"""
import argparse
import json
import os
import sys

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter

import core
import eval as ev

HERE = core.HERE
SRC = os.path.join(HERE, 'samples2')
OUT = os.path.join(HERE, 'samples_stress')
GT_SRC = os.path.join(SRC, 'ground_truth.json')
GT_OUT = os.path.join(OUT, 'ground_truth.json')

# 只用 4 种代表性版式，控制调用次数
BASES = ['01_专票_多云明细.png', '02_电子发票_住宿.png',
         '03_普通发票_办公用品.png', '04_出租车票.png']


def shadow(im, strength=0.55):
    """左侧偏暗的阴影，模拟侧光拍照"""
    a = np.asarray(im.convert('RGB')).astype(np.float32)
    h, w, _ = a.shape
    grad = np.linspace(1.0, strength, w, dtype=np.float32)[None, :, None]
    a = a * (0.55 + 0.45 * grad) + 25.0 * (1.0 - grad)
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))


def make_variants(path):
    """返回 [(变体名, PIL.Image 或保存参数)]"""
    im = Image.open(path).convert('RGB')
    out = []
    out.append(('rot3', im.rotate(3, resample=Image.BICUBIC, expand=True, fillcolor='white')))
    out.append(('blur1.2', im.filter(ImageFilter.GaussianBlur(1.2))))
    out.append(('jpeg35', im))                      # 保存时压到 q35
    out.append(('dim_shadow', shadow(ImageEnhance.Brightness(im).enhance(0.82))))
    w, h = im.size
    k = 800.0 / max(w, h)
    out.append(('small800', im.resize((int(w * k), int(h * k)), Image.LANCZOS)))
    return out


def gen():
    os.makedirs(OUT, exist_ok=True)
    with open(GT_SRC, encoding='utf-8') as fh:
        base = {t['file']: t for t in json.load(fh)}

    records = []
    for fn in BASES:
        src = os.path.join(SRC, fn)
        if not os.path.exists(src) or fn not in base:
            print(f'  跳过（缺文件或标准答案）：{fn}')
            continue
        stem = os.path.splitext(fn)[0]
        for name, im in make_variants(src):
            new = f'{stem}__{name}.png' if name != 'jpeg35' else f'{stem}__{name}.jpg'
            dst = os.path.join(OUT, new)
            if name == 'jpeg35':
                im.save(dst, 'jpeg', quality=35)
            else:
                im.save(dst, 'png')
            t = dict(base[fn])
            t['file'] = new
            records.append(t)
            print(f'  {new:<40} {im.size}')

    with open(GT_OUT, 'w', encoding='utf-8') as fh:
        json.dump(records, fh, ensure_ascii=False, indent=1)
    print(f'\n共 {len(records)} 个劣化样本 → {OUT}')


def variant_of(fn):
    return fn.split('__')[-1].rsplit('.', 1)[0]


def run(no_cache=False):
    if not os.path.exists(GT_OUT):
        sys.exit('先跑 python stress.py gen')
    if no_cache:
        core.CACHE_ON = False
    with open(GT_OUT, encoding='utf-8') as fh:
        truths = json.load(fh)

    client = core.make_client()
    groups = {}
    wrong_n = caught_n = 0
    silent = []
    print(f'评测 {len(truths)} 个劣化样本\n')

    for t in truths:
        fn = t['file']
        data = open(os.path.join(OUT, fn), 'rb').read()
        mime = 'image/jpeg' if fn.lower().endswith('.jpg') else 'image/png'
        try:
            rec = core.extract_bytes(data, client, core.hash_key(data), mime)
            issues = core.validate(rec, {}, fn)     # 每个样本独立判重，避免跨变体误报
        except Exception as e:
            print(f'  [失败] {fn}: {e}')
            continue

        v = variant_of(fn)
        g = groups.setdefault(v, {'n': 0, 'perfect': 0, 'tally': {f: [0, 0] for f in ev.FIELDS}})
        hits = tot = 0
        for f in ev.FIELDS:
            ok, _why = ev.cmp_field(f, rec.get(f), t.get(f))
            if t.get(f) is None:
                continue
            tot += 1
            g['tally'][f][1] += 1
            if ok:
                hits += 1
                g['tally'][f][0] += 1
        g['n'] += 1
        if tot and hits == tot:
            g['perfect'] += 1

        # 兜底率：抽取有错时，校验层有没有把这个样本标出来
        if tot and hits < tot:
            wrong_n += 1
            if issues:
                caught_n += 1
            else:
                silent.append(fn)

        flag = '' if not issues else '  [已标记]'
        print(f'  {fn:<42} {hits}/{tot}{flag}')

    # 汇总
    print('\n' + '═' * 78)
    fields = ['invoice_no', 'date', 'amount', 'total', 'buyer_tax_id']
    head = '变体'.ljust(12) + ''.join(core.CN[f].rjust(10) for f in fields) + '整张全对'.rjust(12)
    print(head)
    print('─' * 78)
    order = ['（原图）'] + sorted(groups.keys())
    rows = []
    for v in sorted(groups):
        g = groups[v]
        cells = []
        for f in fields:
            h, n = g['tally'][f]
            cells.append(f'{h}/{n}' if n else '—')
        rows.append((v, cells, f"{g['perfect']}/{g['n']}"))
        print(v.ljust(12) + ''.join(c.rjust(10) for c in cells) +
              f"{g['perfect']}/{g['n']}".rjust(12))
    print('═' * 78)
    if wrong_n:
        print(f'\n【兜底率】有字段错的样本 {wrong_n} 个，其中被校验层标记 {caught_n} 个'
              f'（{caught_n / wrong_n * 100:.0f}%）')
        if silent:
            print('  ⚠ 静默通过（没被标记，最危险）：')
            for s in silent:
                print(f'     {s}')
    else:
        print('\n【兜底率】本批没有抽取出错的样本')
    print('\n注：原图基线见 eval.py 的结果；本表只反映「同一版式下的劣化影响」。')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('cmd', choices=['gen', 'run'])
    ap.add_argument('--no-cache', action='store_true')
    args = ap.parse_args()
    if args.cmd == 'gen':
        gen()
    else:
        run(args.no_cache)


if __name__ == '__main__':
    main()
