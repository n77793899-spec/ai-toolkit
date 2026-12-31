# -*- coding: utf-8 -*-
"""
一键跑全部项目的测试。

用法：
    python run_all_tests.py            # 跑所有离线单测
    python run_all_tests.py --api      # 额外跑 单据识别录入 的接口回归（需要服务在跑）

返回码：0 全过；1 有失败。
"""
import argparse
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable

# (分类目录, 项目名, 测试文件, 是否需要服务)
SUITES = [
    ('01-AI应用', '单据识别录入', 'test_core.py', False),
    ('01-AI应用', '本地问答', 'test_core.py', False),
    ('02-文档与表格', '表格助手', 'test_core.py', False),
    ('02-文档与表格', 'PDF工具箱', 'test_core.py', False),
    ('02-文档与表格', '报表生成器', 'test_core.py', False),
    ('03-文件管理', '重复文件清理', 'test_core.py', False),
    ('03-文件管理', '备份工具', 'test_core.py', False),
    ('04-求职工具', '简历匹配', 'test_core.py', False),
]
API_SUITE = ('01-AI应用', '单据识别录入', 'test_api.py')


def run(cat, project, test_file):
    """在 <分类>/<项目>/ 下跑测试文件。"""
    proj_dir = os.path.join(HERE, cat, project)
    path = os.path.join(proj_dir, test_file)
    if not os.path.exists(path):
        return None, 0, 0, '文件不存在'
    p = subprocess.run([PY, path], cwd=proj_dir,
                       capture_output=True, text=True, encoding='utf-8',
                       errors='replace', timeout=600)
    out = (p.stdout or '') + (p.stderr or '')
    passed = len(re.findall(r'^\s+PASS\s', out, re.M))
    failed = len(re.findall(r'^\s+FAIL\s', out, re.M))
    err = ''
    if p.returncode != 0 and failed == 0:
        # 非断言失败（异常退出），把最后几行带上便于定位
        tail = [l for l in out.strip().splitlines() if l.strip()][-3:]
        err = ' / '.join(tail)[:200]
    return p.returncode, passed, failed, err


def server_up():
    try:
        import urllib.request
        with urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3) as r:
            return r.status == 200
    except Exception:
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--api', action='store_true', help='同时跑接口回归（需要服务在跑）')
    a = ap.parse_args()

    total_p = total_f = 0
    bad = []
    print(f'{"分类":<14}{"项目":<14}{"通过":>6}{"失败":>6}  结果')
    print('─' * 60)
    last_cat = None
    for cat, project, tf, _ in SUITES:
        code, p, f, err = run(cat, project, tf)
        c = cat if cat != last_cat else ''
        last_cat = cat
        if code is None:
            print(f'{c:<14}{project:<14}{"—":>6}{"—":>6}  跳过（{err}）')
            continue
        total_p += p
        total_f += f
        status = 'OK' if (code == 0 and f == 0) else f'异常 {err}'
        print(f'{c:<14}{project:<14}{p:>6}{f:>6}  {status}')
        if code != 0 or f:
            bad.append(project)

    if a.api:
        print('─' * 60)
        if server_up():
            code, p, f, err = run(*API_SUITE)
            total_p += p
            total_f += f
            status = 'OK' if (code == 0 and f == 0) else f'异常 {err}'
            print(f'{"01-AI应用":<14}{"接口回归":<14}{p:>6}{f:>6}  {status}')
            if code != 0 or f:
                bad.append('接口回归')
        else:
            print(f'{"01-AI应用":<14}{"接口回归":<14}{"—":>6}{"—":>6}  跳过（8000 端口没服务）')

    print('─' * 60)
    print(f'{"合计":<28}{total_p:>6}{total_f:>6}')
    if bad:
        print('\n有问题：' + '、'.join(bad))
        sys.exit(1)
    print('\n✅ 全部通过')


if __name__ == '__main__':
    main()
