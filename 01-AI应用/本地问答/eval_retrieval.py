# -*- coding: utf-8 -*-
"""
检索质量评测：向量 / 字面 / 混合 三种方式对比。

判定标准（hit@k）：
    前 k 个块里，**存在某一块**同时满足「来自预期文件」且「包含预期关键内容」。
    只比文件命中太松（一个文件才 2 块），必须要求内容里真的出现答案。

用法：
    python eval_retrieval.py            # 默认 k=3
    python eval_retrieval.py -k 5
"""
import argparse
import sys

import numpy as np

import core

# (问题, 预期文件, 预期块里必须出现的片段)
CASES = [
    ('出差住宿一晚最多能报多少',      '差旅标准.md',     '500'),
    ('去上海出差住宿标准是多少',      '差旅标准.md',     '500'),
    ('伙食补助一天多少钱',           '差旅标准.md',     '伙食补助'),
    ('报销要交哪些材料',             '报销制度.md',     '行程单'),
    ('报销单子最晚多久要交',          '报销制度.md',     '30 个自然日'),
    ('多少钱以上要总经理批',          '报销制度.md',     '20000'),
    ('发票抬头开错了怎么办',          '发票开具须知.md', '红字发票'),
    ('公司税号是多少',              '发票开具须知.md', '91440400MA5EXAMPLE'),
    ('专票和普票有什么区别',          '发票开具须知.md', '抵扣'),
    ('电子发票能直接报销吗',          '发票开具须知.md', 'PDF 或 OFD'),
    ('年假有几天',                 '考勤与休假.md',   '5 天'),
    ('迟到超过半小时怎么扣钱',        '考勤与休假.md',   '50%'),
    ('试用期多长',                 '入职清单.md',     '3 个月'),
    ('入职第一天要带什么',           '入职清单.md',     '身份证'),
    ('转正需要准备什么材料',          '入职清单.md',     '转正'),
    # ——以下几条刻意"不用文档里的词"，用来压向量那一路——
    # 字面几乎不重合，靠同义改写匹配，这类题才更能反映真实提问方式
    ('住酒店的钱能报多少',            '差旅标准.md',     '500'),
    ('我请假太多会怎么样',            '考勤与休假.md',   '事假'),
    ('开票要填哪些信息',             '发票开具须知.md', '纳税人识别号'),
    ('上班时间是几点到几点',          '考勤与休假.md',   '9:00'),
    ('出差吃饭的钱怎么补',            '差旅标准.md',     '补助'),
]


def evaluate(name, chunks, E, idf, lex, k, mode, w_vec=0.4):
    hit = 0
    misses = []
    for q, want_file, want_sub in CASES:
        if mode == 'vec':
            qv = core.embed([q])[0]
            qv = qv / (np.linalg.norm(qv) + 1e-9)
            scores = E @ qv
            order = np.argsort(-scores)[:k]
        elif mode == 'lex':
            scores = core.lexical_scores(q, idf, lex)
            order = np.argsort(-scores)[:k]
        else:
            scores = w_vec * core._norm(E @ (core.embed([q])[0] /
                                             (np.linalg.norm(core.embed([q])[0]) + 1e-9))) \
                + (1 - w_vec) * core._norm(core.lexical_scores(q, idf, lex))
            order = np.argsort(-scores)[:k]
        ok = any(chunks[i]['file'].endswith(want_file) and want_sub in chunks[i]['text']
                 for i in order)
        if ok:
            hit += 1
        else:
            top = chunks[order[0]]['file'] if len(order) else '—'
            misses.append((q, want_file, top))
    return hit, misses


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('-k', type=int, default=3)
    a = ap.parse_args()

    chunks, E, idf, lex = core.load_index()
    print(f'知识库：{len(chunks)} 块，{len(CASES)} 个问题，hit@{a.k}\n')

    rows = []
    for name, mode, wv in [('纯向量', 'vec', 0), ('纯字面(TF-IDF)', 'lex', 0)]:
        h, miss = evaluate(name, chunks, E, idf, lex, a.k, mode, wv)
        rows.append((name, h, miss))
    for wv in (0.3, 0.4, 0.5, 0.6):
        h, miss = evaluate('', chunks, E, idf, lex, a.k, 'hybrid', wv)
        rows.append((f'混合(向量权重 {wv})', h, miss))

    print(f'{"方式":<22}{"命中":>6}{"总数":>6}{"命中率":>9}')
    print('─' * 45)
    for name, h, _ in rows:
        print(f'{name:<22}{h:>6}{len(CASES):>6}{h / len(CASES) * 100:>8.0f}%')

    print('\n漏检明细（按最优方式之外）：')
    best = max(rows, key=lambda r: r[1])
    print(f'  最优：{best[0]}  {best[1]}/{len(CASES)}')
    if best[2]:
        for q, want, got in best[2]:
            print(f'  · {q}  期望《{want}》 实际 top1《{got}》')
    else:
        print('  无')

    if any(r[0].startswith('混合(向量权重 0.4)') and r[1] == 0 for r in rows):
        sys.exit(1)


if __name__ == '__main__':
    main()
