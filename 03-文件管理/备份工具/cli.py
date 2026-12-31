# -*- coding: utf-8 -*-
"""
备份 / 校验 / 恢复 —— 命令行

用法：
    python cli.py backup  --src D:\\项目\\01-AI应用\\单据识别录入                 # 备份到 D:\\备份
    python cli.py backup  --src D:\\照片 --to E:\\备份 --label 照片
    python cli.py verify  --backup D:\\备份\\单据识别录入_20261206_1740 --target D:\\项目\\01-AI应用\\单据识别录入
    python cli.py restore --backup D:\\备份\\单据识别录入_20261206_1740 --target D:\\项目\\01-AI应用\\单据识别录入
    python cli.py restore --backup ... --target ... --apply           # 真的恢复
"""
import argparse
import os
import sys

import core

DEFAULT_TO = r'D:\备份'


def cmd_backup(a):
    dst, mpath, st = core.backup(
        a.src, a.to, a.label,
        exclude=[x.strip() for x in (a.exclude or '').split(',') if x.strip()],
        progress=lambda s: print('  ' + s))
    print(f'\n备份目录：{dst}')
    print(f'文件数：{st["files"]}　总大小：{core.human(st["bytes"])}')
    print(f'校验：缺失 {st["missing"]}、大小不符 {st["size_diff"]}、内容不符 {st["hash_diff"]}'
          '   → 全部一致' if not (st['missing'] or st['size_diff'] or st['hash_diff'])
          else '   → 有不一致！')
    print(f'清单：{mpath}')


def _diff_report(diff, manifest):
    print(f'清单：{manifest.get("source", "?")}（{manifest.get("created", "?")}，'
          f'{len(manifest["files"])} 个文件）')
    print(f'缺失 {len(diff["missing"])}、已改动 {len(diff["changed"])}、'
          f'目标多出 {len(diff["extra"])}')
    for tag, key in (('缺失', 'missing'), ('改动', 'changed'), ('多余', 'extra')):
        for rel in diff[key][:10]:
            print(f'  [{tag}] {rel}')
        if len(diff[key]) > 10:
            print(f'  [{tag}] …还有 {len(diff[key]) - 10} 个')


def cmd_verify(a):
    man = core.load_manifest(a.backup)
    # 清单里记了当初排除的目录，核对时也要排除，否则每次都刷一堆「多余」噪声
    ex = list(man.get('exclude') or [])
    diff = core.compare(man, a.target, exclude=ex)
    _diff_report(diff, man)
    if ex:
        print(f'（已忽略清单中排除的路径：{"、".join(ex)}）')
    if diff['missing'] or diff['changed']:
        print('\n结论：目标与备份不一致（可用 restore 补齐，restore 不会删除多余文件）')
    else:
        print('\n结论：一致（多余文件不算问题，恢复时不会动它们）')


def cmd_restore(a):
    man = core.load_manifest(a.backup)
    bdir = a.backup if os.path.isdir(a.backup) else os.path.dirname(a.backup)
    ex = list(man.get('exclude') or [])
    todo, done, diff = core.restore(man, bdir, a.target, apply=a.apply,
                                    progress=lambda s: print('  ' + s))
    _diff_report(diff, man)
    if ex:
        print(f'（已忽略清单中排除的路径：{"、".join(ex)}）')
    if not todo:
        print('\n无需恢复：目标已与备份一致')
        return
    if not a.apply:
        print(f'\n预览：将恢复 {len(todo)} 个文件。加 --apply 真正执行。')
        print('注意：本工具只复制、不删除；目标里多出来的文件不会被清理。')
        return
    print(f'\n已恢复 {len(done)} 个文件')


def main():
    ap = argparse.ArgumentParser(prog='备份工具', description='备份 / 校验 / 恢复')
    sub = ap.add_subparsers(dest='cmd', required=True)

    p = sub.add_parser('backup', help='备份目录并生成清单')
    p.add_argument('--src', required=True)
    p.add_argument('--to', default=DEFAULT_TO)
    p.add_argument('--label', help='备份目录名前缀，默认取源目录名')
    p.add_argument('--exclude', default='', help='排除的路径片段，逗号分隔')
    p.set_defaults(func=cmd_backup)

    p = sub.add_parser('verify', help='核对目标与备份是否一致')
    p.add_argument('--backup', required=True, help='备份目录或清单路径')
    p.add_argument('--target', required=True)
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser('restore', help='用备份补齐目标（默认预览）')
    p.add_argument('--backup', required=True)
    p.add_argument('--target', required=True)
    p.add_argument('--apply', action='store_true')
    p.set_defaults(func=cmd_restore)

    a = ap.parse_args()
    try:
        a.func(a)
    except core.BackupError as e:
        print(f'\n[错误] {e}', file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == '__main__':
    main()
