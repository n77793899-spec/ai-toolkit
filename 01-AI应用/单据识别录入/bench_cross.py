# -*- coding: utf-8 -*-
"""
交叉核对基准测试：量「检测率」和「误报率」。

为什么需要它：
    「金额接近就报不符」这条规则看起来合理，但在真实批次里，一堆互不相关的发票中
    只要有一张金额落进容差窗口，就会误报。误报多了用户就不看告警了 —— 比不查更糟。

    所以必须用大量随机批次去量化误报率，而不是靠"我觉得应该没问题"。

用法：
    python bench_cross.py             # 默认 2000 次随机试验
    python bench_cross.py --trials 5000

结果怎么看：
    检测率：该报的有没有报（越高越好，应接近 100%）
    误报率：不该报的报了多少（越低越好）
"""
import argparse
import copy
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core

HERE = core.HERE
REAL = os.path.join(HERE, '真实样本', '识别原始结果.json')

UNRELATED_SELLERS = [
    '广州文具批发有限公司', '深圳市速达物流有限公司', '珠海市香洲区某某图文店',
    '佛山市顺德区家电制造有限公司', '东莞市长安镇五金厂',
    '广州天河快捷酒店有限公司', '中山市灯具照明有限公司',
    '深圳市宝安区电子科技有限公司', '珠海格信电子有限公司', '广州启明信息技术有限公司',
]
UNRELATED_ITEMS = [
    '*办公用品*A4复印纸', '*住宿服务*住宿费', '*餐饮服务*餐费',
    '*信息技术服务*云服务器', '*运输服务*货物运输', '*电信服务*话费',
]


def load_trip():
    if os.path.exists(REAL):
        with open(REAL, encoding='utf-8') as fh:
            store = json.load(fh)
        for v in store.values():
            if v.get('_dtype') == 'trip':
                r = copy.deepcopy(v)
                r['_issues'] = []
                return r
    # 拿不到就退回一份手造的
    return {'_dtype': 'trip', '_file': 'trip.pdf', 'doc_type': '行程单',
            'item': '滴滴出行行程单', 'total': 246.10, 'trip_count': 8, '_issues': []}


def rand_invoice(rng):
    return {'_dtype': 'invoice', '_file': f'r{rng.randrange(10**6)}.pdf',
            'doc_type': '发票', 'total': round(rng.uniform(20, 600), 2),
            'seller': rng.choice(UNRELATED_SELLERS),
            'item': rng.choice(UNRELATED_ITEMS), '_issues': []}


def run(trials=2000, seed=20261202):
    rng = random.Random(seed)
    trip = load_trip()
    tot = core.num(trip.get('total'))
    print(f'行程单：合计 {tot:g}  项目={trip.get("item")!r}')
    print(f'随机试验 {trials} 次/组\n')

    # ---------- 1. 检测率：同供应商发票，金额故意改错 ----------
    print('== 检测率（行程单 + 同供应商发票，金额改动）==')
    print(f'{"金额偏差":>10}{"发票合计":>12}{"是否报警":>10}')
    det_ok = det_n = 0
    for delta in (0, 0.5, 1, 5, 20, 40, 60):
        inv = {'_dtype': 'invoice', '_file': 'same.pdf', 'doc_type': '发票',
               'total': round(tot + delta, 2),
               'seller': '广东横琴滴滴畅行科技有限公司',
               'item': '*交通运输服务*客运服务费', '_issues': []}
        rows = [copy.deepcopy(trip), inv]
        core.cross_check(rows)
        flagged = core.cross_bad_count(rows) > 0
        should = delta > 0.02 and delta <= max(1.0, 0.2 * tot)
        det_n += 1
        if flagged == should:
            det_ok += 1
        mark = '报警' if flagged else '不报'
        print(f'{delta:>+10.2f}{inv["total"]:>12.2f}{mark:>10}'
              f'{"  ← 预期" + ("报警" if should else "不报") if flagged != should else ""}')
    print(f'检测判定正确：{det_ok}/{det_n}\n')

    # ---------- 2. 误报率：行程单 + k 张无关发票 ----------
    print('== 误报率（行程单 + k 张无关发票，金额随机 20~600）==')
    print(f'{"k":>3}{"批次总数":>10}{"误报次数":>10}{"误报率":>10}')
    worst = 0.0
    for k in (1, 2, 3, 5):
        bad = 0
        for _ in range(trials):
            rows = [copy.deepcopy(trip)] + [rand_invoice(rng) for _ in range(k)]
            core.cross_check(rows)
            if core.cross_bad_count(rows) > 0:
                bad += 1
        rate = bad / trials
        worst = max(worst, rate)
        print(f'{k:>3}{trials:>10}{bad:>10}{rate * 100:>9.2f}%')
    print(f'\n最高误报率：{worst * 100:.2f}%')

    # ---------- 3. 供应商指纹能不能认出来 ----------
    print('\n== 供应商指纹识别能力 ==')
    pairs = [
        ('滴滴出行行程单', '广东横琴滴滴畅行科技有限公司', True, '品牌在行程单里'),
        ('滴滴出行行程单', '广州文具批发有限公司', False, '无关供应商'),
        ('高德打车行程单', '高德软件有限公司', True, '品牌在行程单里'),
        ('行程单', '广东横琴滴滴畅行科技有限公司', False, '行程单没写品牌 → 放弃比对'),
        ('网约车行程报销单', '滴滴畅行', False, '没写品牌 → 放弃比对'),
        ('', '广东横琴滴滴畅行科技有限公司', False, '行程单无文本 → 放弃比对'),
    ]
    ok = 0
    for trip_txt, inv_seller, want, why in pairs:
        got = core.same_vendor({'item': trip_txt}, {'seller': inv_seller})
        ok += 1 if got == want else 0
        print(f'  {"OK " if got == want else "ERR"} 行程单={trip_txt!r:<18} '
              f'发票={inv_seller[:12]}…  → {got}  （{why}）')
    print(f'\n指纹判定正确：{ok}/{len(pairs)}')
    print('代价说明：行程单没写品牌时不做比对 —— 宁可不报，也不误报。')
    return worst


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--trials', type=int, default=2000)
    args = ap.parse_args()
    run(args.trials)
