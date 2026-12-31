# -*- coding: utf-8 -*-
"""
重复文件查找与整理 —— 核心逻辑

两层判断：
    1. 完全重复：文件大小相同 + SHA-256 相同（先按大小分组，只对同长度的算哈希）
    2. 近似重复：图片的感知哈希（aHash + dHash），汉明距离小于阈值就算同一张
       —— 解决「同一张照片被微信压缩过/缩放过的另一份」

安全设计：**只移动，永不删除**。而且默认 dry-run，必须显式 --apply 才真的动文件。
"""
import hashlib
import os
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageFilter

IMG_EXTS = ('.jpg', '.jpeg', '.png', '.webp', '.bmp', '.gif', '.tif', '.tiff')


class DupError(Exception):
    pass


def human(n):
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or unit == 'GB':
            return f'{n:.1f} {unit}' if unit != 'B' else f'{n} B'
        n /= 1024
    return f'{n:.1f} GB'


def iter_files(root, exts=None, min_size=1, exclude=None):
    """遍历文件。exclude 是路径片段列表，命中任一片段的路径会被跳过。

    为什么必须有 exclude：真实项目里「内容相同」不等于「可以搬走」。
    比如测试夹具、评估用的真实样本，往往就是从样例目录复制出来的副本；
    按内容判重会把原件当重复项搬走，直接把项目跑坏。
    """
    if not os.path.isdir(root):
        raise DupError(f'目录不存在：{root}')
    ex = [e.replace('/', '\\').strip().lower() for e in (exclude or []) if e.strip()]
    out = []
    for dirpath, dirnames, files in os.walk(root):
        for f in files:
            p = os.path.join(dirpath, f)
            if ex:
                rel = os.path.relpath(p, root).replace('/', '\\').lower()
                if any(e in rel for e in ex):
                    continue
            try:
                sz = os.path.getsize(p)
            except OSError:
                continue
            if sz < min_size:
                continue
            if exts and os.path.splitext(f)[1].lower() not in exts:
                continue
            out.append(p)
    return sorted(out)


def sha256(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        while True:
            b = fh.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def exact_duplicates(paths):
    """返回 [[路径...], ...]，每组里第一个是「保留」的那个（路径最短/最早命名）。

    先按文件大小分组：大小不同绝不可能是同一文件，这样能省掉绝大多数哈希计算。
    """
    by_size = {}
    for p in paths:
        try:
            by_size.setdefault(os.path.getsize(p), []).append(p)
        except OSError:
            continue
    groups = []
    for size, cand in by_size.items():
        if len(cand) < 2:
            continue
        by_hash = {}
        for p in cand:
            try:
                by_hash.setdefault(sha256(p), []).append(p)
            except OSError:
                continue
        for _, same in by_hash.items():
            if len(same) > 1:
                groups.append(sorted(same, key=lambda x: (len(x), x)))
    groups.sort(key=lambda g: -os.path.getsize(g[0]))
    return groups


# ---------------- 感知哈希 ----------------
def _bits_to_int(bits):
    v = 0
    for b in bits:
        v = (v << 1) | int(b)
    return v


def _flatten_illumination(im, blur=40):
    """去掉大范围光照（阴影、渐变、拍照偏暗）后再做哈希。

    为什么必须这一步：aHash/dHash 都是把整图缩到 8×8 再比较。当图片被加了
    阴影或整体压暗时，**大范围的光照梯度在 8×8 里成了最强的信号，把文字细节盖住**。
    实测：同一张发票的原图与"压暗版"哈希距离 30（差得很远），
    而两张**不同**发票的压暗版彼此距离只有 2（几乎一样）—— 完全反了。

    修法是把原图除以自己的强模糊版本（约等于去掉低频光照、保留局部结构），
    实测同一张 ≤6、不同发票 ≥13，判别力恢复。
    """
    g = im.convert('L')
    a = np.asarray(g, dtype=np.float32)
    bg = np.asarray(g.filter(ImageFilter.GaussianBlur(blur)), dtype=np.float32)
    out = np.clip(a / (bg + 1e-3) * 128.0, 0, 255).astype(np.uint8)
    return Image.fromarray(out)


def ahash(path, size=8):
    """平均哈希：缩到 8×8 灰度，比每个像素与均值大小，得到 64 位。"""
    with Image.open(path) as im:
        flat = _flatten_illumination(im)
    a = np.asarray(flat.resize((size, size), Image.LANCZOS), dtype=np.float32)
    return _bits_to_int((a > a.mean()).flatten())


def dhash(path, size=8):
    """差异哈希：横向相邻像素比较，对亮度变化更稳。"""
    with Image.open(path) as im:
        flat = _flatten_illumination(im)
    a = np.asarray(flat.resize((size + 1, size), Image.LANCZOS), dtype=np.float32)
    return _bits_to_int((a[:, 1:] > a[:, :-1]).flatten())


def hamming(a, b):
    return bin(a ^ b).count('1')


def perceptual_hash(path):
    return ahash(path), dhash(path)


def near_duplicates(paths, threshold=6, progress=None):
    """近似重复的图片聚类。threshold 是「两个哈希的平均汉明距离」上限。

    用并查集把相似的对连成簇。之所以同时用 aHash 和 dHash 再取平均：
    单一哈希对某种变换（缩放 / 亮度）不敏感、对另一种敏感，两个平均更稳。
    """
    imgs = [p for p in paths if os.path.splitext(p)[1].lower() in IMG_EXTS]
    hs = []
    for i, p in enumerate(imgs):
        try:
            hs.append(perceptual_hash(p))
        except Exception:
            hs.append(None)
        if progress and (i + 1) % 20 == 0:
            progress(f'计算哈希 {i + 1}/{len(imgs)}')

    idx = [i for i, h in enumerate(hs) if h is not None]
    parent = {i: i for i in idx}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for i in range(len(idx)):
        for j in range(i + 1, len(idx)):
            a, b = idx[i], idx[j]
            d = (hamming(hs[a][0], hs[b][0]) + hamming(hs[a][1], hs[b][1])) / 2
            if d <= threshold:
                union(a, b)

    clusters = {}
    for i in idx:
        clusters.setdefault(find(i), []).append(imgs[i])
    out = [sorted(v, key=lambda x: (len(x), x)) for v in clusters.values() if len(v) > 1]
    out.sort(key=lambda g: -sum(os.path.getsize(p) for p in g[1:]))
    return out, len(imgs)


# ---------------- 整理（只移动，不删除）----------------
@dataclass
class Plan:
    keep: str
    move: list
    saved: int


def build_plan(groups):
    """每组保留第一个，其余移到待处理目录。返回 (plans, 可释放字节)。"""
    plans, total = [], 0
    for g in groups:
        if len(g) < 2:
            continue
        keep, rest = g[0], g[1:]
        saved = sum(os.path.getsize(p) for p in rest if os.path.exists(p))
        plans.append(Plan(keep=keep, move=rest, saved=saved))
        total += saved
    return plans, total


def apply_plan(plans, target_dir, dry_run=True, progress=None):
    """把要移动的文件搬到 target_dir。**不删除任何东西。**

    目标目录里重名时自动加序号，绝不覆盖（同一次扫描里出现同名文件很常见）。
    """
    moved = []
    if dry_run:
        return moved
    os.makedirs(target_dir, exist_ok=True)
    for pl in plans:
        for src in pl.move:
            if not os.path.exists(src):
                continue
            base = os.path.basename(src)
            dst = os.path.join(target_dir, base)
            stem, ext = os.path.splitext(base)
            n = 2
            while os.path.exists(dst):
                dst = os.path.join(target_dir, f'{stem}_{n}{ext}')
                n += 1
            try:
                os.rename(src, dst)
                moved.append((src, dst))
                if progress:
                    progress(f'{base} → {target_dir}')
            except OSError as e:
                if progress:
                    progress(f'跳过 {base}：{e}')
    return moved


def render_html(exact_groups, near_groups, root, exact_saved, near_saved):
    def size_of(p):
        try:
            return human(os.path.getsize(p))
        except OSError:
            return '—'

    def rows(groups, saved_label, color):
        out = []
        for g in groups[:60]:
            head = g[0]
            rest = g[1:]
            items = ''.join(
                f'<li>{os.path.relpath(p, root)} <span class="s">{size_of(p)}</span></li>'
                for p in rest)
            out.append(f"""
            <div class="grp">
              <div class="keep">保留：{os.path.relpath(head, root)}
                <span class="s">{size_of(head)}</span></div>
              <div class="dup"><span style="color:{color}">重复 {len(rest)} 个，可省
                {human(sum(os.path.getsize(p) for p in rest if os.path.exists(p)))}</span>
                <ul>{items}</ul></div>
            </div>""")
        return ''.join(out) or '<p class="none">没有发现</p>'

    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>重复文件报告</title><style>
 body{{font-family:-apple-system,'Segoe UI','Microsoft YaHei',sans-serif;margin:0;
   background:#f6f7fb;color:#1f2430;line-height:1.6}}
 .wrap{{max-width:1000px;margin:0 auto;padding:30px 22px 60px}}
 h1{{font-size:24px;margin:0 0 4px}} .sub{{color:#667085;font-size:13px;margin-bottom:22px}}
 .card{{background:#fff;border:1px solid #e6e9f0;border-radius:10px;padding:18px 20px;margin-bottom:18px}}
 h2{{font-size:16px;margin:0 0 12px}}
 .stat{{display:flex;gap:26px;flex-wrap:wrap;margin-bottom:18px}}
 .stat div{{background:#fff;border:1px solid #e6e9f0;border-radius:10px;padding:14px 18px;min-width:150px}}
 .stat b{{display:block;font-size:22px;color:#1f2430}}
 .stat span{{color:#667085;font-size:12px}}
 .grp{{border-top:1px solid #f0f2f6;padding:12px 0}}
 .grp:first-child{{border-top:none}}
 .keep{{font-weight:600;font-size:13px;word-break:break-all}}
 .s{{color:#98a2b3;font-size:12px;font-weight:400;margin-left:6px}}
 .dup ul{{margin:6px 0 0;padding-left:20px;font-size:13px;color:#475467}}
 .none{{color:#98a2b3;font-size:13px}}
 .tip{{background:#f0f7ff;border:1px solid #cfe3ff;border-radius:8px;padding:12px 14px;
   font-size:13px;color:#1c4f8a}}
</style></head><body><div class="wrap">
<h1>重复文件报告</h1>
<div class="sub">扫描目录：{root}</div>

<div class="stat">
  <div><b>{len(exact_groups)}</b><span>组完全重复</span></div>
  <div><b>{human(exact_saved)}</b><span>完全重复可省</span></div>
  <div><b>{len(near_groups)}</b><span>组近似重复</span></div>
  <div><b>{human(near_saved)}</b><span>近似重复可省</span></div>
</div>

<div class="card"><h2>完全重复（内容一模一样）</h2>
{rows(exact_groups, '完全', '#db4437')}</div>

<div class="card"><h2>近似重复（同一张图被压缩/缩放/裁剪过）</h2>
{rows(near_groups, '近似', '#f4b400')}</div>

<div class="tip">
本工具<b>只移动、不删除</b>。默认 dry-run，必须显式加 <code>--apply</code> 才会真的搬文件，
搬走后原件仍在新目录里。近似重复是启发式判断，<b>动手前请人工确认报告</b>。
</div>
</div></body></html>"""
