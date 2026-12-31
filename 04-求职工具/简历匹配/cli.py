# -*- coding: utf-8 -*-
"""
简历 × JD 匹配分析 —— 命令行入口

用法：
    python cli.py analyze --resume 简历.md --jd JD目录
    python cli.py analyze --resume 简历.md --jd JD目录 --out 分析报告.html
"""
import argparse
import os
import sys

import core


def cmd_analyze(a):
    resume = core.read_text(a.resume)
    jds = core.collect_jds(a.jd)
    results, gap = core.analyze(resume, jds)

    print(f'简历：{os.path.basename(a.resume)}　对比 {len(jds)} 份 JD\n')
    print(f'{"JD":<34}{"匹配":>6}{"技能":>6}{"文本":>6}  学历')
    print('─' * 68)
    for r in results:
        deg = ('—' if r['学历达标'] is None
               else ('达标' if r['学历达标'] else f"不达标({r['JD学历']})"))
        name = r['文件'][:32]
        print(f'{name:<34}{r["匹配分"] * 100:>5.0f}%'
              f'{r["技能覆盖率"] * 100:>6.0f}%{r["文本相似度"] * 100:>6.0f}%  {deg}')

    print('\n缺口（按出现次数）：')
    if not gap:
        print('  没有明显缺口')
    for s, n in gap.most_common():
        w = next((r['技能缺失'][s] for r in results if s in r['技能缺失']), 1)
        bar = '★' * w
        print(f'  {s:<14}{bar:<4} 出现在 {n}/{len(results)} 份 JD')

    if a.out:
        html = core.render_html(results, gap, os.path.basename(a.resume))
        with open(a.out, 'w', encoding='utf-8') as fh:
            fh.write(html)
        print(f'\nHTML 报告：{os.path.abspath(a.out)}')


def main():
    ap = argparse.ArgumentParser(prog='简历匹配', description='简历 × JD 匹配分析')
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('analyze', help='分析简历与若干 JD 的匹配度')
    p.add_argument('--resume', required=True)
    p.add_argument('--jd', required=True, help='JD 文件或目录')
    p.add_argument('--out', help='输出 HTML 报告路径')
    p.set_defaults(func=cmd_analyze)
    a = ap.parse_args()
    try:
        a.func(a)
    except core.MatchError as e:
        print(f'\n[错误] {e}', file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == '__main__':
    main()
