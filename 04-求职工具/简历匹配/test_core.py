# -*- coding: utf-8 -*-
"""离线单测：不联网。"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core

fails = []
TMP = tempfile.mkdtemp(prefix='match_')


def check(name, cond, extra=''):
    print(('  PASS  ' if cond else '  FAIL  ') + name + (f'   {extra}' if extra else ''))
    if not cond:
        fails.append(name)


print('== 1. 文本归一化 ==')
check('大写转小写', core.normalize('PYTHON') == 'python')
check('全角括号转半角', core.normalize('（x）') == '(x)', core.normalize('（x）'))
check('全角冒号转半角', core.normalize('要求：x') == '要求:x', core.normalize('要求：x'))

print('== 2. 词边界（避免误命中）==')
check("'go' 不命中 'google'", not core._present(' go ', 'we use google cloud'))
check("'go' 命中独立词", core._present(' go ', 'backend written in go language'))
check("'Python' 命中 'Python3'", core._present('python', 'python3 developer'))
check('中文子串直接命中', core._present('机器学习', '熟悉机器学习算法'))

print('== 3. 技能抽取 ==')
jd = '要求熟练掌握 Python 与 SQL，了解 LLM 和 RAG，熟悉 Docker、Linux。'
sk = core.extract_skills(jd)
check('抽到 Python', 'Python' in sk, str(sorted(sk)))
check('抽到 SQL', 'SQL' in sk)
check('抽到 LLM（别名「大模型」也能中）', 'LLM' in sk, str(sorted(sk)))
check('抽到 RAG', 'RAG' in sk)
check('抽到 Docker', 'Docker' in sk)
check('没写的不会瞎抽', 'PyTorch' not in sk, str(sorted(sk)))
check('权重来自词表', sk.get('Python') == 3 and sk.get('Docker') == 2, str(sk))

alias = core.extract_skills('做过检索增强问答和智能体编排，用过 faiss')
check('中文别名 检索增强 → RAG', 'RAG' in alias, str(sorted(alias)))
check('智能体 → Agent', 'Agent' in alias, str(sorted(alias)))
check('faiss → 向量数据库', '向量数据库' in alias, str(sorted(alias)))

print('== 4. 学历与年限 ==')
check('抽到本科', core.extract_degree('本科及以上学历')[0] == '本科')
check('抽到硕士', core.extract_degree('硕士及以上')[1] == 3)
check('没写学历返回 None', core.extract_degree('要求会写代码')[0] is None)
check('3年以上经验', core.extract_years('3 年以上工作经验') == 3,
      str(core.extract_years('3 年以上工作经验')))
check('3-5年取最小值', core.extract_years('3-5 年相关工作经验') == 3,
      str(core.extract_years('3-5 年相关工作经验')))
check('没写年限返回 None', core.extract_years('熟悉 Python') is None)

print('== 5. 单份匹配 ==')
resume_hi = ('熟练掌握 Python、SQL、FastAPI、Docker、Linux，做过 LLM 与 RAG 项目，'
             '熟悉向量数据库与 Prompt 工程，本科。')
resume_lo = '会一点 Excel 和 Word，做过行政助理，大专。'
jd2 = ('要求本科及以上，熟练掌握 Python 与 SQL，熟悉 FastAPI、Docker、Linux，'
       '有 LLM / RAG 落地经验，熟悉向量数据库与 Prompt 工程。')
jds = [('a.md', jd2), ('b.md', '要求 Python 基础即可')]
corpus = [j for _, j in jds] + [resume_hi]

hi = core.match_one(resume_hi, jd2, corpus, jds)
lo = core.match_one(resume_lo, jd2, corpus, jds)
check('高匹配简历分数更高', hi['匹配分'] > lo['匹配分'],
      f'{hi["匹配分"]:.2f} vs {lo["匹配分"]:.2f}')
check('高匹配技能覆盖接近满', hi['技能覆盖率'] > 0.9, f'{hi["技能覆盖率"]:.2f}')
check('低匹配技能覆盖很低', lo['技能覆盖率'] < 0.2, f'{lo["技能覆盖率"]:.2f}')
check('学历达标判断正确', hi['学历达标'] is True, str(hi['学历达标']))
check('学历不达标能识别', lo['学历达标'] is False, str(lo['学历达标']))

print('== 6. 文本相似度不能被自己压成个位数 ==')
check('最高分 JD 的文本相似度接近 1', hi['文本相似度'] > 0.9,
      f'{hi["文本相似度"]:.3f}')
check('匹配分落在 0~1', 0 <= hi['匹配分'] <= 1)

print('== 7. 批量分析 ==')
jds3 = [
    ('ai.md', '本科，Python、LLM、RAG、Docker'),
    ('data.md', '硕士，Python、SQL、PyTorch、机器学习'),
    ('ops.md', '本科，Linux、Docker、CI/CD'),
]
res, gap = core.analyze(resume_hi, jds3)
check('返回 3 条', len(res) == 3)
check('按匹配分降序', res[0]['匹配分'] >= res[1]['匹配分'] >= res[2]['匹配分'])
check('缺口统计按 JD 计数不重复计数', gap['PyTorch'] == 1, str(dict(gap)))
check('缺口里没有已具备的技能', 'Python' not in gap, str(dict(gap)))
check('JD 里没提到的不进缺口', 'React' not in gap)

try:
    core.match_one('简历', '这份 JD 完全没有任何技能词', ['x'], [('x', 'y')])
    check('JD 无技能词要报错', False)
except core.MatchError:
    check('JD 无技能词要报错', True)

print('== 8. 文件读取与收集 ==')
os.makedirs(os.path.join(TMP, 'jd'), exist_ok=True)
with open(os.path.join(TMP, 'jd', 'a.md'), 'w', encoding='utf-8') as fh:
    fh.write('本科 Python')
with open(os.path.join(TMP, 'jd', 'b.txt'), 'w', encoding='gbk') as fh:
    fh.write('要求 SQL')
with open(os.path.join(TMP, 'jd', 'c.pdf'), 'w', encoding='utf-8') as fh:
    fh.write('x')
lst = core.collect_jds(os.path.join(TMP, 'jd'))
check('收集到 2 个 JD（跳过 pdf）', len(lst) == 2, str([n for n, _ in lst]))
check('GBK 文件能读', any('SQL' in t for _, t in lst))
try:
    os.makedirs(os.path.join(TMP, 'empty'), exist_ok=True)
    core.collect_jds(os.path.join(TMP, 'empty'))
    check('空目录要报错', False)
except core.MatchError:
    check('空目录要报错', True)

print('== 9. HTML 报告 ==')
html = core.render_html(res, gap, '简历示例.md')
check('是完整 HTML', html.startswith('<!doctype html>') and html.rstrip().endswith('</html>'))
check('含所有 JD 名', all(r['文件'] in html for r in res))
check('含免责说明', '不是录取概率' in html)
check('含缺口列表', 'PyTorch' in html)

shutil.rmtree(TMP, ignore_errors=True)

print()
if fails:
    print(f'❌ {len(fails)} 项失败：' + '、'.join(fails))
    sys.exit(1)
print('✅ 全部通过')
