# -*- coding: utf-8 -*-
"""
数据报表生成器 —— 命令行入口

用法：
    python cli.py report --input 销售明细.csv --dims 部门 --metrics 金额:sum,订单号:count --out 报表.html
    python cli.py report --input 销售明细.csv --dims 部门,城市 --metrics 金额:sum \
                         --date 日期 --freq M --value 金额 --out 报表.html
"""
import argparse
import os
import sys

import core


def cmd_report(a):
    df = core.read_table(a.input)
    print(f'读入 {os.path.basename(a.input)}：{len(df)} 行 × {len(df.columns)} 列')

    dims = [x.strip() for x in a.dims.split(',') if x.strip()]
    if not dims:
        raise core.ReportError('--dims 不能为空')
    metrics = core.parse_metrics(a.metrics)

    res, dropped = core.aggregate(df, dims, metrics, a.top)
    print(f'汇总完成：{len(res)} 行（按 {"、".join(dims)}）')
    if dropped:
        print(f'  注意：有 {dropped} 行因维度列为空被跳过')

    period_rows = None
    if a.date:
        d2, bad = core.parse_period(df, a.date, a.freq)
        if bad:
            print(f'  日期列有 {bad} 行解析失败，已在趋势中忽略')
        vcol = a.value or metrics[0][0]
        period_rows = core.period_summary(d2, a.date, vcol, a.freq)
        print(f'期间趋势：{len(period_rows)} 个{freq_name(a.freq)}（值列：{vcol}）')
        for p, v, mom in period_rows:
            m = '—' if mom is None else f'{mom:+.1f}%'
            print(f'  {p}  {v:>12,.2f}  环比 {m}')

    labels = [f'{c}({core.AGGS[g]})' for c, g in metrics]
    html = core.render_html(a.title or '数据报表', res, dims, labels,
                            period_rows, dropped, os.path.basename(a.input))
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or '.', exist_ok=True)
    with open(a.out, 'w', encoding='utf-8') as fh:
        fh.write(html)
    print(f'\n报表：{os.path.abspath(a.out)}（自包含 HTML，断网可看）')


def freq_name(f):
    return {'D': '天', 'W': '周', 'M': '月'}.get(f.upper(), '月')


def main():
    ap = argparse.ArgumentParser(prog='报表生成器', description='明细表 → 汇总报表')
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('report', help='生成报表')
    p.add_argument('--input', required=True)
    p.add_argument('--dims', required=True, help='分组维度，逗号分隔，如 部门,城市')
    p.add_argument('--metrics', required=True,
                   help='汇总项，如 金额:sum,订单号:count')
    p.add_argument('--out', required=True)
    p.add_argument('--title', default='数据报表')
    p.add_argument('--top', type=int, default=20, help='只展示前 N 行，默认 20')
    p.add_argument('--date', help='日期列名，给了才出期间趋势')
    p.add_argument('--freq', default='M', choices=['D', 'W', 'M'])
    p.add_argument('--value', help='趋势用哪列，默认取第一个汇总项')
    p.set_defaults(func=cmd_report)
    a = ap.parse_args()
    try:
        a.func(a)
    except core.ReportError as e:
        print(f'\n[错误] {e}', file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == '__main__':
    main()
