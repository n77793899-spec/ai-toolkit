# -*- coding: utf-8 -*-
"""
数据报表生成器 —— 核心逻辑

把一张明细表（CSV/Excel）按维度汇总，算同比/环比，输出**自包含**的 HTML 报表
（图表用内联 SVG，不依赖任何外部 JS/CDN，断网也能看、发微信也不会丢图）。

刻意不做的事：
    · 不改你的原始数据（只读）
    · 不猜哪些列是数值 —— 汇总项必须显式指定，写错就报错
"""
import html as _html
import os
import re
from dataclasses import dataclass

import pandas as pd

AGGS = {'sum': '求和', 'mean': '平均', 'count': '计数', 'max': '最大', 'min': '最小', 'nunique': '去重计数'}


class ReportError(Exception):
    pass


def read_table(path):
    ext = os.path.splitext(path)[1].lower()
    if not os.path.exists(path):
        raise ReportError(f'文件不存在：{path}')
    try:
        if ext in ('.csv', '.tsv'):
            for enc in ('utf-8-sig', 'utf-8', 'gbk', 'gb18030'):
                try:
                    return pd.read_csv(path, sep='\t' if ext == '.tsv' else ',', encoding=enc)
                except UnicodeDecodeError:
                    continue
            raise ReportError(f'读不出编码：{path}')
        if ext in ('.xlsx', '.xlsm'):
            return pd.read_excel(path)
    except ReportError:
        raise
    except Exception as e:
        raise ReportError(f'读取失败：{type(e).__name__}: {e}')
    raise ReportError(f'不支持的格式：{ext}（支持 .csv/.tsv/.xlsx）')


def parse_metrics(spec):
    """把 '金额:sum,订单号:count' 解析成 [(列, 聚合)]，聚合名写错就报错。"""
    if not spec or not spec.strip():
        raise ReportError('必须指定 --metrics，例如 金额:sum,订单号:count')
    out = []
    for part in spec.split(','):
        part = part.strip()
        if not part:
            continue
        if ':' not in part:
            raise ReportError(f'汇总项格式应为 列名:聚合，例如 金额:sum；收到 {part!r}')
        col, _, agg = part.rpartition(':')
        agg = agg.strip().lower()
        if agg not in AGGS:
            raise ReportError(f'不支持的聚合方式 {agg!r}，可选：{"/".join(AGGS)}')
        out.append((col.strip(), agg))
    if not out:
        raise ReportError('没有解析出任何汇总项')
    return out


def aggregate(df, dims, metrics, top=20):
    """按维度汇总。返回 (结果表, 被丢掉的空值行数)。"""
    for c in dims + [m[0] for m in metrics]:
        if c not in df.columns:
            raise ReportError(f'表里没有列 {c!r}；实际列：{", ".join(map(str, df.columns))}')

    d = df.copy()
    for c in [m[0] for m in metrics]:
        if any(a in ('sum', 'mean', 'max', 'min') for cc, a in metrics if cc == c):
            conv = pd.to_numeric(d[c], errors='coerce')
            if conv.notna().sum() == 0:
                raise ReportError(f'列 {c!r} 没法转成数字，不能做 求和/平均')
            d[c] = conv

    before = len(d)
    d = d.dropna(subset=dims)
    dropped = before - len(d)
    if d.empty:
        raise ReportError('按这些维度分组后没有任何数据（维度列可能全是空值）')

    agg_map = {c: a for c, a in metrics}
    # 同一列有多种聚合时 pandas 需要不同名字，这里显式命名
    named = {}
    for col, agg in metrics:
        label = f'{col}({AGGS[agg]})'
        named.setdefault(col, []).append((label, agg))
    grouped = d.groupby(list(dims), dropna=False)
    frames = []
    for col, items in named.items():
        g = grouped[col]
        for label, agg in items:
            frames.append(getattr(g, agg)().rename(label))
    res = pd.concat(frames, axis=1).reset_index()
    sort_col = res.columns[-1]
    res = res.sort_values(sort_col, ascending=False).head(top).reset_index(drop=True)
    return res, dropped


def parse_period(df, date_col, freq='M'):
    """按日期列生成 期间 列，用于环比。freq: D/W/M。

    注意顺序：先按「日期是否有效」过滤，再转期间。
    反过来做的话，无效日期会留下 NaT/NaN 混进 _period，
    后面排序或转字符串就会炸（TypeError: '<' not supported float and str）。
    """
    if date_col not in df.columns:
        raise ReportError(f'表里没有日期列 {date_col!r}')
    d = pd.to_datetime(df[date_col], errors='coerce')
    bad = int(d.isna().sum())
    code = {'D': 'D', 'W': 'W', 'M': 'M'}.get(freq.upper(), 'M')
    keep = d.notna()
    out = df[keep].copy()
    out['_period'] = d[keep].dt.to_period(code).astype(str)
    return out, bad


def period_summary(df, date_col, value_col, freq='M'):
    """按期间汇总一个数值列，并算环比。返回 [(期间, 值, 环比%)]。"""
    d = df.copy()
    d[value_col] = pd.to_numeric(d[value_col], errors='coerce')
    g = d.groupby('_period')[value_col].sum().sort_index()
    out, prev = [], None
    for k, v in g.items():
        mom = None if (prev is None or prev == 0) else (v - prev) / prev * 100
        out.append((str(k), float(v), mom))
        prev = v
    return out


# ---------------- HTML ----------------
def _esc(s):
    return _html.escape(str(s))


def _fmt_cell(v):
    """表格里的数字统一加千分位、保留最多两位小数；其它原样转义。"""
    if isinstance(v, bool):
        return _esc(v)
    if isinstance(v, (int, float)):
        try:
            if float(v).is_integer():
                return f'{int(v):,}'
            return f'{v:,.2f}'
        except (ValueError, OverflowError):
            pass
    return _esc(v)


def _svg_bars(rows, value_idx, label_idx=0, width=760, bar_h=26, color='#2f6feb'):
    """横向条形图（内联 SVG，无需外部库）。"""
    if not rows:
        return '<p class="none">无数据</p>'
    vals = [abs(float(r[value_idx])) for r in rows]
    mx = max(vals) or 1.0
    left = 190
    chart_w = width - left - 90
    h = len(rows) * (bar_h + 8) + 10
    parts = [f'<svg viewBox="0 0 {width} {h}" width="100%" height="{h}" '
             f'xmlns="http://www.w3.org/2000/svg" role="img">']
    for i, r in enumerate(rows):
        y = i * (bar_h + 8) + 4
        v = float(r[value_idx])
        w = max(2, abs(v) / mx * chart_w)
        label = str(r[label_idx])
        if len(label) > 22:
            label = label[:21] + '…'
        parts.append(
            f'<text x="{left - 10}" y="{y + bar_h * 0.7}" text-anchor="end" '
            f'font-size="12" fill="#475467">{_esc(label)}</text>')
        parts.append(
            f'<rect x="{left}" y="{y}" width="{w:.1f}" height="{bar_h}" rx="4" '
            f'fill="{color}" opacity="0.85"/>')
        shown = f'{v:,.0f}' if abs(v) >= 100 else f'{v:,.2f}'.rstrip('0').rstrip('.')
        parts.append(
            f'<text x="{left + w + 6:.1f}" y="{y + bar_h * 0.7}" font-size="12" '
            f'fill="#344054">{_esc(shown)}</text>')
    parts.append('</svg>')
    return ''.join(parts)


def _svg_line(series, width=760, height=200, color='#0f9d58'):
    """折线图（期间趋势）。series: [(label, value, mom)]"""
    if len(series) < 2:
        return '<p class="none">期间少于 2 个，不出趋势图</p>'
    vals = [v for _, v, _ in series]
    mx, mn = max(vals), min(min(vals), 0)
    rng = (mx - mn) or 1.0
    pad_l, pad_r, pad_t, pad_b = 50, 20, 16, 34
    w, h = width - pad_l - pad_r, height - pad_t - pad_b
    pts = []
    for i, (_, v, _) in enumerate(series):
        x = pad_l + (i / (len(series) - 1)) * w
        y = pad_t + (1 - (v - mn) / rng) * h
        pts.append((x, y))
    poly = ' '.join(f'{x:.1f},{y:.1f}' for x, y in pts)
    dots = ''.join(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.5" fill="{color}"/>'
                   for x, y in pts)
    labels = ''
    step = max(1, len(series) // 8)
    for i, (lab, _, _) in enumerate(series):
        if i % step:
            continue
        x = pad_l + (i / (len(series) - 1)) * w
        labels += (f'<text x="{x:.1f}" y="{height - 12}" font-size="11" '
                   f'fill="#98a2b3" text-anchor="middle">{_esc(lab)}</text>')
    return (f'<svg viewBox="0 0 {width} {height}" width="100%" height="{height}" '
            f'xmlns="http://www.w3.org/2000/svg" role="img">'
            f'<line x1="{pad_l}" y1="{pad_t + h}" x2="{pad_l + w}" y2="{pad_t + h}" '
            f'stroke="#e6e9f0"/>'
            f'<polyline points="{poly}" fill="none" stroke="{color}" stroke-width="2.5"/>'
            f'{dots}{labels}</svg>')


def render_html(title, res, dims, value_labels, period_rows=None, dropped=0, src=''):
    head = ''.join(f'<th>{_esc(c)}</th>' for c in res.columns)
    body = ''
    for _, row in res.iterrows():
        cells = ''.join(f'<td>{_fmt_cell(row[c])}</td>' for c in res.columns)
        body += f'<tr>{cells}</tr>'

    rows_for_chart = []
    last_col = res.columns[-1]
    for _, row in res.iterrows():
        # 多维度时必须把每个维度都拼进标签，否则图表上会出现一串看起来重复的名字
        lab = ' · '.join(str(row[d]) for d in dims)
        rows_for_chart.append((lab, row[last_col]))
    chart = _svg_bars(rows_for_chart, value_idx=1, label_idx=0) if res.shape[0] else ''

    period_block, line = '', ''
    if period_rows:
        line = _svg_line(period_rows)
        prow = ''
        for p, v, mom in period_rows:
            m = '—' if mom is None else f'{mom:+.1f}%'
            cls = '' if mom is None or abs(mom) < 0.01 else ('up' if mom > 0 else 'down')
            prow += (f'<tr><td>{_esc(p)}</td><td>{v:,.2f}</td>'
                     f'<td class="{cls}">{m}</td></tr>')
        period_block = f"""
        <div class="card"><h2>期间趋势</h2>{line}
          <table class="mini"><tr><th>期间</th><th>合计</th><th>环比</th></tr>{prow}</table>
        </div>"""

    note = f'<div class="tip">有 {dropped} 行因维度列为空被跳过。</div>' if dropped else ''

    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>{_esc(title)}</title><style>
 body{{font-family:-apple-system,'Segoe UI','Microsoft YaHei',sans-serif;margin:0;
   background:#f6f7fb;color:#1f2430;line-height:1.6}}
 .wrap{{max-width:1080px;margin:0 auto;padding:30px 22px 60px}}
 h1{{font-size:24px;margin:0 0 4px}}
 .sub{{color:#667085;font-size:13px;margin-bottom:20px}}
 .card{{background:#fff;border:1px solid #e6e9f0;border-radius:10px;padding:18px 20px;
   margin-bottom:18px;overflow:auto}}
 h2{{font-size:16px;margin:0 0 12px}}
 table{{width:100%;border-collapse:collapse;font-size:13px}}
 th{{text-align:left;padding:9px 10px;border-bottom:2px solid #e6e9f0;color:#475467;
   white-space:nowrap;position:sticky;top:0;background:#fff}}
 td{{padding:9px 10px;border-bottom:1px solid #f2f4f8;white-space:nowrap}}
 tr:hover td{{background:#fafbfe}}
 table.mini{{margin-top:14px;max-width:460px}}
 .up{{color:#0f9d58}} .down{{color:#db4437}}
 .none{{color:#98a2b3;font-size:13px}}
 .tip{{background:#fffaeb;border:1px solid #fedf89;border-radius:8px;padding:10px 14px;
   font-size:13px;color:#7a5b00;margin-bottom:16px}}
</style></head><body><div class="wrap">
<h1>{_esc(title)}</h1>
<div class="sub">数据源：{_esc(src)}　·　维度：{'、'.join(dims)}　·　
指标：{'、'.join(value_labels)}</div>
{note}
<div class="card"><h2>按 {'、'.join(dims)} 汇总（Top {len(res)}）
 <span style="font-weight:400;color:#667085;font-size:13px">图中指标：{_esc(last_col)}</span></h2>
{chart}</div>
{period_block}
<div class="card"><h2>明细数据</h2>
<table><tr>{head}</tr>{body}</table></div>
</div></body></html>"""
