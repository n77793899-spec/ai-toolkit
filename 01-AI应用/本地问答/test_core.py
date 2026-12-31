# -*- coding: utf-8 -*-
"""离线单测：不联网、不调模型，只测纯逻辑部分。"""
import os
import sys
import tempfile

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core

fails = []
TMP = tempfile.mkdtemp(prefix='qa_')


def check(name, cond, extra=''):
    print(('  PASS  ' if cond else '  FAIL  ') + name + (f'   {extra}' if extra else ''))
    if not cond:
        fails.append(name)


print('== 1. 地址解析（OLLAMA_HOST 是 Ollama 自己的变量，容易撞）==')
os.environ.pop('QA_OLLAMA', None)
os.environ['OLLAMA_HOST'] = '0.0.0.0:11434'
check('无协议时补 http://', core._resolve_base().startswith('http://'),
      core._resolve_base())
check('0.0.0.0 换成 127.0.0.1（0.0.0.0 是监听地址，连不上）',
      '0.0.0.0' not in core._resolve_base(), core._resolve_base())
os.environ['QA_OLLAMA'] = 'http://192.168.1.5:12345'
check('自己的 QA_OLLAMA 优先', core._resolve_base() == 'http://192.168.1.5:12345',
      core._resolve_base())
os.environ.pop('QA_OLLAMA', None)

print('== 2. 切块 ==')
text = '\n'.join([f'第{i}段内容。这是测试句子，用来凑长度。' for i in range(1, 41)])
chunks = core.chunk_text(text, size=200, overlap=40)
check('切出多块', len(chunks) > 3, str(len(chunks)))
check('单块不超过 size 太多', max(len(c) for c, _ in chunks) < 400,
      str(max(len(c) for c, _ in chunks)))
check('偏移是递增的', all(chunks[i][1] <= chunks[i + 1][1]
                          for i in range(len(chunks) - 1)))
check('块内容非空', all(c.strip() for c, _ in chunks))

t2 = '只有一句话。'
c2 = core.chunk_text(t2, size=500, overlap=50)
check('短文本只出一块', len(c2) == 1, str(c2))
check('空文本不出块', core.chunk_text('   \n\n  ', size=100, overlap=10) == [])

print('== 3. 行号换算 ==')
text3 = 'aaa\nbbb\nccc\nddd'
check('首行是 1', core._line_of(text3, 0) == 1)
check('第 3 行位置正确', core._line_of(text3, text3.index('ccc')) == 3)

print('== 4. 分词（中文二元组 + 英文整词）==')
tk = core.tokens('报销Invoice2026合规')
check('英文数字保留整词', 'invoice2026' in tk, str(tk))
tk2 = core.tokens('报销合规')
check('中文连续段出二元组', tk2 == ['报销', '销合', '合规'], str(tk2))
check('单字中文保留', core.tokens('好') == ['好'], str(core.tokens('好')))

print('== 5. 词法检索：相关文档必须排前面 ==')
docs = [
    '报销需要提供发票原件和行程单，缺一不可。',
    '年假按工龄计算，满一年享五天。',
    '住宿标准按城市分类，一类城市上限五百元。',
]
idf, vecs, N = core.build_lexical(docs)
s = core.lexical_scores('报销要拿什么材料', idf, vecs)
check('报销相关的块得分最高', int(np.argmax(s)) == 0, str(s))
s2 = core.lexical_scores('年假几天', idf, vecs)
check('年假相关的块得分最高', int(np.argmax(s2)) == 1, str(s2))
s3 = core.lexical_scores('完全不相关的火星文', idf, vecs)
check('无关查询得分接近 0', float(np.max(s3)) < 0.2, str(s3))

print('== 6. 归一化（不能用 min-max，否则放大噪声）==')
x = np.array([0.020, 0.022, 0.024], dtype=np.float32)
n = core._norm(x)
check('挤在一起的低分不会被放大到 0~1 全距',
      float(n.min()) > 0.5, str(n))
check('最大值为 1', abs(float(n.max()) - 1.0) < 1e-6, str(n))
z = core._norm(np.zeros(5, dtype=np.float32))
check('全 0 输入返回全 0', float(np.max(z)) == 0.0)

print('== 7. 引用自检 ==')
def hit(file, line, text):
    return (0.9, 0.5, 0.4, {'file': file, 'line': line, 'text': text})


hits = [
    hit('发票开具须知.md', 23, '发票抬头开错了怎么办？当月可以作废重开，跨月开红字发票。'),
    hit('报销制度.md', 1, '报销需要提供发票原件和行程单，缺一不可。'),
]
ok_ans = '报销要提供发票和行程单 [2]。'
check('正确引用不报警', core.verify_citations(ok_ans, hits) == [],
      str(core.verify_citations(ok_ans, hits)))

bad_ans = '报销要提供发票和行程单 [1]。'
w = core.verify_citations(bad_ans, hits)
check('张冠李戴的引用被抓出来', len(w) == 1 and '可能引用错了' in w[0], str(w))

out_ans = '这个问题见资料 [9]。'
w2 = core.verify_citations(out_ans, hits)
check('引用编号越界要报', any('不存在' in x for x in w2), str(w2))

mixed = '抬头错了当月作废重开 [1]。材料要发票和行程单 [2]。'
check('多条正确引用不误报', core.verify_citations(mixed, hits) == [],
      str(core.verify_citations(mixed, hits)))

print('== 8. 文件收集与读取 ==')
os.makedirs(os.path.join(TMP, 'sub'), exist_ok=True)
for n_, t_ in [('a.md', '# 标题\n内容一'), ('b.txt', '内容二'),
               ('c.pdf', '不支持')]:
    with open(os.path.join(TMP, n_), 'w', encoding='utf-8') as fh:
        fh.write(t_)
with open(os.path.join(TMP, 'sub', 'd.md'), 'w', encoding='utf-8') as fh:
    fh.write('内容四')

files = core.collect_files(TMP)
names = [os.path.basename(f) for f in files]
check('递归收集且过滤掉 pdf', set(names) == {'a.md', 'b.txt', 'd.md'}, str(names))
check('能读文本', '内容一' in core.read_doc(os.path.join(TMP, 'a.md')))
try:
    core.read_doc(os.path.join(TMP, 'c.pdf'))
    check('不支持的格式要报错', False)
except core.QAError:
    check('不支持的格式要报错', True)

gbk = os.path.join(TMP, 'gbk.txt')
with open(gbk, 'w', encoding='gbk') as fh:
    fh.write('这是 GBK 编码的中文')
check('GBK 文件也能读', 'GBK' in core.read_doc(gbk))

import shutil
shutil.rmtree(TMP, ignore_errors=True)

print()
if fails:
    print(f'❌ {len(fails)} 项失败：' + '、'.join(fails))
    sys.exit(1)
print('✅ 全部通过')
