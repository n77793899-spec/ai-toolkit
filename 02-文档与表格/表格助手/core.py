# -*- coding: utf-8 -*-
"""
表格批量助手 —— 核心逻辑

处理中小企业/个人最常遇到的几类表格苦活：
    合并多表 · 按列去重 · 按列拆分 · 清洗脏数据 · 两表对账

设计上刻意遵守两条：
    1. 所有值默认按「文本」读写。订单号 00123、身份证号、长数字编码一旦被
       转成数字，前导零会丢、超过 15 位的尾数会被抹成 0 —— 这是最经典的数据事故。
       需要真数字时显式传 convert_numeric=True。
    2. 不静默改数据。做了什么（删了几行、补了哪些列）都记在 Operations 里，
       让使用者能看见。
"""
import os
import re
from dataclasses import dataclass, field

import pandas as pd

SUPPORTED = ('.xlsx', '.xlsm', '.csv', '.tsv')


class TableError(Exception):
    """给使用者看的错误，消息本身就是提示。"""


@dataclass
class Operations:
    """操作流水，最后打印给使用者看。"""
    lines: list = field(default_factory=list)

    def add(self, msg):
        self.lines.append(msg)

    def __str__(self):
        return '\n'.join('  · ' + s for s in self.lines)


# ---------------- 读写 ----------------
def read_table(path, sheet=0):
    """读 xlsx/csv，**全部按文本**读，保住前导零和长数字。"""
    ext = os.path.splitext(path)[1].lower()
    if ext not in SUPPORTED:
        raise TableError(f'不支持的格式：{ext}（支持 {", ".join(SUPPORTED)}）')
    if not os.path.exists(path):
        raise TableError(f'文件不存在：{path}')

    if ext in ('.csv', '.tsv'):
        sep = '\t' if ext == '.tsv' else ','
        for enc in ('utf-8-sig', 'utf-8', 'gbk', 'gb18030'):
            try:
                return pd.read_csv(path, dtype=str, sep=sep, encoding=enc,
                                   keep_default_na=False)
            except UnicodeDecodeError:
                continue
            except pd.errors.EmptyDataError:
                return pd.DataFrame()
        raise TableError(f'无法识别编码：{path}（试过 utf-8 / gbk / gb18030）')

    try:
        return pd.read_excel(path, sheet_name=sheet, dtype=str, keep_default_na=False)
    except Exception as e:
        raise TableError(f'读取失败：{os.path.basename(path)} → {type(e).__name__}: {e}')


def write_table(df, path, ops=None):
    """写回文件。xlsx 会顺手把列宽调开，省得每次打开都是 ####。"""
    ext = os.path.splitext(path)[1].lower()
    os.makedirs(os.path.dirname(os.path.abspath(path)) or '.', exist_ok=True)
    if ext in ('.csv', '.tsv'):
        df.to_csv(path, index=False, encoding='utf-8-sig',
                  sep='\t' if ext == '.tsv' else ',')
    elif ext in ('.xlsx', '.xlsm'):
        with pd.ExcelWriter(path, engine='openpyxl') as w:
            df.to_excel(w, index=False, sheet_name='结果')
            ws = w.sheets['结果']
            for i, col in enumerate(df.columns, 1):
                width = max([len(str(col))] +
                            [len(str(v)) for v in df[col].head(200)])
                ws.column_dimensions[ws.cell(1, i).column_letter].width = \
                    min(48, max(8, width * 1.3))
    else:
        raise TableError(f'不支持的导出格式：{ext}')
    if ops is not None:
        ops.add(f'已写出 {os.path.basename(path)}（{len(df)} 行 × {len(df.columns)} 列）')


# ---------------- 清洗 ----------------
def strip_headers(df):
    """去掉列名的首尾空格、换行、全角空格。合并时列名不一致多半是这个原因。"""
    df = df.copy()
    df.columns = [re.sub(r'\s+', '', str(c).replace('\u3000', ' ')).strip()
                  for c in df.columns]
    return df


def drop_header_rows(df, ops=None):
    """删掉正文里重复出现的表头行 —— 多表纵向拼接后最常见的一类脏数据。"""
    if df.empty:
        return df
    cols = list(df.columns)
    mask = pd.Series(False, index=df.index)
    for c in cols:
        mask |= df[c].astype(str).str.strip() == str(c).strip()
    n = int(mask.sum())
    if n and ops:
        ops.add(f'删掉 {n} 行混在正文里的表头')
    return df[~mask]


def drop_empty(df, ops=None):
    """删全空行 + 全空列。

    注意：读表时用的是 keep_default_na=False，空单元格是空字符串而不是 NaN，
    所以不能用 dropna(how='all') —— 那样一个空行都删不掉。必须按「去空格后为空」判断。
    """
    before = len(df)
    df = df.replace(r'^\s*$', '', regex=True)
    if len(df.columns):
        blank_row = (df.astype(str).apply(lambda s: s.str.strip() == '')).all(axis=1)
        df = df[~blank_row]
        keep = [c for c in df.columns if (df[c].astype(str).str.strip() != '').any()]
    else:
        keep = []
    dropped_cols = [c for c in df.columns if c not in keep]
    df = df[keep]
    if ops:
        if len(df) != before:
            ops.add(f'删掉 {before - len(df)} 个全空行')
        if dropped_cols:
            ops.add(f'删掉 {len(dropped_cols)} 个全空列：{", ".join(map(str, dropped_cols))}')
    return df


def tidy_values(df, ops=None):
    """去首尾空格、全角空格、不间断空格、零宽字符。"""
    df = df.copy()
    for c in df.columns:
        df[c] = (df[c].astype(str)
                 .str.replace('\u3000', ' ', regex=False)
                 .str.replace('\xa0', ' ', regex=False)
                 .str.replace('\u200b', '', regex=False)
                 .str.strip())
    if ops:
        ops.add('已清理单元格首尾空格/不可见字符')
    return df


def convert_numeric(df, cols=None, ops=None):
    """把指定列（默认全部）转成真数字。只转「整列都能转」的，转不了的保持原样。"""
    df = df.copy()
    cols = cols or list(df.columns)
    for c in cols:
        if c not in df.columns:
            continue
        s = df[c].astype(str).str.replace(',', '', regex=False).str.strip()
        num = pd.to_numeric(s, errors='coerce')
        blank = s == ''
        if ((num.notna()) | blank).all() and (num.notna().any()):
            df[c] = num.where(~blank, None)
            if ops:
                ops.add(f'列「{c}」已转成数字')
    return df


# ---------------- 合并 ----------------
def align_columns(frames, ops=None):
    """把多张表的列名对齐成并集，缺的列补空。"""
    allcols = []
    for f in frames:
        for c in f.columns:
            if c not in allcols:
                allcols.append(c)
    fixed = []
    for i, f in enumerate(frames, 1):
        missing = [c for c in allcols if c not in f.columns]
        if missing and ops:
            ops.add(f'第 {i} 张表缺 {len(missing)} 列，已补空：{", ".join(map(str, missing))}')
        fixed.append(f.reindex(columns=allcols))
    return allcols, fixed


def merge_tables(frames, labels=None, source_col='来源文件',
                 add_source=True, ops=None):
    """纵向合并多张表，列名取并集。"""
    if not frames:
        raise TableError('没有可合并的表')
    frames = [strip_headers(f) for f in frames]
    cols, fixed = align_columns(frames, ops)
    parts = []
    for i, f in enumerate(fixed):
        f = f.copy()
        if add_source:
            name = labels[i] if labels and i < len(labels) else f'表{i + 1}'
            f[source_col] = name
        parts.append(f)
    out = pd.concat(parts, ignore_index=True, sort=False)
    out = drop_header_rows(out, ops)
    if ops:
        ops.add(f'合并 {len(frames)} 张表 → {len(out)} 行')
    return out


# ---------------- 去重 ----------------
def dedup(df, keys=None, keep='first', ops=None):
    """按指定列去重。keys 为空则整行完全一致才算重复。

    列名写错必须报错。以前这里会静默把不存在的列过滤掉，结果变成「按整行去重」，
    使用者以为按订单号去重了，其实没有 —— 这种静默给错结果比直接报错危险得多。
    """
    keys = [k for k in (keys or []) if str(k).strip()]
    for k in keys:
        if k not in df.columns:
            raise TableError(f'找不到用于去重的列：{k}')
    before = len(df)
    out = df.drop_duplicates(subset=(keys or None), keep=keep, ignore_index=True)
    if ops:
        ops.add(f'按「{"、".join(keys) if keys else "整行"}」去重：'
                f'{before - len(out)} 行被移除，剩 {len(out)} 行')
    return out


def find_dups(df, keys=None):
    """只找出重复行（不去重），方便人工判断保留哪条。"""
    keys = keys or list(df.columns)
    for k in keys:
        if k not in df.columns:
            raise TableError(f'找不到列：{k}')
    mask = df.duplicated(subset=keys, keep=False)
    return df[mask].sort_values(by=keys)


# ---------------- 拆分 ----------------
def split_by_column(df, col, outdir, prefix='', ops=None):
    """按某列的值把一个表拆成多个文件。返回 [(值, 路径, 行数)]。"""
    if col not in df.columns:
        raise TableError(f'找不到列：{col}')
    outdir = os.path.abspath(outdir)
    os.makedirs(outdir, exist_ok=True)
    result = []
    ext = '.xlsx'
    for val, part in df.groupby(df[col], sort=True):
        safe = re.sub(r'[\\/:*?"<>|]', '_', str(val)).strip() or '空值'
        path = os.path.join(outdir, f'{prefix}{safe}{ext}')
        write_table(part, path)
        result.append((str(val), path, len(part)))
    if ops:
        ops.add(f'按「{col}」拆成 {len(result)} 个文件 → {outdir}')
    return result


# ---------------- 对账 ----------------
def diff_tables(a, b, keys, ops=None):
    """两表对账。返回 (只在A、只在B、两边都有但值不同)。

    keys 是用于匹配的键列（如订单号）；非键列逐列比较。

    两种情形分开处理，因为语义不同：
      · 两边键都唯一 → 逐列精确比较，能指出「哪一列的哪一格不同」
      · 任一边键有重复（一单多行明细很常见）→ 比较该键下所有行的值集合，
        按「整行」报告。此时不能逐格比，否则会把 A 的 2 行和 B 的 2 行错位配平。
    """
    for k in keys:
        if k not in a.columns:
            raise TableError(f'A 表缺少键列：{k}')
        if k not in b.columns:
            raise TableError(f'B 表缺少键列：{k}')

    A, B = a.copy(), b.copy()
    for d in (A, B):
        d['_k'] = d[keys].astype(str).agg('|'.join, axis=1)

    ka, kb = set(A['_k']), set(B['_k'])
    only_a = A[~A['_k'].isin(kb)].drop(columns=['_k']).reset_index(drop=True)
    only_b = B[~B['_k'].isin(ka)].drop(columns=['_k']).reset_index(drop=True)

    cmp_cols = [c for c in A.columns
                if c not in keys and c != '_k' and c in B.columns]
    common = sorted(ka & kb)
    cols = keys + ['列名', 'A表', 'B表']

    dup = A['_k'].duplicated().any() or B['_k'].duplicated().any()

    if not dup:
        ai, bi = A.set_index('_k'), B.set_index('_k')
        rows = []
        for k in common:
            for c in cmp_cols:
                va = str(ai.at[k, c]).strip()
                vb = str(bi.at[k, c]).strip()
                if va != vb:
                    rows.append({**dict(zip(keys, str(k).split('|'))),
                                 '列名': c, 'A表': va, 'B表': vb})
        changed = pd.DataFrame(rows, columns=cols)
        mode = '逐列比较'
    else:
        def sig_map(d):
            out = {}
            for k, g in d.groupby('_k', sort=False):
                try:
                    rowsig = sorted('、'.join(str(x).strip() for x in rec)
                                    for rec in g[cmp_cols].values)
                except TypeError:
                    rowsig = []
                out[k] = ' | '.join(rowsig)
            return out

        sa, sb = sig_map(A), sig_map(B)
        rows = []
        for k in common:
            if sa.get(k) != sb.get(k):
                rows.append({**dict(zip(keys, str(k).split('|'))),
                             '列名': '整行',
                             'A表': (sa.get(k) or '')[:300],
                             'B表': (sb.get(k) or '')[:300]})
        changed = pd.DataFrame(rows, columns=cols)
        mode = '整行集合比较（键有重复）'

    if ops:
        ops.add(f'对账（键：{"、".join(keys)}，{mode}）：'
                f'只在 A {len(only_a)} 行、只在 B {len(only_b)} 行、差异 {len(changed)} 处')
        if cmp_cols:
            ops.add(f'参与比较的列：{"、".join(cmp_cols)}')
        else:
            ops.add('两表没有共同的可比较列（只有键列），仅比对了键的存在性')
    return only_a, only_b, changed
