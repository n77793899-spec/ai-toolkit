# -*- coding: utf-8 -*-
"""
单据批量识别录入 —— 命令行版

用法：
    python recognize.py                        # 处理 ./samples
    python recognize.py --dir 某文件夹
    python recognize.py --verify               # 二次采样，抓不一致（调用次数翻倍）
    python recognize.py --no-split             # 关闭一页多票自动切分
    python recognize.py --workers 8            # 并发数，默认 4
    python recognize.py --no-cache             # 忽略缓存重新识别

网页版见 app.py；放文件夹自动跑见 watch.py。
"""
import argparse
import os
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

import core


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--dir', default=os.path.join(core.HERE, 'samples'))
    ap.add_argument('--no-cache', action='store_true')
    ap.add_argument('--verify', action='store_true',
                    help='二次采样一致性校验（每页调用 2 次）')
    ap.add_argument('--no-split', action='store_true',
                    help='关闭一页多票自动切分')
    ap.add_argument('--workers', type=int, default=4, help='并发数，默认 4')
    args = ap.parse_args()

    if args.no_cache:
        core.CACHE_ON = False
    if not os.path.isdir(args.dir):
        sys.exit(f'目录不存在：{args.dir}')

    files = sorted(f for f in os.listdir(args.dir) if f.lower().endswith(core.EXTS))
    if not files:
        sys.exit(f'{args.dir} 里没有可处理的文件')

    client = core.make_client()
    split = not args.no_split

    # 1) 先拆页：图片 1 页，PDF 每页 1 张
    tasks, broken = [], []
    for fn in files:
        p = os.path.join(args.dir, fn)
        notes = []
        try:
            pages = core.page_images(open(p, 'rb').read(), fn, notes)
        except Exception as e:
            broken.append((fn, str(e)[:120]))
            continue
        for n in notes:                      # 自动转正等预处理动作，让用户知道
            print(f'  {n}')
        if len(pages) > 1:
            print(f'  {fn}：拆成 {len(pages)} 页')
        for suffix, blob, mime in pages:
            tasks.append((len(tasks), fn + suffix, blob, mime))

    print(f'共 {len(files)} 个文件 / {len(tasks)} 页，并发 {args.workers}'
          f'{"，二次校验" if args.verify else ""}{"" if split else "，已关闭自动切分"}\n')

    # 2) 并发抽取（切分也在这一步完成）
    def work(item):
        idx, label, blob, mime = item
        try:
            return idx, core.extract_page(blob, mime, label, client, args.verify, split), None
        except Exception as e:
            return idx, [], f'{type(e).__name__}: {str(e)[:100]}'

    results, done = {}, 0
    if tasks:
        with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
            futs = [pool.submit(work, t) for t in tasks]
            for fu in as_completed(futs):
                idx, recs, err = fu.result()
                results[idx] = (recs, err)
                done += 1
                label = tasks[idx][1]
                mark = '切分' if len(recs) > 1 else '完成'
                print(f'  [{done}/{len(tasks)}] {label} {mark}（{len(recs)} 条）')

    # 3) 按顺序校验（票号判重依赖顺序）
    rows, seen = [], {}
    for fn, why in broken:
        rows.append({'_file': fn, '_issues': [f'无法解析：{why}']})
    for idx in sorted(results):
        recs, err = results[idx]
        if err:
            rows.append({'_file': tasks[idx][1], '_issues': [f'识别失败：{err}']})
            continue
        rows.extend(core.finalize_page(recs, seen))

    # 结果统一落「输出/」，别再堆在项目根目录（自动模式也写这里）
    outdir = os.path.join(core.HERE, '输出')
    os.makedirs(outdir, exist_ok=True)
    out = os.path.join(outdir, f'识别结果_{datetime.now():%Y%m%d_%H%M%S}.xlsx')
    core.cross_check(rows)               # 行程单 ↔ 发票 金额核对（整批一起比）
    with open(out, 'wb') as fh:
        fh.write(core.build_xlsx(rows))

    bad = sum(1 for r in rows if r['_issues'])
    inv = [r for r in rows if r.get('_dtype') != 'trip']
    trp = [r for r in rows if r.get('_dtype') == 'trip']
    print('\n' + '─' * 46)
    print(f'通过 {len(rows) - bad} / 异常 {bad} / 共 {len(rows)}'
          f'（发票 {len(inv)}、行程单 {len(trp)}）')
    print(f'发票价税合计：{sum(core.num(r.get("total")) or 0 for r in inv):,.2f} 元')
    if trp:
        print(f'行程单合计：  {sum(core.num(r.get("total")) or 0 for r in trp):,.2f} 元'
              f'（可能与上面是同一笔支出，别相加）')
    for r in rows:
        if r['_issues']:
            print(f"  · {r['_file']}：{'；'.join(r['_issues'])}")
    print(f'已生成：{out}')


if __name__ == '__main__':
    main()
