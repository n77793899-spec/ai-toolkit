# -*- coding: utf-8 -*-
"""
重复文件查找与整理 —— 命令行入口

用法：
    python cli.py scan --dir D:\\照片 --out 报告.html
    python cli.py move --dir D:\\照片 --to D:\\重复文件            # 只预览
    python cli.py move --dir D:\\照片 --to D:\\重复文件 --apply     # 真的移动
"""
import argparse
import os
import sys

import core


def _scan(a):
    ex = [x.strip() for x in (a.exclude or '').split(',') if x.strip()]
    files = core.iter_files(a.dir, min_size=a.min_size, exclude=ex)
    if ex:
        print('已排除路径片段：' + '、'.join(ex))
    if not files:
        raise core.DupError(f'{a.dir} 下没有符合条件的文件')
    print(f'扫描 {len(files)} 个文件…')

    exact = core.exact_duplicates(files)
    exact_saved = sum(os.path.getsize(p) for g in exact for p in g[1:])

    near, n_img = core.near_duplicates(
        files, threshold=a.threshold,
        progress=lambda s: print('  ' + s))
    # 近似重复里排掉已经在「完全重复」里出现过的文件，避免重复计数
    seen = {p for g in exact for p in g}
    near = [[p for p in g if p not in seen] for g in near]
    near = [g for g in near if len(g) > 1]
    near_saved = sum(os.path.getsize(p) for g in near for p in g[1:])

    print(f'\n完全重复：{len(exact)} 组，可省 {core.human(exact_saved)}')
    for g in exact[:10]:
        print(f'  保留 {os.path.basename(g[0])}（{core.human(os.path.getsize(g[0]))}）')
        for p in g[1:]:
            print(f'    重复 {os.path.relpath(p, a.dir)}')
    if len(exact) > 10:
        print(f'  …还有 {len(exact) - 10} 组')

    print(f'\n近似重复：{len(near)} 组（共扫描 {n_img} 张图片），可省 {core.human(near_saved)}')
    for g in near[:10]:
        print(f'  保留 {os.path.relpath(g[0], a.dir)}')
        for p in g[1:]:
            print(f'    近似 {os.path.relpath(p, a.dir)}')
    if len(near) > 10:
        print(f'  …还有 {len(near) - 10} 组')

    if a.out:
        html = core.render_html(exact, near, a.dir, exact_saved, near_saved)
        with open(a.out, 'w', encoding='utf-8') as fh:
            fh.write(html)
        print(f'\nHTML 报告：{os.path.abspath(a.out)}')

    return exact, near


def cmd_scan(a):
    _scan(a)


def cmd_move(a):
    exact, near = _scan(a)
    groups = exact + (near if a.include_near else [])
    plans, total = core.build_plan(groups)
    n_files = sum(len(p.move) for p in plans)
    print(f'\n计划移动 {n_files} 个文件，可释放 {core.human(total)}')
    print(f'目标目录：{os.path.abspath(a.to)}')

    if not a.apply:
        print('\n这是预览（dry-run）。确认无误后加 --apply 真正移动。')
        print('注意：本工具只移动不删除，移动后原件仍在目标目录里。')
        return

    moved = core.apply_plan(plans, a.to, dry_run=False,
                            progress=lambda s: print('  ' + s))
    print(f'\n已移动 {len(moved)} 个文件到 {os.path.abspath(a.to)}')
    print('没有删除任何东西；确认无误后你自行决定是否清空该目录。')


def main():
    ap = argparse.ArgumentParser(prog='重复文件清理', description='查找重复与近似重复文件')
    sub = ap.add_subparsers(dest='cmd', required=True)

    for name, fn in (('scan', cmd_scan), ('move', cmd_move)):
        p = sub.add_parser(name, help='扫描并报告' if name == 'scan' else '移动重复文件')
        p.add_argument('--dir', required=True)
        p.add_argument('--min-size', type=int, default=1024, dest='min_size',
                       help='忽略小于此字节数的文件，默认 1024')
        p.add_argument('--threshold', type=int, default=6,
                       help='近似判定阈值（平均汉明距离），默认 6；越小越严')
        p.add_argument('--out', help='输出 HTML 报告')
        p.add_argument('--exclude', default='',
                       help='排除的路径片段，逗号分隔（如 真实样本,samples）')
        if name == 'move':
            p.add_argument('--to', required=True, help='重复文件移到这里')
            p.add_argument('--apply', action='store_true', help='真的移动（默认只预览）')
            p.add_argument('--include-near', action='store_true', dest='include_near',
                           help='近似重复也一起移（默认只移完全重复）')
        p.set_defaults(func=fn)

    a = ap.parse_args()
    try:
        a.func(a)
    except core.DupError as e:
        print(f'\n[错误] {e}', file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == '__main__':
    main()
