# -*- coding: utf-8 -*-
"""
用标准答案评测识别准确率。

为什么需要它：
    "看着挺准" 不是结论。有 ground_truth 才能说清哪个字段错、错在哪、拍照版差多少。

用法：
    python eval.py                 # 评测 samples2
    python eval.py --dir 某目录     # 目录下需有 ground_truth.json
    python eval.py --no-cache      # 忽略缓存重跑
"""
import argparse
import json
import os
import re
import sys

import core

FIELDS = ['invoice_no', 'date', 'buyer_tax_id', 'seller_tax_id',
          'buyer', 'seller', 'amount', 'tax', 'total']


def norm(s):
    if s is None:
        return None
    return re.sub(r'[\s　]', '', str(s)).upper()


def sim(a, b):
    """简易相似度：LCS/较长串长度，用来容忍称谓差异（如"有限公司"全称）"""
    a, b = norm(a), norm(b)
    if not a or not b:
        return 0.0
    if a in b or b in a:
        return 1.0
    la, lb = len(a), len(b)
    dp = [[0] * (lb + 1) for _ in range(la + 1)]
    for i in range(1, la + 1):
        for j in range(1, lb + 1):
            dp[i][j] = dp[i - 1][j - 1] + 1 if a[i - 1] == b[j - 1] else max(dp[i - 1][j], dp[i][j - 1])
    return dp[la][lb] / max(la, lb)


def cmp_field(f, got, want):
    """返回 (是否通过, 说明)"""
    if want is None:
        if got in (None, '', 'null'):
            return True, '—'
        return True, f'标答为空，读出{got!r}（不计数）'
    if f in ('amount', 'tax', 'total'):
        g, w = core.num(got), core.num(want)
        if g is None:
            return False, '未读出'
        return (abs(g - w) <= 0.02), f'{g} vs {w}'
    if f == 'date':
        g = core.norm_date(got)
        return (g == want), f'{g} vs {want}'
    if f == 'invoice_no':
        return (norm(got) == norm(want)), f'{got} vs {want}'
    if f in ('tax_id', 'buyer_tax_id', 'seller_tax_id'):
        return (norm(got) == norm(want)), f'{got} vs {want}'
    s = sim(got, want)
    return (s >= 0.8), f'相似度{s:.2f}'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--dir', default=os.path.join(core.HERE, 'samples2'))
    ap.add_argument('--no-cache', action='store_true')
    args = ap.parse_args()
    if args.no_cache:
        core.CACHE_ON = False

    gt_path = os.path.join(args.dir, 'ground_truth.json')
    if not os.path.exists(gt_path):
        sys.exit(f'缺少标准答案：{gt_path}')
    with open(gt_path, encoding='utf-8') as fh:
        truths = json.load(fh)

    client = core.make_client()
    tally = {f: [0, 0] for f in FIELDS}       # [命中, 计入]
    per_file = []
    seen = {}                                  # 跨文件判重用

    print(f'评测目录 {args.dir}    共 {len(truths)} 份\n')
    for t in truths:
        fn = t['file']
        p = os.path.join(args.dir, fn)
        if not os.path.exists(p):
            print(f'  跳过（文件缺失）{fn}')
            continue
        data = open(p, 'rb').read()
        try:
            rec = core.extract_bytes(data, client, core.hash_key(data))
            issues = core.validate(rec, seen, fn)      # 同时看校验层兜不兜得住
        except Exception as e:
            print(f'  [识别失败] {fn}：{e}')
            per_file.append((fn, 0, len(FIELDS), True))
            continue

        hits, total = 0, 0
        details = []
        for f in FIELDS:
            ok, why = cmp_field(f, rec.get(f), t.get(f))
            counted = t.get(f) is not None
            if counted:
                total += 1
                tally[f][1] += 1
                if ok:
                    hits += 1
                    tally[f][0] += 1
            if not ok:
                details.append(f'{core.CN.get(f, f)} ✗ {why}')

        flagged = bool(issues)
        per_file.append((fn, hits, total, flagged))
        mark = '✓' if hits == total else '✗'
        tag = '已标记' if flagged else '静默通过'
        print(f'{mark} {fn}   {hits}/{total}   [{tag}]')
        for d in details:
            print(f'     {d}')
        if flagged:
            print('     ↳ 校验层：' + '；'.join(issues))

    print('\n' + '═' * 62)
    print(f'{"字段":<10}{"命中":>6}{"计入":>6}{"准确率":>10}')
    print('─' * 62)
    tot_h = tot_n = 0
    for f in FIELDS:
        h, n = tally[f]
        tot_h += h
        tot_n += n
        rate = f'{h / n * 100:.0f}%' if n else '—'
        print(f'{core.CN.get(f, f):<10}{h:>6}{n:>6}{rate:>10}')
    print('─' * 62)
    rate = f'{tot_h / tot_n * 100:.1f}%' if tot_n else '—'
    print(f'{"合计":<10}{tot_h:>6}{tot_n:>6}{rate:>10}')

    perfect = sum(1 for r in per_file if r[1] == r[2])
    print(f'\n整张全对：{perfect} / {len(per_file)}')

    wrong = [r for r in per_file if r[1] != r[2]]
    caught = [r for r in wrong if r[3]]
    print(f'有抽取错误的：{len(wrong)} 张')
    if wrong:
        verdict = '全部兜住' if len(caught) == len(wrong) else f'漏了 {len(wrong) - len(caught)} 张'
        print(f'其中被校验层标记的：{len(caught)} 张（{verdict}）')
        for r in wrong:
            if not r[3]:
                print(f'  ⚠ 静默通过（最危险）：{r[0]}')
    print('═' * 62)


if __name__ == '__main__':
    main()
