# -*- coding: utf-8 -*-
"""
简历 × JD 匹配分析 —— 核心逻辑

解决的问题：投简历时凭感觉，不知道自己离岗位要求差在哪。
这里做三件事：
    1. 从 JD 里抽「硬要求」（技能、学历、年限）
    2. 和简历做交集，算出命中 / 缺失
    3. 按技能权重加权算匹配分，并把缺口按出现频率排序

为什么用「词表 + 别名」而不是纯 TF-IDF：
    纯统计会把「公司」「负责」这类高频词当重点，而对求职真正关键的是
    「Python」「SQL」「RAG」这些专有技能。词表保精度，TF-IDF 补充词表没覆盖到的。
"""
import math
import os
import re
from collections import Counter

# 技能词表：分类 → {标准名: [别名...], ...}，权重写在名字后面
# 权重含义：3=核心（不会基本没戏），2=重要，1=加分
VOCAB = {
    '编程语言': {
        'Python': (3, ['python']),
        'Java': (2, ['java']),
        'C++': (2, ['c++', 'cpp']),
        'Go': (2, ['golang', ' go ']),
        'JavaScript': (2, ['javascript', 'js']),
        'TypeScript': (2, ['typescript', 'ts']),
        'SQL': (3, ['sql']),
    },
    '框架与工程': {
        'FastAPI': (2, ['fastapi']),
        'Flask': (2, ['flask']),
        'Django': (2, ['django']),
        'React': (2, ['react']),
        'Vue': (2, ['vue']),
        'Spring Boot': (2, ['spring boot', 'springboot']),
        'Docker': (2, ['docker', '容器化']),
        'Kubernetes': (1, ['kubernetes', 'k8s']),
        'Linux': (2, ['linux']),
        'Git': (1, ['git']),
    },
    '数据与AI': {
        '机器学习': (3, ['机器学习', 'machine learning']),
        '深度学习': (3, ['深度学习', 'deep learning']),
        'PyTorch': (2, ['pytorch']),
        'TensorFlow': (2, ['tensorflow']),
        'LLM': (3, ['llm', '大模型', '大语言模型']),
        'RAG': (3, ['rag', '检索增强']),
        'Prompt 工程': (2, ['prompt', '提示词']),
        'Agent': (2, ['agent', '智能体']),
        '微调': (2, ['微调', 'fine-tune', 'finetune', 'sft', 'lora']),
        '向量数据库': (2, ['向量数据库', 'faiss', 'milvus', 'chroma', 'pgvector']),
        '数据处理': (2, ['pandas', 'numpy', '数据清洗', '数据处理']),
        '爬虫': (1, ['爬虫', 'scrapy', 'requests']),
    },
    '工程能力': {
        '接口开发': (2, ['api', '接口']),
        '性能优化': (1, ['性能优化', '高并发']),
        '单元测试': (1, ['单元测试', 'pytest', '测试用例']),
        'CI/CD': (1, ['ci/cd', '持续集成']),
        '文档能力': (1, ['文档', '技术文档']),
    },
    '软技能': {
        '团队协作': (1, ['团队协作', '沟通能力', '协作']),
        '业务理解': (1, ['业务理解', '业务需求']),
    },
}

DEGREE = [('博士', 4), ('硕士', 3), ('研究生', 3), ('本科', 2), ('大专', 1), ('专科', 1)]


class MatchError(Exception):
    pass


def normalize(text):
    """统一大小写、全角转半角、压空白，便于匹配。"""
    t = text.lower()
    t = t.replace('（', '(').replace('）', ')').replace('：', ':')
    t = t.replace('\u3000', ' ')
    return re.sub(r'[ \t]+', ' ', t)


def _present(term, text):
    """短别名用词边界更稳；中文直接子串匹配。

    边界只看字母：这样 'go' 不会命中 'google'，但 'Python' 仍能命中 'Python3'。
    """
    t = term.lower().strip()
    if re.fullmatch(r'[a-z0-9+#./\- ]+', t):
        return re.search(r'(?<![a-z])' + re.escape(t) + r'(?![a-z])', text) is not None
    return t in text


def extract_skills(text):
    """从文本里抽技能。返回 {标准名: 权重}。"""
    nt = normalize(text)
    found = {}
    for cat, items in VOCAB.items():
        for name, (w, aliases) in items.items():
            if any(_present(a, nt) for a in aliases):
                found[name] = w
    return found


def extract_degree(text):
    nt = normalize(text)
    for word, level in DEGREE:
        if word in nt or word.lower() in nt:
            return word, level
    return None, 0


def extract_years(text):
    """抽「3年以上」「3-5年」这类年限要求，取最小值。"""
    nt = normalize(text)
    nums = []
    for m in re.finditer(r'(\d+)\s*(?:-\s*\d+\s*)?年(?:以上|及以上)?(?:相关)?(?:工作)?经验', nt):
        nums.append(int(m.group(1)))
    for m in re.finditer(r'(\d+)\s*年以上', nt):
        nums.append(int(m.group(1)))
    return min(nums) if nums else None


def _toks(s):
    """中文取滑动二元组，英文数字取整词。

    早先用的是 [\\u4e00-\\u9fff]{2}（不重叠地切两字），中文会被切成错位的块，
    简历和 JD 几乎对不上，文本相似度整体趋近于 0 —— 那是切词方式的问题，不是匹配真的差。
    """
    t = normalize(s)
    out = [w for w in re.findall(r'[a-z0-9+#]+', t)]
    for run in re.findall(r'[\u4e00-\u9fff]+', t):
        if len(run) == 1:
            out.append(run)
        else:
            out.extend(run[i:i + 2] for i in range(len(run) - 1))
    return out


def _bm25(query, doc, corpus, k1=1.5, b=0.75):
    """把简历当 query、JD 当 doc 的 BM25，衡量整体用词重合度。"""
    q = _toks(query)
    d = _toks(doc)
    if not q or not d:
        return 0.0
    N = max(1, len(corpus))
    avgdl = sum(len(_toks(c)) for c in corpus) / N or 1
    tf = Counter(d)
    score = 0.0
    for w in set(q):
        df = sum(1 for c in corpus if w in _toks(c)) or 0.5
        idf = math.log((N - df + 0.5) / (df + 0.5) + 1)
        f = tf.get(w, 0)
        if f:
            score += idf * (f * (k1 + 1)) / (f + k1 * (1 - b + b * len(d) / avgdl))
    return score


def match_one(resume, jd, corpus, corpus_jds):
    """单份 JD 的匹配结果。"""
    jd_skills = extract_skills(jd)
    cv_skills = extract_skills(resume)
    if not jd_skills:
        raise MatchError('这份 JD 里没有识别到任何已知技能词，可能是文本有问题')

    have = {s: w for s, w in jd_skills.items() if s in cv_skills}
    miss = {s: w for s, w in jd_skills.items() if s not in cv_skills}

    total_w = sum(jd_skills.values())
    got_w = sum(have.values())
    skill_score = got_w / total_w if total_w else 0.0

    jd_deg, jd_lvl = extract_degree(jd)
    cv_deg, cv_lvl = extract_degree(resume)
    deg_ok = (cv_lvl >= jd_lvl) if (jd_deg and cv_deg) else None

    jd_years = extract_years(jd)
    cv_years = extract_years(resume)

    kw = _bm25(resume, jd, corpus)
    # 分母只取 JD 之间的最大值。如果把简历自己也放进分母，自己与自己的相似度
    # 一定是最大的，其他 JD 会被压成个位数百分比 —— 那这一项就没有意义了。
    others = [_bm25(resume, c, corpus) for _, c in corpus_jds] or [1.0]
    kw_max = max(others) or 1.0
    text_score = min(1.0, kw / kw_max)

    total = 0.7 * skill_score + 0.3 * text_score
    return {
        '技能命中': have, '技能缺失': miss,
        '技能覆盖率': skill_score,
        '文本相似度': text_score,
        '匹配分': total,
        'JD学历': jd_deg, '简历学历': cv_deg, '学历达标': deg_ok,
        'JD年限': jd_years, '简历年限': cv_years,
    }


def analyze(resume, jds):
    """jds: [(文件名, 文本)]。返回 (每份结果列表, 缺口汇总)。"""
    corpus = [jd for _, jd in jds] + [resume]
    corpus_jds = list(jds)
    results = []
    for name, jd in jds:
        r = match_one(resume, jd, corpus, jds)
        r['文件'] = name
        results.append(r)
    results.sort(key=lambda x: -x['匹配分'])

    gap = Counter()
    for r in results:
        for s, w in r['技能缺失'].items():
            gap[s] += 1
    return results, gap


def read_text(path):
    for enc in ('utf-8-sig', 'utf-8', 'gbk', 'gb18030'):
        try:
            with open(path, encoding=enc) as fh:
                return fh.read()
        except UnicodeDecodeError:
            continue
    raise MatchError(f'读不出编码：{path}')


def collect_jds(path):
    if os.path.isfile(path):
        return [(os.path.basename(path), read_text(path))]
    out = []
    for dirpath, _, files in os.walk(path):
        for f in sorted(files):
            if os.path.splitext(f)[1].lower() in ('.txt', '.md'):
                p = os.path.join(dirpath, f)
                out.append((os.path.relpath(p, path), read_text(p)))
    if not out:
        raise MatchError(f'{path} 下没有 .txt/.md 文件')
    return out


# ---------------- HTML 报告 ----------------
def _bar(pct, color='#2f6feb'):
    return (f'<div style="background:#eef1f6;border-radius:4px;height:10px;width:100%">'
            f'<div style="background:{color};height:10px;border-radius:4px;'
            f'width:{max(2, round(pct * 100))}%"></div></div>')


def render_html(results, gap, resume_name='简历'):
    rows = []
    for r in results:
        score = r['匹配分']
        color = '#0f9d58' if score >= 0.6 else ('#f4b400' if score >= 0.4 else '#db4437')
        miss = '、'.join(f'{s}(权重{w})' for s, w in
                         sorted(r['技能缺失'].items(), key=lambda x: -x[1])) or '—<br>'
        have = '、'.join(sorted(r['技能命中'])) or '—'
        deg = ('—' if r['学历达标'] is None
               else ('达标' if r['学历达标'] else f"不达标（要求{r['JD学历']}）"))
        rows.append(f"""
        <tr>
          <td class="f">{r['文件']}</td>
          <td>
            <div class="num" style="color:{color}">{score * 100:.0f}%</div>
            {_bar(score, color)}
          </td>
          <td>{r['技能覆盖率'] * 100:.0f}%</td>
          <td>{r['文本相似度'] * 100:.0f}%</td>
          <td class="have">{have}</td>
          <td class="miss">{miss}</td>
          <td>{deg}</td>
        </tr>""")

    gap_rows = ''.join(
        f'<li><b>{s}</b> —— 出现在 {n}/{len(results)} 份 JD 里'
        f'<span class="w">权重 {next((r["技能缺失"][s] for r in results if s in r["技能缺失"]), 1)}</span></li>'
        for s, n in gap.most_common())

    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>简历匹配分析</title>
<style>
 body{{font-family:-apple-system,'Segoe UI','Microsoft YaHei',sans-serif;margin:0;
   background:#f6f7fb;color:#1f2430;line-height:1.6}}
 .wrap{{max-width:1180px;margin:0 auto;padding:32px 24px 60px}}
 h1{{font-size:26px;margin:0 0 6px}}
 .sub{{color:#667085;font-size:13px;margin-bottom:24px}}
 .card{{background:#fff;border:1px solid #e6e9f0;border-radius:10px;padding:20px;
   margin-bottom:20px}}
 table{{width:100%;border-collapse:collapse;font-size:13px}}
 th{{text-align:left;padding:10px 8px;border-bottom:2px solid #e6e9f0;
   color:#475467;font-weight:600;white-space:nowrap}}
 td{{padding:12px 8px;border-bottom:1px solid #f0f2f6;vertical-align:top}}
 td.f{{font-weight:600;max-width:210px;word-break:break-all}}
 .num{{font-weight:700;font-size:18px;margin-bottom:4px}}
 .have{{color:#0f7b3e;max-width:200px}}
 .miss{{color:#b42318;max-width:220px}}
 ul{{margin:0;padding-left:20px}}
 li{{margin:6px 0}}
 .w{{color:#98a2b3;font-size:12px;margin-left:8px}}
 .tip{{background:#fffaeb;border:1px solid #fedf89;border-radius:8px;padding:12px 14px;
   font-size:13px;color:#7a5b00}}
</style></head><body><div class="wrap">
<h1>简历 × JD 匹配分析</h1>
<div class="sub">简历：{resume_name}　·　对比 {len(results)} 份 JD　·　
匹配分 = 技能覆盖率 70% + 文本相似度 30%</div>

<div class="card">
<table>
<tr><th>JD</th><th style="width:130px">匹配分</th><th>技能覆盖</th><th>文本相似</th>
    <th>已具备</th><th>缺口</th><th>学历</th></tr>
{''.join(rows)}
</table>
</div>

<div class="card">
<h3 style="margin:0 0 10px;font-size:16px">最常缺失的技能（按出现次数）</h3>
<ul>{gap_rows or '<li>没有明显缺口</li>'}</ul>
</div>

<div class="tip">
匹配分是「这份简历对这份 JD 的覆盖程度」，<b>不是录取概率</b>。
权重来自词表手写，技能词表覆盖不到的新技术会被漏判；
学历/年限靠正则抽取，写法特殊时会漏。用它定位该补什么，别当分数刷。
</div>
</div></body></html>"""
