# -*- coding: utf-8 -*-
"""
备份 / 校验 / 恢复 —— 核心逻辑

做三件事，都只读源目录、只往备份目录或目标目录**复制**，从不删除任何文件：

    backup   整目录复制 + 全量哈希 + 生成清单（_manifest.json）
    verify   拿清单核对另一份目录，报缺失/改动/多余
    restore  把备份里**缺失或已改动**的文件补回去（默认 dry-run）

为什么不用「压缩包」：压完看不见内容，恢复要解压，出问题还得重来。
用镜像目录 + 清单，能直接 diff、能只补损坏的那几个文件。
"""
import hashlib
import json
import os
import shutil
from datetime import datetime

MANIFEST = '_manifest.json'
CONFLICT_TAG = '.冲突备份_'


class BackupError(Exception):
    pass


def sha256(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        while True:
            b = fh.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _excluded(rel, exclude):
    if not exclude:
        return False
    r = rel.replace('/', '\\').lower()
    return any(e.replace('/', '\\').strip().lower() in r
               for e in exclude if e.strip())


def snapshot(root, exclude=None, progress=None):
    """生成 {相对路径: {size, sha256}}。"""
    if not os.path.isdir(root):
        raise BackupError(f'目录不存在：{root}')
    out = {}
    n = 0
    for dp, _, fs in os.walk(root):
        for f in sorted(fs):
            p = os.path.join(dp, f)
            rel = os.path.relpath(p, root)
            if rel == MANIFEST or _excluded(rel, exclude):
                continue
            try:
                st = os.stat(p)
            except OSError:
                continue
            out[rel] = {'size': st.st_size, 'sha256': sha256(p)}
            n += 1
            if progress and n % 200 == 0:
                progress(f'已哈希 {n} 个文件')
    return out


def human(n):
    for u in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or u == 'GB':
            return f'{n:.1f} {u}' if u != 'B' else f'{n} B'
        n /= 1024
    return f'{n:.1f} GB'


def backup(src, to_dir, label=None, exclude=None, progress=None):
    """复制整目录并写清单。返回 (备份路径, 清单, 统计)。"""
    if not os.path.isdir(src):
        raise BackupError(f'源目录不存在：{src}')
    name = label or os.path.basename(os.path.abspath(src))
    stamp = f'{datetime.now():%Y%m%d_%H%M}'
    dst = os.path.join(to_dir, f'{name}_{stamp}')
    if os.path.exists(dst):
        raise BackupError(f'备份目录已存在，为避免覆盖已中止：{dst}')

    os.makedirs(to_dir, exist_ok=True)
    if progress:
        progress(f'复制 {src} → {dst}')
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns(
        *[e.strip() for e in (exclude or []) if e.strip()]) if exclude else None)

    if progress:
        progress('校验文件数与内容哈希…')
    man_src = snapshot(src, exclude, progress)
    man_dst = snapshot(dst, None, None)
    man_src = {k: v for k, v in man_src.items() if k != MANIFEST}

    missing = sorted(set(man_src) - set(man_dst))
    size_diff = [k for k in man_src if k in man_dst and man_src[k]['size'] != man_dst[k]['size']]
    hash_diff = [k for k in man_src
                 if k in man_dst and man_src[k]['sha256'] != man_dst[k]['sha256']]
    if missing or size_diff or hash_diff:
        raise BackupError(
            f'备份校验不通过：缺失 {len(missing)}、大小不符 {len(size_diff)}、'
            f'内容不符 {len(hash_diff)}（目录保留在 {dst}，可人工检查）')

    manifest = {
        'source': os.path.abspath(src),
        'created': f'{datetime.now():%Y-%m-%d %H:%M:%S}',
        'exclude': list(exclude or []),
        'files': man_src,
    }
    mpath = os.path.join(dst, MANIFEST)
    with open(mpath, 'w', encoding='utf-8') as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=1)

    total = sum(v['size'] for v in man_src.values())
    stats = {'files': len(man_src), 'bytes': total,
             'missing': len(missing), 'size_diff': len(size_diff),
             'hash_diff': len(hash_diff)}
    return dst, mpath, stats


def load_manifest(path):
    """path 可以是清单文件，也可以是备份目录。

    目录里没有 _manifest.json 时，**现场给这个目录做一份快照当参考**。
    这样任何「镜像目录」（哪怕不是用本工具做的备份）都能拿来核对，
    不必先补清单。
    """
    if os.path.isdir(path):
        mpath = os.path.join(path, MANIFEST)
        if not os.path.exists(mpath):
            files = snapshot(path)
            return {'source': os.path.abspath(path),
                    'created': '(无清单，按目录内容现场计算)',
                    'exclude': [], 'files': files}
        path = mpath
    if not os.path.exists(path):
        raise BackupError(f'找不到清单：{path}')
    with open(path, encoding='utf-8') as fh:
        return json.load(fh)


def compare(manifest, target, exclude=None):
    """核对目标目录相对清单的差异：缺什么、改了什么、多了什么。"""
    if not os.path.isdir(target):
        raise BackupError(f'目标目录不存在：{target}')
    files = manifest['files']
    missing, changed, extra = [], [], []

    for rel, meta in files.items():
        p = os.path.join(target, rel)
        if not os.path.exists(p):
            missing.append(rel)
            continue
        try:
            if os.path.getsize(p) != meta['size'] or sha256(p) != meta['sha256']:
                changed.append(rel)
        except OSError:
            missing.append(rel)

    for dp, _, fs in os.walk(target):
        for f in fs:
            p = os.path.join(dp, f)
            rel = os.path.relpath(p, target)
            if rel == MANIFEST or rel in files:
                continue
            if _excluded(rel, exclude):
                continue
            # 恢复时自动留下的冲突副本不算「目标多出来的文件」，
            # 否则每次 verify 都会把它们当噪声报一遍
            if CONFLICT_TAG in f:
                continue
            extra.append(rel)

    return {'missing': sorted(missing), 'changed': sorted(changed),
            'extra': sorted(extra)}


def restore(manifest, backup_dir, target, apply=False, progress=None, exclude=None):
    """把缺失/改动的文件从备份补到目标。**不删除**目标里多出来的文件。

    冲突处理：如果目标里某个文件已被改动，直接覆盖成备份版本（这正是"恢复"的含义），
    但覆盖前会把原文件另存为 `<name>.冲突备份_<时间>`，避免又丢一份数据。
    """
    ex = list(exclude or []) + list(manifest.get('exclude') or [])
    diff = compare(manifest, target, exclude=ex)
    todo = [('缺失', r) for r in diff['missing']] + [('改动', r) for r in diff['changed']]
    done = []
    if not apply:
        return todo, done, diff

    stamp = f'{datetime.now():%Y%m%d_%H%M%S}'
    for kind, rel in todo:
        src = os.path.join(backup_dir, rel)
        dst = os.path.join(target, rel)
        if not os.path.exists(src):
            if progress:
                progress(f'备份里也没有，跳过：{rel}')
            continue
        # 同一路径时 copy2 会抛 SameFileError —— 多半是把备份目录当成目标传进来了
        if os.path.abspath(src) == os.path.abspath(dst):
            if progress:
                progress(f'跳过（备份与目标是同一份）：{rel}')
            continue
        os.makedirs(os.path.dirname(dst) or target, exist_ok=True)
        if kind == '改动' and os.path.exists(dst):
            keep = dst + f'{CONFLICT_TAG}{stamp}'
            shutil.copy2(dst, keep)
            if progress:
                progress(f'原文件已另存为 {os.path.basename(keep)}')
        shutil.copy2(src, dst)
        done.append((kind, rel))
        if progress:
            progress(f'[{"恢复" if kind == "缺失" else "覆盖"}] {rel}')
    return todo, done, diff
