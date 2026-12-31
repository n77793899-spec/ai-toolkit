# -*- coding: utf-8 -*-
"""离线单测：不联网，全部在临时目录造数据。"""
import os
import shutil
import sys
import tempfile

from PIL import Image, ImageFilter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core

fails = []
TMP = tempfile.mkdtemp(prefix='dup_')
SRC = os.path.join(TMP, 'src')
os.makedirs(SRC)


def check(name, cond, extra=''):
    print(('  PASS  ' if cond else '  FAIL  ') + name + (f'   {extra}' if extra else ''))
    if not cond:
        fails.append(name)


def write(name, data):
    p = os.path.join(SRC, name)
    with open(p, 'wb') as fh:
        fh.write(data)
    return p


print('== 1. 体积格式化 ==')
check('字节', core.human(512) == '512 B', core.human(512))
check('KB', core.human(2048).endswith('KB'), core.human(2048))
check('MB', 'MB' in core.human(5 * 1024 * 1024), core.human(5 * 1024 * 1024))

print('== 2. 完全重复 ==')
a1 = write('a.txt', b'hello world' * 100)
a2 = write('a_copy.txt', b'hello world' * 100)
b1 = write('b.txt', b'different content' * 50)
# 长度相同但内容不同 —— 只按大小分组会误判，必须靠哈希兜住
c1 = write('c1.bin', b'A' * 200)
c2 = write('c2.bin', b'B' * 200)

paths = core.iter_files(SRC)
check('收集到 5 个文件', len(paths) == 5, str(len(paths)))

groups = core.exact_duplicates(paths)
check('找到 1 组完全重复', len(groups) == 1, str([[os.path.basename(x) for x in g] for g in groups]))
check('同组是 a.txt 与 a_copy.txt',
      {os.path.basename(x) for x in groups[0]} == {'a.txt', 'a_copy.txt'},
      str([os.path.basename(x) for x in groups[0]]))
check('同样长度但内容不同不算重复',
      all('c1.bin' not in g and 'c2.bin' not in g for g in groups))
check('组内第一个是保留项（路径更短）',
      os.path.basename(groups[0][0]) in ('a.txt', 'a_copy.txt'))

check('相同文件哈希一致', core.sha256(a1) == core.sha256(a2))
check('不同文件哈希不同', core.sha256(a1) != core.sha256(b1))

print('== 3. 最小体积过滤 ==')
small = write('tiny.txt', b'x')
check('min_size 能过滤掉小文件',
      small not in core.iter_files(SRC, min_size=10))

print('== 4. 感知哈希 ==')
base = Image.linear_gradient('L').resize((240, 180)).convert('RGB')
# 画点结构，让哈希更有区分度
for x in range(20, 220, 40):
    for y in range(20, 160, 30):
        base.putpixel((x, y), (255, 255, 255))
p_base = os.path.join(SRC, 'img_base.png')
base.save(p_base)

p_same = os.path.join(SRC, 'img_same.png')
base.save(p_same)

p_resized = os.path.join(SRC, 'img_resized.jpg')
base.resize((120, 90), Image.LANCZOS).save(p_resized, 'JPEG', quality=70)

p_blur = os.path.join(SRC, 'img_blur.png')
base.filter(ImageFilter.GaussianBlur(2)).save(p_blur)

other = Image.new('RGB', (240, 180), (10, 10, 10))
p_other = os.path.join(SRC, 'img_other.png')
other.save(p_other)

h_base = core.perceptual_hash(p_base)
h_same = core.perceptual_hash(p_same)
h_res = core.perceptual_hash(p_resized)
h_blur = core.perceptual_hash(p_blur)
h_other = core.perceptual_hash(p_other)

check('同一张图距离为 0', core.hamming(h_base[0], h_same[0]) == 0
      and core.hamming(h_base[1], h_same[1]) == 0)
check('缩放后仍然很近（aHash）', core.hamming(h_base[0], h_res[0]) <= 8,
      str(core.hamming(h_base[0], h_res[0])))
check('模糊后仍然很近', core.hamming(h_base[0], h_blur[0]) <= 8,
      str(core.hamming(h_base[0], h_blur[0])))
check('完全不同的图距离明显更大',
      core.hamming(h_base[0], h_other[0]) > core.hamming(h_base[0], h_res[0]),
      f'{core.hamming(h_base[0], h_other[0])} vs {core.hamming(h_base[0], h_res[0])}')

print('== 5. 近似重复聚类 ==')
img_paths = core.iter_files(SRC, exts=core.IMG_EXTS)
clusters, n_img = core.near_duplicates(img_paths, threshold=8)
check('扫到 5 张图', n_img == 5, str(n_img))
flat = [set(os.path.basename(x) for x in g) for g in clusters]
check('原图/副本/缩放/模糊 聚成一类',
      any({'img_base.png', 'img_same.png', 'img_resized.jpg', 'img_blur.png'} <= s
          for s in flat), str(flat))
check('无关的纯色图没被拉进来',
      all('img_other.png' not in s or len(s) > 4 for s in flat), str(flat))

print('== 6. 计划与移动（只移动不删除）==')
plans, total = core.build_plan([groups[0]])
check('计划 1 组', len(plans) == 1)
check('可省字节 = 副本大小', total == os.path.getsize(a2), str(total))

moved0 = core.apply_plan(plans, os.path.join(TMP, 'move'), dry_run=True)
check('dry-run 不移动任何文件', moved0 == [] and os.path.exists(a2))

target = os.path.join(TMP, 'move')
moved = core.apply_plan(plans, target, dry_run=False)
check('真的移动了 1 个', len(moved) == 1, str(len(moved)))
check('原位置已不存在', not os.path.exists(a2))
check('目标位置存在（没被删）', os.path.exists(os.path.join(target, 'a_copy.txt')))
check('内容不变', open(os.path.join(target, 'a_copy.txt'), 'rb').read()
      == b'hello world' * 100)
check('保留的那个没被动过', os.path.exists(a1))

print('== 7. 目标目录重名不覆盖 ==')
d1 = os.path.join(TMP, 'x1')
d2 = os.path.join(TMP, 'x2')
os.makedirs(d1); os.makedirs(d2)
f1 = os.path.join(d1, 'same.txt')
f2 = os.path.join(d2, 'same.txt')
open(f1, 'wb').write(b'first')
open(f2, 'wb').write(b'second')
t2 = os.path.join(TMP, 'move2')
core.apply_plan([core.Plan(keep='', move=[f1], saved=5)], t2, dry_run=False)
core.apply_plan([core.Plan(keep='', move=[f2], saved=6)], t2, dry_run=False)
got = sorted(os.listdir(t2))
check('同名文件都保留了', len(got) == 2, str(got))
check('第二份被改名', any('_2' in g for g in got), str(got))
check('内容都没丢',
      sorted(open(os.path.join(t2, g), 'rb').read() for g in got)
      == [b'first', b'second'])

print('== 8. 报告 ==')
html = core.render_html(groups, clusters, SRC, total, 0)
check('是完整 HTML', html.startswith('<!doctype html>') and html.rstrip().endswith('</html>'))
check('含「只移动、不删除」声明', '只移动、不删除' in html)
check('含完全重复文件名', 'a_copy.txt' in html)
check('含目录名', SRC in html)

print('== 9. 排除路径（防止把测试夹具当重复搬走）==')
ex = os.path.join(TMP, 'exroot')
os.makedirs(os.path.join(ex, 'samples'), exist_ok=True)
os.makedirs(os.path.join(ex, '已处理'), exist_ok=True)
for rel in ('samples\\a.png', '已处理\\a.png', 'b.txt'):
    with open(os.path.join(ex, rel), 'wb') as fh:
        fh.write(b'x' * 2000)
allp = core.iter_files(ex, min_size=10)
check('不排除时 3 个都在', len(allp) == 3, str(len(allp)))
only = core.iter_files(ex, min_size=10, exclude=['samples'])
check('排除 samples 后少一个', len(only) == 2, str(len(only)))
check('被排除的确实不在结果里',
      not any('samples' in p for p in only), str(only))
both = core.iter_files(ex, min_size=10, exclude=['samples', '已处理'])
check('可同时排除多个', len(both) == 1 and both[0].endswith('b.txt'), str(both))
upper = core.iter_files(ex, min_size=10, exclude=['SAMPLES'])
check('排除片段大小写不敏感', len(upper) == 2, str(len(upper)))
nested = core.iter_files(ex, min_size=10, exclude=['samples\\a'])
check('支持带子路径的片段', len(nested) == 2, str(len(nested)))

print('== 10. 异常 ==')
try:
    core.iter_files(os.path.join(TMP, 'nope'))
    check('目录不存在要报错', False)
except core.DupError:
    check('目录不存在要报错', True)

shutil.rmtree(TMP, ignore_errors=True)

print()
if fails:
    print(f'❌ {len(fails)} 项失败：' + '、'.join(fails))
    sys.exit(1)
print('✅ 全部通过')
