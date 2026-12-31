# -*- coding: utf-8 -*-
"""
真实发票验证套件（切分准确率 + 字段准确率）

真实票据没有标准答案，所以分两步：
    1. draft  跑一遍，生成「标注.xlsx」（OCR 结果预填），你只改错的地方
    2. score  拿标注.xlsx 当标准答案，算切分与字段准确率

用法：
    python eval_real.py draft              # 扫 真实样本/，出标注.xlsx + 切分预览
    python eval_real.py draft --verify     # 二次校验，顺便标出低置信字段
    python eval_real.py score              # 只算已人工核对的那些行
    python eval_real.py score --trust-draft  # 不看核对状态直接算（仅供自查，结果会虚高）

为什么要「人工核对」这一步：
    把 OCR 结果直接当标准答案，等于自己给自己判卷，准确率永远是 100%。
    所以 score 默认只认「复核状态 = 已核对」的行，没核对就不出数字。
"""
import argparse
import json
import os
import re
import shutil
import sys
from datetime import datetime

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

import core

HERE = core.HERE
REAL = os.path.join(HERE, '真实样本')
PREVIEW = os.path.join(REAL, '切分预览')
SHEET = os.path.join(REAL, '标注.xlsx')
OCR = os.path.join(REAL, '识别原始结果.json')


def set_base(base):
    """切换样本目录（自检时用，避免污染真实样本目录）"""
    global REAL, PREVIEW, SHEET, OCR
    REAL = os.path.abspath(base)
    PREVIEW = os.path.join(REAL, '切分预览')
    SHEET = os.path.join(REAL, '标注.xlsx')
    OCR = os.path.join(REAL, '识别原始结果.json')

COLS = ['文件', '页', '标签', '序号'] + [core.CN[f] for f in core.FIELDS] + \
       ['复核状态', '备注']
FIELDS = core.FIELDS
CMP = ['invoice_no', 'date', 'buyer', 'seller', 'buyer_tax_id', 'seller_tax_id',
       'amount', 'tax', 'total', 'trip_count', 'trip_period', 'traveler',
       # 2026-12-06 补入：这三项一直会抽、会进表，却没参与判分，导致准确率偏乐观
       'title', 'item', 'total_cn']


# ---------------- draft ----------------
def draft(verify=False):
    os.makedirs(REAL, exist_ok=True)
    os.makedirs(PREVIEW, exist_ok=True)
    files = sorted(f for f in os.listdir(REAL)
                   if f.lower().endswith(core.EXTS) and os.path.isfile(os.path.join(REAL, f)))
    if not files:
        sys.exit(f'{REAL} 里没有图片或 PDF，先把发票放进去')

    client = core.make_client()
    rows, store, pageinfo = [], {}, []

    for fn in files:
        path = os.path.join(REAL, fn)
        data = open(path, 'rb').read()
        try:
            pages = core.page_images(data, fn)
        except Exception as e:
            print(f'  无法解析：{fn} → {str(e)[:100]}')
            pageinfo.append((fn, 1, 0, 0, 'PDF/图片解析失败'))
            continue

        for pno, (suffix, blob, mime) in enumerate(pages, 1):
            label = fn + suffix
            regions = core.split_regions(blob, mime)
            recs = core.process_page(blob, mime, label, client, {}, verify=verify)

            # 把每张切出来的小图存下来，方便肉眼确认切得对不对
            for i, (bbox, rb) in enumerate(regions, 1):
                if bbox is None:
                    continue
                name = f'{os.path.splitext(fn)[0]}{suffix or "_p1"}_r{i}.png'
                with open(os.path.join(PREVIEW, name), 'wb') as fh:
                    fh.write(rb)

            note = ''
            if len(regions) > 1 and len(recs) == 1:
                note = f'切了 {len(regions)} 块但验收不过，已回退整页'
            pageinfo.append((fn, pno, len(regions), len(recs), note))

            for k, rec in enumerate(recs, 1):
                row = {'文件': fn, '页': pno, '标签': rec.get('_file', label), '序号': k,
                       '复核状态': '待核对',
                       '备注': '；'.join(rec.get('_issues') or [])}
                for f in FIELDS:
                    row[core.CN[f]] = rec.get(f)
                rows.append(row)
                store[rec.get('_file', label)] = rec
            print(f'  {fn} 第{pno}页：切出 {len(regions)} 块 → 输出 {len(recs)} 条'
                  + (f'（{note}）' if note else ''))

    write_sheet(rows, pageinfo)
    with open(OCR, 'w', encoding='utf-8') as fh:
        json.dump(store, fh, ensure_ascii=False, indent=1)

    print(f'\n已生成：{SHEET}')
    print(f'切分预览：{PREVIEW}（每张切出来的小图都存了，肉眼核一下切得对不对）')
    print(f'原始识别结果：{OCR}')
    print('\n下一步：在 标注.xlsx 里把识别错的格子改成正确答案，'
          '并把「复核状态」改成 已核对（只核算过的行）。')


def write_sheet(rows, pageinfo):
    wb = openpyxl.Workbook()
    head_fill = PatternFill('solid', fgColor='1F3A5F')
    head_font = Font(color='FFFFFF', bold=True, size=10)
    todo_fill = PatternFill('solid', fgColor='FFF6D6')

    ws = wb.active
    ws.title = '单据'
    ws.append(COLS)
    for row in rows:
        ws.append([row.get(c) for c in COLS])
    for c in range(1, len(COLS) + 1):
        cell = ws.cell(row=1, column=c)
        cell.fill, cell.font = head_fill, head_font
        cell.alignment = Alignment(horizontal='center', vertical='center')
    ws.freeze_panes = 'E2'
    width = [22, 6, 26, 6] + [18, 12, 24, 24, 20, 20, 12, 8, 11, 13] + [12, 40]
    for i, w in enumerate(width[:len(COLS)], start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    status_col = COLS.index('复核状态') + 1
    for r in range(2, ws.max_row + 1):
        ws.cell(row=r, column=status_col).fill = todo_fill

    ws2 = wb.create_sheet('切分')
    ws2.append(['文件', '页', '程序切出块数', '最终输出条数', '说明'])
    for p in pageinfo:
        ws2.append(list(p))
    for c in range(1, 6):
        cell = ws2.cell(row=1, column=c)
        cell.fill, cell.font = head_fill, head_font
    for i, w in enumerate([26, 6, 16, 16, 46], start=1):
        ws2.column_dimensions[get_column_letter(i)].width = w

    wb.save(SHEET)


# ---------------- score ----------------
def _squash(s):
    """去掉所有空白与全角空格，用于比对标题/项目这类文本。"""
    return re.sub(r'[\s\u3000]+', '', str(s or '')).strip()


def _eq(f, got, want):
    if want in (None, ''):
        return None                      # 人工留空 = 不计入
    if f in ('amount', 'tax', 'total', 'trip_count'):
        g, w = core.num(got), core.num(want)
        return g is not None and abs(g - w) <= 0.02
    if f == 'date':
        return core.norm_date(got) == core.norm_date(want)
    if f == 'trip_period':
        # 允许一端缺失，但不能缺两端
        a = str(got or '').replace(' ', '')
        b = str(want or '').replace(' ', '')
        return a == b
    if f == 'traveler':
        a = str(got or '').strip()
        b = str(want or '').strip()
        return bool(a) and (a in b or b in a)
    if f == 'total_cn':
        # 大写金额优先按「解析成数字」比，避免「圆/元」「整/正」这类写法差异被算成错
        try:
            g = core.cn_money_to_num(got)
            w = core.cn_money_to_num(want)
        except Exception:
            g = w = None
        if g is not None and w is not None:
            return abs(g - w) <= 0.02
        return _squash(got) == _squash(want)
    if f in ('title', 'item'):
        # 标题/项目名只比内容，不受空格与行内断行影响
        return _squash(got) == _squash(want)
    a = str(got or '').strip().upper()
    b = str(want or '').strip().upper()
    return a == b


def score(trust_draft=False, fresh=False):
    if not os.path.exists(SHEET):
        sys.exit(f'没有找到 {SHEET}，先跑 draft')
    wb = openpyxl.load_workbook(SHEET)
    ws = wb['单据']
    head = [c.value for c in ws[1]]
    idx = {h: i for i, h in enumerate(head)}

    mark_rows = [r for r in ws.iter_rows(min_row=2, values_only=True)
                 if str(r[idx['复核状态']] or '').strip() == '已核对']
    all_rows = [r for r in ws.iter_rows(min_row=2, values_only=True) if r[idx['标签']]]

    print(f'标注总行数：{len(all_rows)}　已人工核对：{len(mark_rows)}')
    if not mark_rows:
        if not trust_draft:
            print('\n⚠ 没有任何行被标为「已核对」，不能算准确率。')
            print('  请在 标注.xlsx 里核对后把「复核状态」改成 已核对。')
            print('  如果只是想自查（结果会虚高、不能对外说），加 --trust-draft')
            return
        print('\n⚠ --trust-draft：直接拿 OCR 结果当标准答案，准确率必然接近 100%，仅供自查。')
        mark_rows = all_rows

    # 取原始识别结果做对照
    if fresh:
        client = core.make_client()
        store = {}
        for fn in sorted({r[idx['文件']] for r in mark_rows}):
            path = os.path.join(REAL, fn)
            if not os.path.exists(path):
                continue
            data = open(path, 'rb').read()
            for suffix, blob, mime in core.page_images(data, fn):
                for rec in core.process_page(blob, mime, fn + suffix, client, {}):
                    store[rec.get('_file')] = rec
    else:
        if not os.path.exists(OCR):
            sys.exit(f'没有 {OCR}，先跑 draft 或加 --fresh')
        with open(OCR, encoding='utf-8') as fh:
            store = json.load(fh)

    tally = {f: [0, 0] for f in CMP}
    rows_ok = rows_n = 0
    misses = []

    for r in mark_rows:
        label = r[idx['标签']]
        rec = store.get(label, {})
        hit = tot = 0
        for f in CMP:
            want = r[idx[core.CN[f]]]
            res = _eq(f, rec.get(f), want)
            if res is None:
                continue
            tot += 1
            tally[f][1] += 1
            if res:
                hit += 1
                tally[f][0] += 1
            else:
                misses.append((label, core.CN[f], rec.get(f), want))
        if tot:
            rows_n += 1
            if hit == tot:
                rows_ok += 1

    print('\n' + '═' * 62)
    print(f'{"字段":<10}{"命中":>6}{"计入":>6}{"准确率":>10}')
    print('─' * 62)
    th = tn = 0
    for f in CMP:
        h, n = tally[f]
        th += h
        tn += n
        print(f'{core.CN[f]:<10}{h:>6}{n:>6}{(f"{h / n * 100:.0f}%" if n else "—"):>10}')
    print('─' * 62)
    print(f'{"合计":<10}{th:>6}{tn:>6}{(f"{th / tn * 100:.1f}%" if tn else "—"):>10}')
    print(f'\n整张全对：{rows_ok} / {rows_n}')

    # 切分维度：人工行数 vs 程序输出条数
    book = wb['切分']
    ph = [c.value for c in book[1]]
    pi = {h: i for i, h in enumerate(ph)}
    perfect = wrong = 0
    bad = []
    for r in book.iter_rows(min_row=2, values_only=True):
        if not r[pi['文件']]:
            continue
        fn, pg = r[pi['文件']], r[pi['页']]
        human = sum(1 for x in all_rows if x[idx['文件']] == fn and x[idx['页']] == pg)
        prog = r[pi['最终输出条数']] or 0
        if human == prog:
            perfect += 1
        else:
            wrong += 1
            bad.append((fn, pg, human, prog))
    total_pages = perfect + wrong
    if total_pages:
        print(f'切分张数正确：{perfect} / {total_pages} 页'
              f'（{perfect / total_pages * 100:.0f}%）')
        for fn, pg, h, p in bad:
            print(f'  ✗ {fn} 第{pg}页：人工 {h} 张，程序 {p} 条')
    print('═' * 62)

    if misses:
        print('\n错误明细（取前 40 条）：')
        for label, f, got, want in misses[:40]:
            print(f'  {label:<28} {f:<8} 机器={got}  人工={want}')


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    d = sub.add_parser('draft', help='生成标注底稿')
    d.add_argument('--verify', action='store_true')
    d.add_argument('--dir', default=None, help='样本目录，默认 真实样本/')
    s = sub.add_parser('score', help='算准确率')
    s.add_argument('--trust-draft', action='store_true')
    s.add_argument('--fresh', action='store_true', help='重新跑一遍识别，不用 draft 的缓存')
    s.add_argument('--dir', default=None, help='样本目录，默认 真实样本/')
    args = ap.parse_args()

    if args.dir:
        set_base(args.dir)

    if args.cmd == 'draft':
        draft(args.verify)
    else:
        score(args.trust_draft, args.fresh)


if __name__ == '__main__':
    main()
