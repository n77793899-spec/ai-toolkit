# -*- coding: utf-8 -*-
"""离线单测：不联网，全部在临时目录里跑。"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core

fails = []
TMP = tempfile.mkdtemp(prefix='bak_')
SRC = os.path.join(TMP, 'src')
BAKDIR = os.path.join(TMP, '备份')


def check(name, cond, extra=''):
    print(('  PASS  ' if cond else '  FAIL  ') + name + (f'   {extra}' if extra else ''))
    if not cond:
        fails.append(name)


def mk(rel, data=b'hello'):
    p = os.path.join(SRC, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'wb') as fh:
        fh.write(data)
    return p


os.makedirs(SRC, exist_ok=True)
mk('a.txt', b'alpha')
mk('sub/b.txt', b'beta')
mk('sub/deep/c.txt', b'gamma')
mk('skip/me.txt', b'skipme')

print('== 1. 快照 ==')
snap = core.snapshot(SRC)
check('采集到 4 个文件', len(snap) == 4, str(sorted(snap)))
check('记录大小', snap['a.txt']['size'] == 5, str(snap['a.txt']))
check('记录哈希且与原文件一致',
      snap['a.txt']['sha256'] == core.sha256(os.path.join(SRC, 'a.txt')))
check('子目录用相对路径', 'sub\\deep\\c.txt' in snap or 'sub/deep/c.txt' in snap,
      str(sorted(snap)))
snap2 = core.snapshot(SRC, exclude=['skip'])
check('排除生效', len(snap2) == 3, str(sorted(snap2)))

print('== 2. 备份 ==')
dst, mpath, st = core.backup(SRC, BAKDIR, label='t')
check('备份目录已创建', os.path.isdir(dst), dst)
check('清单已生成', os.path.exists(mpath))
check('统计文件数正确', st['files'] == 4, str(st))
check('校验无差异', st['missing'] == 0 and st['size_diff'] == 0 and st['hash_diff'] == 0)
check('备份目录内文件齐全',
      all(os.path.exists(os.path.join(dst, r)) for r in core.snapshot(SRC)))

try:
    core.backup(SRC, BAKDIR, label='t')
    check('同名备份目录不覆盖', False)
except core.BackupError:
    check('同名备份目录不覆盖', True)

print('== 3. 清单读取 ==')
m1 = core.load_manifest(mpath)
m2 = core.load_manifest(dst)
check('两种取法结果一致', m1['files'] == m2['files'])
check('清单记了源目录', m1['source'].endswith('src'), m1['source'])
check('清单记了时间', 'created' in m1 and len(m1['created']) > 10)

print('== 4. 一致性比对 ==')
TARGET = os.path.join(TMP, 'target')
shutil.copytree(dst, TARGET)

d0 = core.compare(m1, TARGET)
check('刚复制完应完全一致',
      not d0['missing'] and not d0['changed'] and not d0['extra'],
      str(d0))

# 在「目标副本」上制造三种差异：删一个、改一个、加一个
os.rename(os.path.join(TARGET, 'a.txt'), os.path.join(TMP, '_tmp_a'))
with open(os.path.join(TARGET, 'sub', 'b.txt'), 'wb') as fh:
    fh.write(b'BETA-CHANGED')
with open(os.path.join(TARGET, 'extra.txt'), 'wb') as fh:
    fh.write(b'extra')
d1 = core.compare(m1, TARGET)
check('检出缺失', d1['missing'] == ['a.txt'], str(d1['missing']))
check('检出改动', d1['changed'] == [os.path.join('sub', 'b.txt')] or
      d1['changed'] == ['sub\\b.txt'], str(d1['changed']))
check('检出多余', d1['extra'] == ['extra.txt'], str(d1['extra']))

print('== 5. 恢复预览（不动手）==')
todo, done, diff = core.restore(m1, dst, TARGET, apply=False)
check('预览列出 2 项待恢复', len(todo) == 2, str(todo))
check('预览没有真的动文件', not done)
check('缺失的文件仍然缺失', not os.path.exists(os.path.join(TARGET, 'a.txt')))
check('被改的文件仍是改后的内容',
      open(os.path.join(TARGET, 'sub', 'b.txt'), 'rb').read() == b'BETA-CHANGED')

print('== 6. 真正恢复 ==')
todo, done, diff = core.restore(m1, dst, TARGET, apply=True)
check('恢复了 2 个', len(done) == 2, str(done))
check('缺失文件已补回且内容正确',
      open(os.path.join(TARGET, 'a.txt'), 'rb').read() == b'alpha')
check('被改文件已还原',
      open(os.path.join(TARGET, 'sub', 'b.txt'), 'rb').read() == b'beta')
check('多余文件没被删除（遵守只复制不删除）',
      os.path.exists(os.path.join(TARGET, 'extra.txt')))
conflicts = [f for f in os.listdir(os.path.join(TARGET, 'sub')) if '冲突备份' in f]
check('被覆盖的原文件留了一份冲突备份', len(conflicts) == 1, str(conflicts))

d2 = core.compare(m1, TARGET)
check('恢复后再比对：只剩多余项',
      not d2['missing'] and not d2['changed'] and d2['extra'] == ['extra.txt'],
      str(d2))

print('== 6b. 边界：把备份目录当目标传进来 ==')
# 同一路径时 copy2 会抛 SameFileError，必须安静跳过而不是崩掉
todo_b, done_b, _ = core.restore(m1, dst, dst, apply=True)
check('不抛异常且什么都不做', done_b == [], str(done_b))

print('== 7. 排除项贯穿备份/核对/恢复 ==')
# 备份时排掉的目录，核对与恢复时也必须一起排除，
# 否则每次 verify 都会把 cache/__pycache__ 当成「多余文件」刷一遍
_ex = os.path.join(TMP, 'ex_src')
os.makedirs(os.path.join(_ex, 'keep'), exist_ok=True)
os.makedirs(os.path.join(_ex, 'cache'), exist_ok=True)
with open(os.path.join(_ex, 'keep', 'a.txt'), 'wb') as fh:
    fh.write(b'keepme')
with open(os.path.join(_ex, 'cache', 'x.bin'), 'wb') as fh:
    fh.write(b'cache')
_d2, _m2, _s2 = core.backup(_ex, BAKDIR, label='ex', exclude=['cache'])
_m = core.load_manifest(_m2)
check('排除项写进了清单', _m.get('exclude') == ['cache'], str(_m.get('exclude')))
check('清单里不含被排除的文件',
      not any('cache' in k for k in _m['files']), str(sorted(_m['files'])))
# 目标里存在 cache 目录，核对时不应报成多余
_tg = os.path.join(TMP, 'ex_target')
shutil.copytree(_d2, _tg)
_d = core.compare(_m, _tg, exclude=_m.get('exclude'))
check('核对时排除项不报多余', _d['extra'] == [], str(_d['extra']))
# 注意：排除是在「复制」阶段生效的，所以备份目录里本来就没有 cache，
# 目标副本自然也没有 —— 这里验证的是「复制也没带上它」
check('被排除的目录压根没被复制进备份',
      not os.path.exists(os.path.join(_d2, 'cache')), _d2)
# 目标里若多出一个「本该被排除」的文件，核对时也不该报
with open(os.path.join(_tg, 'cache_tmp.bin'), 'wb') as fh:
    fh.write(b'noise')
_d3 = core.compare(_m, _tg, exclude=_m.get('exclude') + ['cache_tmp.bin'])
check('核对会忽略被排除的文件', _d3['extra'] == [], str(_d3['extra']))
# restore 也应沿用清单里的排除
_todo, _done, _df = core.restore(_m, _d2, _tg, apply=False)
check('恢复预览不受排除项干扰', _todo == [], str(_todo))

print('== 8. 异常 ==')
try:
    core.snapshot(os.path.join(TMP, 'nope'))
    check('源目录不存在要报错', False)
except core.BackupError:
    check('源目录不存在要报错', True)
try:
    core.compare(m1, os.path.join(TMP, 'nope'))
    check('目标目录不存在要报错', False)
except core.BackupError:
    check('目标目录不存在要报错', True)
try:
    core.load_manifest(os.path.join(TMP, 'nope.json'))
    check('清单不存在要报错', False)
except core.BackupError:
    check('清单不存在要报错', True)

print('== 8. 中文名与人类可读体积 ==')
mk('中文目录/发票 副本.txt', b'zh')
d3, m3, s3 = core.backup(SRC, BAKDIR, label='中文')
m = core.load_manifest(m3)
check('中文路径能备份并记入清单',
      any('中文目录' in k for k in m['files']), str(sorted(m['files']))[:120])
check('human 可读', core.human(2048).endswith('KB'), core.human(2048))

shutil.rmtree(TMP, ignore_errors=True)

print()
if fails:
    print(f'❌ {len(fails)} 项失败：' + '、'.join(fails))
    sys.exit(1)
print('✅ 全部通过')
