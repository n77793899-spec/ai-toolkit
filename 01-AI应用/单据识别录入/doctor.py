# -*- coding: utf-8 -*-
"""
自检：一条命令看清「现在哪里不对」。

用法：
    python doctor.py          # 只看，不动任何数据
    python doctor.py --fix    # 顺手修掉能修的问题（目前只有：清理旧版本缓存）

默认只读不写，不会改任何数据。出问题先跑这个，比猜快。
"""
import glob
import importlib.util
import os
import shutil
import socket
import subprocess
import sys
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

OK, BAD, WARN = '  [OK]  ', '  [!!]  ', '  [??]  '
problems = []
FIX = '--fix' in sys.argv          # 加了才动手，默认只读


def ok(msg, extra=''):
    print(OK + msg + (f'   {extra}' if extra else ''))


def bad(msg, fix=''):
    print(BAD + msg)
    if fix:
        print('        → ' + fix)
    problems.append(msg)


def warn(msg, extra=''):
    print(WARN + msg + (f'   {extra}' if extra else ''))


print('=' * 66)
print('单据识别录入 · 自检')
print('=' * 66)

# 1 运行环境
print('\n[1] 运行环境')
v = sys.version_info
if v >= (3, 9):
    ok(f'Python {v.major}.{v.minor}.{v.micro}', sys.executable)
else:
    bad(f'Python 版本过低 {v.major}.{v.minor}，需要 3.9+', '装 Python 3.10+ 后重装依赖')

for mod, name in [('openpyxl', 'Excel 读写'), ('PIL', '图片处理 Pillow'),
                  ('pymupdf', 'PDF 渲染 PyMuPDF'), ('numpy', 'numpy'),
                  ('openai', '模型 SDK'), ('fastapi', 'Web 框架 FastAPI'),
                  ('uvicorn', 'Web 服务器 uvicorn'), ('httpx', '测试用 httpx')]:
    if importlib.util.find_spec(mod):
        ok(f'依赖 {mod}（{name}）')
    else:
        bad(f'缺依赖 {mod}（{name}）',
            f'pip install {mod}' if mod != 'PIL' else 'pip install pillow')

# 2 凭据
print('\n[2] 模型凭据')
key = os.environ.get('DEEPSEEK_API_KEY', '')
if key:
    ok(f'DEEPSEEK_API_KEY 已设置（{len(key)} 字符，内容不显示）')
else:
    bad('DEEPSEEK_API_KEY 未设置', '在系统环境变量里设置，或写进 D:\\ai-app-dev\\.env')

try:
    import core
    ok(f'core 可导入｜缓存版本 {core.SCHEMA_V}｜模型 {core.MODEL}')
except Exception as e:
    bad(f'core 导入失败：{type(e).__name__}: {e}', '看 README 的依赖清单')
    core = None

# 3 目录
print('\n[3] 目录')
if core:
    for d, desc, create in [(core.HERE, '项目根', False),
                            (os.path.join(HERE, '收件箱'), '自动模式收件箱', True),
                            (os.path.join(HERE, '已处理'), '原件归档', True),
                            (os.path.join(HERE, '输出'), '结果输出', True),
                            (os.path.join(HERE, '真实样本'), '真实票据', False),
                            (core.CACHE, '识别缓存', True)]:
        if os.path.isdir(d):
            n = len(os.listdir(d))
            ok(f'{desc}：{d}', f'{n} 项')
        elif create:
            warn(f'{desc} 不存在（首次运行会自动建）', d)
        else:
            warn(f'{desc} 不存在', d)

    # 早期命令行版把 Excel 写在项目根，现已统一到 输出/
    stray = glob.glob(os.path.join(HERE, '识别结果_*.xlsx'))
    if stray:
        warn(f'项目根还留着 {len(stray)} 个旧的识别结果 Excel',
             '确认没用可手动删；以后新结果只写 输出/')

    logp = os.path.join(HERE, '输出', '运行日志.txt')
    if os.path.exists(logp):
        kb = os.path.getsize(logp) / 1024
        if kb > 2048:
            warn(f'运行日志已 {kb / 1024:.1f} MB', '下次写入会自动裁剪，也可手动清空')
        else:
            ok('运行日志大小正常', f'{kb:.0f} KB')

# 4 缓存与账本
print('\n[4] 缓存与账本')
if core:
    try:
        files = [f for f in os.listdir(core.CACHE) if f.endswith('.json')]
        cur = [f for f in files if f'.{core.SCHEMA_V}.json' in f]
        size = sum(os.path.getsize(os.path.join(core.CACHE, f)) for f in files)
        ok(f'缓存 {len(files)} 条（当前版本 {len(cur)} 条）', f'{size / 1024 / 1024:.1f} MB')
        if len(files) - len(cur) > 0:
            if FIX:
                n = core.prune_cache()
                ok(f'已清理 {n} 条不会命中的旧缓存', f'剩 {len(files) - n} 条')
            else:
                warn(f'{len(files) - len(cur)} 条是旧版本缓存，不会被命中',
                     '加 --fix 自动清理')
    except Exception as e:
        warn(f'缓存目录读取失败：{e}')

    led = os.path.join(HERE, '输出', '全部记录.json')
    if os.path.exists(led):
        import json
        try:
            rows = json.load(open(led, encoding='utf-8'))
            trips = sum(1 for r in rows if r.get('_dtype') == 'trip')
            ok(f'账本 {len(rows)} 条（发票 {len(rows) - trips} / 行程单 {trips}）')
        except Exception as e:
            bad(f'账本损坏：{e}', '改名备份后重新跑一轮')
    else:
        warn('还没有账本（自动模式没跑过）')

    # 结果既可能在新位置的 输出\，也可能是早期写在项目根的老文件，两边都看
    cand = []
    for d in (os.path.join(HERE, '输出'), HERE):
        if not os.path.isdir(d):
            continue
        for f in os.listdir(d):
            if f.startswith('识别结果_') and f.endswith('.xlsx'):
                cand.append(os.path.join(d, f))
    for f in (os.path.join(HERE, '输出', '汇总.xlsx'),):
        if os.path.exists(f):
            cand.append(f)
    if cand:
        newest = max(cand, key=os.path.getmtime)
        ok(f'最近结果：{os.path.relpath(newest, HERE)}',
           datetime.fromtimestamp(os.path.getmtime(newest)).strftime('%m-%d %H:%M'))
    else:
        warn('还没有生成过识别结果 Excel')

# 5 服务
print('\n[5] 网页服务')
port = 8000
listening = False
try:
    s = socket.socket()
    s.settimeout(1.5)
    listening = s.connect_ex(('127.0.0.1', port)) == 0
    s.close()
except Exception:
    pass

if listening:
    ok(f'127.0.0.1:{port} 正在监听')
    try:
        import urllib.request
        import json
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/health', timeout=5) as r:
            data = json.loads(r.read().decode())
        ok('接口可用', json.dumps(data, ensure_ascii=False))
    except Exception as e:
        bad(f'端口在听但接口异常：{type(e).__name__}', '重启服务试试')
else:
    warn('服务没在跑', '双击 启动网页.bat 或 守护模式.bat')

# 6 磁盘
print('\n[6] 磁盘')
for drive in ('D:', 'C:'):
    try:
        u = shutil.disk_usage(drive + '\\')
        free_gb = u.free / 1024 ** 3
        mark = ok if free_gb > 5 else bad
        mark(f'{drive} 剩余 {free_gb:.1f} GB', f'总 {u.total / 1024 ** 3:.0f} GB')
        if free_gb <= 5:
            problems.append(f'{drive} 空间不足')
    except Exception:
        pass

# 结论
print('\n' + '=' * 66)
if problems:
    print(f'发现 {len(problems)} 个问题：')
    for p in problems:
        print('  · ' + p)
    print('\n带 [!!] 的都需要处理；[??] 一般不影响使用。')
else:
    print('全部检查通过，可以正常使用。')
print('=' * 66)

# 有硬问题就返回非 0，方便脚本/计划任务判断
sys.exit(1 if problems else 0)
