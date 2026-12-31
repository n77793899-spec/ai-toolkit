# -*- coding: utf-8 -*-
"""离线单测：不联网。"""
import os
import shutil
import sys
import tempfile

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core

fails = []
TMP = tempfile.mkdtemp(prefix='rep_')


def check(name, cond, extra=''):
    print(('  PASS  ' if cond else '  FAIL  ') + name + (f'   {extra}' if extra else ''))
    if not cond:
        fails.append(name)


print('== 1. 汇总项解析 ==')
m = core.parse_metrics('金额:sum,订单号:count')
check('解析出 2 项', m == [('金额', 'sum'), ('订单号', 'count')], str(m))
check('聚合名大小写不敏感', core.parse_metrics('x:SUM') == [('x', 'sum')])
for bad, why in [('金额', '缺冒号'), ('金额:avg', '不支持的聚合'), ('', '空串')]:
    try:
        core.parse_metrics(bad)
        check(f'{why}要报错', False)
    except core.ReportError:
        check(f'{why}要报错', True)

print('== 2. 聚合计算 ==')
df = pd.DataFrame({
    '部门': ['A', 'A', 'B', 'B', 'C', None],
    '金额': [10.0, 20.0, 5.0, 5.0, 100.0, 999.0],
    '订单号': ['o1', 'o2', 'o3', 'o4', 'o5', 'o6'],
})
res, dropped = core.aggregate(df, ['部门'], [('金额', 'sum'), ('订单号', 'count')])
check('空维度行被跳过并计数', dropped == 1, str(dropped))
check('分组数 3', len(res) == 3, str(len(res)))
a_row = res[res['部门'] == 'A'].iloc[0]
check('A 金额求和 = 30', a_row['金额(求和)'] == 30, str(a_row.to_dict()))
check('A 订单数 = 2', a_row['订单号(计数)'] == 2, str(a_row.to_dict()))
check('空维度那 999 没算进去',
      abs(res['金额(求和)'].sum() - 140) < 1e-6, str(res['金额(求和)'].sum()))
check('按最后一个指标降序',
      res['订单号(计数)'].iloc[0] >= res['订单号(计数)'].iloc[-1])

res2, _ = core.aggregate(df.dropna(subset=['部门']), ['部门'], [('金额', 'mean')])
check('平均值正确', res2[res2['部门'] == 'B']['金额(平均)'].iloc[0] == 5.0,
      str(res2.to_dict('records')))

res3, _ = core.aggregate(df.dropna(subset=['部门']), ['部门'], [('订单号', 'nunique')])
check('去重计数可用', res3['订单号(去重计数)'].tolist() == [2, 2, 1],
      str(res3['订单号(去重计数)'].tolist()))

res4, _ = core.aggregate(df.dropna(subset=['部门']), ['部门'], [('金额', 'sum')], top=2)
check('top 限制生效', len(res4) == 2, str(len(res4)))

try:
    core.aggregate(df, ['不存在的列'], [('金额', 'sum')])
    check('维度列不存在要报错', False)
except core.ReportError:
    check('维度列不存在要报错', True)

bad = pd.DataFrame({'部门': ['A'], '金额': ['不是数字']})
try:
    core.aggregate(bad, ['部门'], [('金额', 'sum')])
    check('求和遇到非数字列要报错', False)
except core.ReportError as e:
    check('求和遇到非数字列要报错', '没法转成数字' in str(e), str(e))

print('== 3. 期间解析 ==')
d = pd.DataFrame({'日期': ['2026-01-05', '2026-01-20', '2026-02-03', '坏日期'],
                  '金额': [1, 2, 3, 4]})
p, bad_n = core.parse_period(d, '日期', 'M')
check('坏日期被跳过并计数', bad_n == 1, str(bad_n))
check('按月归到 2 个月', sorted(p['_period'].unique().tolist()) == ['2026-01', '2026-02'],
      str(sorted(p['_period'].unique().tolist())))
pw, _ = core.parse_period(d, '日期', 'W')
check('按周能解析', len(pw['_period'].unique()) >= 2, str(pw['_period'].unique().tolist()))

try:
    core.parse_period(d, '没有这列')
    check('日期列不存在要报错', False)
except core.ReportError:
    check('日期列不存在要报错', True)

print('== 4. 环比 ==')
d2 = pd.DataFrame({'日期': ['2026-01-01', '2026-02-01', '2026-03-01'],
                   '金额': [100, 150, 75]})
p2, _ = core.parse_period(d2, '日期', 'M')
rows = core.period_summary(p2, '日期', '金额', 'M')
check('3 个期间', len(rows) == 3, str(rows))
check('第一个期间无环比', rows[0][2] is None, str(rows[0]))
check('100→150 = +50%', abs(rows[1][2] - 50.0) < 1e-6, str(rows[1]))
check('150→75 = -50%', abs(rows[2][2] + 50.0) < 1e-6, str(rows[2]))

dz = pd.DataFrame({'日期': ['2026-01-01', '2026-02-01'], '金额': [0, 10]})
pz, _ = core.parse_period(dz, '日期', 'M')
rz = core.period_summary(pz, '日期', '金额', 'M')
check('上期为 0 时环比给 None 而不是除零', rz[1][2] is None, str(rz[1]))

print('== 5. HTML 报告 ==')
html = core.render_html('测试报表', res, ['部门'], ['金额(求和)', '订单号(计数)'],
                        None, dropped=1, src='x.csv')
check('是完整 HTML', html.startswith('<!doctype html>') and html.rstrip().endswith('</html>'))
check('含标题', '测试报表' in html)
check('含明细表头', '金额(求和)' in html)
check('含数值', '30' in html or '100' in html)
check('含空值提示', '因维度列为空被跳过' in html)
check('含内联 SVG 图表', '<svg' in html and '<rect' in html)
check('不引用任何外部资源（断网可看）',
      'http://' not in html.replace('http://www.w3.org/2000/svg', '')
      and 'https://' not in html)
check('无曲线时不画折线', '<polyline' not in html)

html2 = core.render_html('报表', res, ['部门'], ['金额(求和)'],
                         period_rows=[('2026-01', 100, None), ('2026-02', 150, 50.0)],
                         dropped=0, src='x.csv')
check('有期间数据时出折线', '<polyline' in html2)
check('环比显示为正号百分比', '+50.0%' in html2)

print('== 6. XSS/转义 ==')
evil = pd.DataFrame({'部门': ['<script>alert(1)</script>'], '金额': [1]})
res_e, _ = core.aggregate(evil, ['部门'], [('金额', 'sum')])
html_e = core.render_html('t', res_e, ['部门'], ['金额(求和)'])
check('HTML 特殊字符被转义', '<script>alert(1)</script>' not in html_e
      and '&lt;script&gt;' in html_e)

print('== 7. 读文件 ==')
csv_p = os.path.join(TMP, 'a.csv')
pd.DataFrame({'部门': ['甲'], '金额': [1]}).to_csv(csv_p, index=False, encoding='gbk')
check('GBK CSV 能读', len(core.read_table(csv_p)) == 1)
x_p = os.path.join(TMP, 'a.xlsx')
pd.DataFrame({'部门': ['甲'], '金额': [1]}).to_excel(x_p, index=False)
check('xlsx 能读', len(core.read_table(x_p)) == 1)
try:
    core.read_table(os.path.join(TMP, 'a.txt'))
    check('不支持的格式要报错', False)
except core.ReportError:
    check('不支持的格式要报错', True)
try:
    core.read_table(os.path.join(TMP, 'nope.csv'))
    check('文件不存在要报错', False)
except core.ReportError:
    check('文件不存在要报错', True)

shutil.rmtree(TMP, ignore_errors=True)

print()
if fails:
    print(f'❌ {len(fails)} 项失败：' + '、'.join(fails))
    sys.exit(1)
print('✅ 全部通过')
