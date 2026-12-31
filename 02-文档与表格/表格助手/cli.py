# -*- coding: utf-8 -*-
"""
表格批量助手 —— 命令行入口

用法示例：
    python cli.py clean  --input 杂乱.xlsx --out 干净.xlsx
    python cli.py merge  --dir 各部门月报 --out 汇总.xlsx
    python cli.py dedup  --input 汇总.xlsx --keys 订单号 --out 去重.xlsx
    python cli.py dups   --input 汇总.xlsx --keys 订单号
    python cli.py split  --input 汇总.xlsx --by 部门 --outdir 拆分结果
    python cli.py diff   --a 系统导出.xlsx --b 财务台账.xlsx --keys 订单号 --outdir 对账
"""
import argparse
import os
import sys

import core


def _load(path, sheet=0):
    df = core.read_table(path, sheet)
    if df.empty:
        print(f'  [提示] {os.path.basename(path)} 读出来是空的')
    return df


def _keys(s):
    return [x.strip() for x in (s or '').split(',') if x.strip()]


def cmd_clean(a):
    df = _load(a.input, a.sheet)
    ops = core.Operations()
    print(f'读入 {os.path.basename(a.input)}：{len(df)} 行 × {len(df.columns)} 列')
    df = core.strip_headers(df)
    df = core.tidy_values(df, ops)
    df = core.drop_header_rows(df, ops)
    df = core.drop_empty(df, ops)
    if a.numeric:
        df = core.convert_numeric(df, _keys(a.numeric) or None, ops)
    core.write_table(df, a.out, ops)
    print(ops)


def cmd_merge(a):
    if a.dir:
        files = sorted(os.path.join(a.dir, f) for f in os.listdir(a.dir)
                       if f.lower().endswith(core.SUPPORTED))
        if not files:
            raise SystemExit(f'{a.dir} 里没有可识别的表格文件')
    else:
        files = list(a.files)
    if not files:
        raise SystemExit('没有输入文件：用位置参数给文件，或 --dir 指定目录')

    frames, labels = [], []
    for p in files:
        try:
            frames.append(_load(p, a.sheet))
            labels.append(os.path.basename(p))
        except core.TableError as e:
            print(f'  [跳过] {e}')
    if not frames:
        raise SystemExit('没有一个文件读得出来')

    ops = core.Operations()
    out = core.merge_tables(frames, labels, add_source=not a.no_source, ops=ops)
    core.write_table(out, a.out, ops)
    print(ops)


def cmd_dedup(a):
    df = _load(a.input, a.sheet)
    ops = core.Operations()
    out = core.dedup(core.strip_headers(df), _keys(a.keys), keep=a.keep, ops=ops)
    core.write_table(out, a.out, ops)
    print(ops)


def cmd_dups(a):
    df = core.strip_headers(_load(a.input, a.sheet))
    keys = _keys(a.keys) or None
    d = core.find_dups(df, keys)
    if d.empty:
        print('没有发现重复行')
        return
    print(f'发现 {len(d)} 行涉及重复（按 {"、".join(keys) if keys else "整行"}）：\n')
    print(d.to_string(index=False, max_rows=50))
    if a.out:
        core.write_table(d, a.out)
        print(f'\n已导出：{a.out}')


def cmd_split(a):
    df = core.strip_headers(_load(a.input, a.sheet))
    ops = core.Operations()
    res = core.split_by_column(df, a.by, a.outdir, a.prefix, ops)
    for val, path, n in res:
        print(f'  {val:<24} {n:>6} 行 → {os.path.basename(path)}')
    print(ops)


def cmd_diff(a):
    A = core.strip_headers(_load(a.a, a.sheet))
    B = core.strip_headers(_load(a.b, a.sheet))
    keys = _keys(a.keys)
    if not keys:
        raise SystemExit('对账必须给 --keys，例如 --keys 订单号')
    ops = core.Operations()
    only_a, only_b, changed = core.diff_tables(A, B, keys, ops)
    os.makedirs(a.outdir, exist_ok=True)
    core.write_table(only_a, os.path.join(a.outdir, '只在A表.xlsx'))
    core.write_table(only_b, os.path.join(a.outdir, '只在B表.xlsx'))
    core.write_table(changed, os.path.join(a.outdir, '值不同.xlsx'))
    print(ops)
    if not changed.empty:
        print('\n前 10 处差异：')
        print(changed.head(10).to_string(index=False))
    print(f'\n结果已写入：{os.path.abspath(a.outdir)}')


def main():
    ap = argparse.ArgumentParser(
        prog='表格助手', description='表格批量处理：合并/去重/拆分/清洗/对账')
    sub = ap.add_subparsers(dest='cmd', required=True)

    def add_common(p):
        p.add_argument('--sheet', default=0, help='Excel 工作表序号或名称，默认 0')

    p = sub.add_parser('clean', help='清洗：去空格/空行/重复表头，可选转数字')
    p.add_argument('--input', required=True)
    p.add_argument('--out', required=True)
    p.add_argument('--numeric', default='', help='要转成数字的列，逗号分隔；留空=自动判断全部')
    add_common(p)
    p.set_defaults(func=cmd_clean)

    p = sub.add_parser('merge', help='多表纵向合并（列名取并集）')
    p.add_argument('files', nargs='*')
    p.add_argument('--dir', help='合并该目录下所有表格')
    p.add_argument('--out', required=True)
    p.add_argument('--no-source', action='store_true', help='不添加「来源文件」列')
    add_common(p)
    p.set_defaults(func=cmd_merge)

    p = sub.add_parser('dedup', help='去重')
    p.add_argument('--input', required=True)
    p.add_argument('--out', required=True)
    p.add_argument('--keys', default='', help='按这些列判重，逗号分隔；留空=整行')
    p.add_argument('--keep', default='first', choices=['first', 'last'])
    add_common(p)
    p.set_defaults(func=cmd_dedup)

    p = sub.add_parser('dups', help='只列出重复行，不删')
    p.add_argument('--input', required=True)
    p.add_argument('--keys', default='')
    p.add_argument('--out', help='把重复行导出到这个文件')
    add_common(p)
    p.set_defaults(func=cmd_dups)

    p = sub.add_parser('split', help='按某列的值拆成多个文件')
    p.add_argument('--input', required=True)
    p.add_argument('--by', required=True)
    p.add_argument('--outdir', required=True)
    p.add_argument('--prefix', default='')
    add_common(p)
    p.set_defaults(func=cmd_split)

    p = sub.add_parser('diff', help='两表对账')
    p.add_argument('--a', required=True)
    p.add_argument('--b', required=True)
    p.add_argument('--keys', required=True, help='匹配键列，逗号分隔')
    p.add_argument('--outdir', required=True)
    add_common(p)
    p.set_defaults(func=cmd_diff)

    a = ap.parse_args()
    try:
        a.func(a)
    except core.TableError as e:
        print(f'\n[错误] {e}', file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == '__main__':
    main()
