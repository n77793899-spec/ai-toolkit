# -*- coding: utf-8 -*-
"""离线单测：不联网，秒级跑完。全用内存里的 DataFrame 验证规则。"""
import os
import sys
import tempfile

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core

fails = []


def check(name, cond, extra=''):
    print(('  PASS  ' if cond else '  FAIL  ') + name + (f'   {extra}' if extra else ''))
    if not cond:
        fails.append(name)


def df(**kw):
    return pd.DataFrame(kw)


print('== 1. 列名清洗 ==')
d = pd.DataFrame([[1, 2]], columns=[' 订单号 ', '金额\n(元)'])
r = core.strip_headers(d)
check('去掉首尾空格', list(r.columns)[0] == '订单号', str(list(r.columns)))
check('去掉换行', list(r.columns)[1] == '金额(元)', str(list(r.columns)))

print('== 2. 正文里的重复表头 ==')
d = pd.DataFrame({'订单号': ['A1', '订单号', 'A2'], '金额': ['10', '金额', '20']})
r = core.drop_header_rows(d)
check('删掉混进来的表头行', len(r) == 2, str(r['订单号'].tolist()))

print('== 3. 全空行列 ==')
# 关键：真实数据里空单元格是空字符串（keep_default_na=False），不是 NaN。
# 早期版本用 dropna(how='all')，结果一个空行都删不掉 —— 这条要盯住。
d = pd.DataFrame({'a': ['1', '  ', ''], 'b': ['', '', ''], 'c': ['x', '  ', 'z']})
r = core.drop_empty(d)
check('删掉全空列 b', 'b' not in r.columns, str(list(r.columns)))
check('保留有值的列 a/c', list(r.columns) == ['a', 'c'], str(list(r.columns)))
check('删掉全空行', len(r) == 2, f'剩 {len(r)} 行：{r["a"].tolist()}')
check('纯空格的行也算空', '  ' not in r['a'].tolist(), str(r['a'].tolist()))

print('== 4. 不可见字符清理 ==')
d = pd.DataFrame({'x': [' 甲\u3000', '\u200b乙 ', '\xa0丙']})
r = core.tidy_values(d)
check('全角空格/零宽/nbsp 都清掉',
      r['x'].tolist() == ['甲', '乙', '丙'], str(r['x'].tolist()))

print('== 5. 转数字 ==')
d = pd.DataFrame({'金额': ['1,200.50', '300', ''], '编号': ['00123', '00456', '00789']})
r = core.convert_numeric(d, ['金额'])
check('千分位能转', float(r['金额'][0]) == 1200.50, str(r['金额'][0]))
r2 = core.convert_numeric(d, ['编号'])
check('纯数字列会转（并丢掉前导零，故默认不启用）',
      str(r2['编号'][0]) == '123', str(r2['编号'][0]))
d3 = pd.DataFrame({'混合': ['1', 'abc', '3']})
r3 = core.convert_numeric(d3, ['混合'])
check('有文本的列不硬转', r3['混合'].tolist() == ['1', 'abc', '3'], str(r3['混合'].tolist()))

print('== 6. 合并多表 ==')
a = pd.DataFrame({'订单号': ['A1'], '金额': ['10']})
b = pd.DataFrame({' 订单号 ': ['A2'], '客户': ['张三']})
ops = core.Operations()
r = core.merge_tables([a, b], ['一月.xlsx', '二月.xlsx'], ops=ops)
check('列取并集', set(r.columns) >= {'订单号', '金额', '客户'}, str(list(r.columns)))
check('缺的列补空', r.loc[1, '金额'] == '' or pd.isna(r.loc[1, '金额']),
      repr(r.loc[1, '金额']))
check('加了来源列', '来源文件' in r.columns)
check('来源正确', r['来源文件'].tolist() == ['一月.xlsx', '二月.xlsx'],
      str(r['来源文件'].tolist()))
check('行数 2', len(r) == 2)
check('操作流水有记录', '合并 2 张表' in str(ops), str(ops))

print('== 7. 去重 ==')
d = pd.DataFrame({'k': ['A', 'A', 'B'], 'v': ['1', '2', '3']})
ops = core.Operations()
r = core.dedup(d, ['k'], ops=ops)
check('按 k 去重后 2 行', len(r) == 2)
check('默认留第一条', r.iloc[0]['v'] == '1', str(r.iloc[0]['v']))
r2 = core.dedup(d, ['k'], keep='last')
check('keep=last 留最后一条', r2.iloc[0]['v'] == '2', str(r2.iloc[0]['v']))
try:
    core.dedup(d, ['不存在的列'])
    check('不存在的列要报错', False)
except core.TableError:
    check('不存在的列要报错', True)

print('== 8. 只找重复不删 ==')
d = pd.DataFrame({'k': ['A', 'A', 'B'], 'v': ['1', '2', '3']})
r = core.find_dups(d, ['k'])
check('找出 2 条重复', len(r) == 2, str(len(r)))
check('原表没被改', len(d) == 3)

print('== 9. 按列拆分 ==')
tmp = tempfile.mkdtemp(prefix='tbl_')
d = pd.DataFrame({'部门': ['销售', '技术', '销售'], '姓名': ['甲', '乙', '丙']})
res = core.split_by_column(d, '部门', os.path.join(tmp, 'out'))
check('拆成 2 个文件', len(res) == 2, str([r[0] for r in res]))
check('文件真的生成了', all(os.path.exists(r[1]) for r in res))
sales = [r for r in res if r[0] == '销售'][0]
check('销售组 2 行', sales[2] == 2, str(sales[2]))

d2 = pd.DataFrame({'客户': ['A/B', 'C:D'], 'n': ['1', '2']})
res2 = core.split_by_column(d2, '客户', os.path.join(tmp, 'out2'))
check('文件名里的非法字符被替换',
      all('/' not in os.path.basename(r[1]) and ':' not in os.path.basename(r[1])
          for r in res2), str([os.path.basename(r[1]) for r in res2]))

print('== 10. 两表对账 ==')
A = pd.DataFrame({'订单号': ['1', '2', '3'], '金额': ['10', '20', '30']})
B = pd.DataFrame({'订单号': ['2', '3', '4'], '金额': ['20', '99', '40']})
ops = core.Operations()
only_a, only_b, changed = core.diff_tables(A, B, ['订单号'], ops)
check('只在 A：订单 1', only_a['订单号'].tolist() == ['1'], str(only_a['订单号'].tolist()))
check('只在 B：订单 4', only_b['订单号'].tolist() == ['4'], str(only_b['订单号'].tolist()))
check('值不同：订单 3 的金额', len(changed) == 1 and changed.iloc[0]['列名'] == '金额',
      str(changed.to_dict('records')))
check('差异里 A/B 值都在',
      changed.iloc[0]['A表'] == '30' and changed.iloc[0]['B表'] == '99',
      str(changed.iloc[0].to_dict()))

print('== 11. 前导零必须保住（最经典的数据事故）==')
p = os.path.join(tmp, 'lead.csv')
with open(p, 'w', encoding='utf-8-sig') as fh:
    fh.write('订单号,金额\n00123,100\n00045,200\n')
d = core.read_table(p)
check('CSV 前导零原样保留', d['订单号'].tolist() == ['00123', '00045'],
      str(d['订单号'].tolist()))

px = os.path.join(tmp, 'lead.xlsx')
core.write_table(pd.DataFrame({'订单号': ['00123'], '金额': ['100']}), px)
dx = core.read_table(px)
check('xlsx 往返后前导零仍在', dx['订单号'].tolist() == ['00123'],
      str(dx['订单号'].tolist()))

print('== 12. 异常输入 ==')
try:
    core.read_table(os.path.join(tmp, 'x.txt'))
    check('不支持的格式要报错', False)
except core.TableError:
    check('不支持的格式要报错', True)
try:
    core.read_table(os.path.join(tmp, '不存在.xlsx'))
    check('文件不存在要报错', False)
except core.TableError:
    check('文件不存在要报错', True)

import shutil
shutil.rmtree(tmp, ignore_errors=True)

print()
if fails:
    print(f'❌ {len(fails)} 项失败：' + '、'.join(fails))
    sys.exit(1)
print('✅ 全部通过')
