# -*- coding: utf-8 -*-
"""
本地知识库问答 —— 命令行入口

用法：
    python cli.py health
    python cli.py index --dir 文档
    python cli.py search "报销要哪些材料"        # 只看检索结果，不调大模型
    python cli.py ask    "报销要哪些材料"        # 检索 + 本地模型作答（带引用）
"""
import argparse
import os
import sys

import core


def cmd_health(a):
    models = core.health()
    if not models:
        print(f'Ollama 没在跑（{core.OLLAMA}）。启动：D:\\Ollama\\ollama.exe serve')
        return
    print(f'Ollama 正常，共 {len(models)} 个模型：')
    for m in models:
        tag = ''
        if m.startswith(core.EMBED_MODEL.split(':')[0]):
            tag = '  ← 嵌入模型'
        if m.startswith(core.GEN_MODEL.split(':')[0]):
            tag += '  ← 生成模型'
        print(f'  {m}{tag}')


def cmd_index(a):
    print(f'索引 {a.dir} → {core.INDEX_DIR}')
    n, f = core.build_index(a.dir, progress=lambda s: print('  ' + s))
    print(f'\n完成：{f} 个文件 → {n} 个知识块')
    print(f'索引位置：{core.INDEX_DIR}')


def cmd_search(a):
    chunks, E, idf, lex = core.load_index()
    hits = core.search(a.query, chunks, E, idf, lex, a.k, a.vec_weight, 1 - a.vec_weight)
    print(f'共 {len(chunks)} 块，取前 {len(hits)}：\n')
    for i, (f, v, l, c) in enumerate(hits, 1):
        print(f'[{i}] 综合 {f:.3f}（向量 {v:.3f} / 字面 {l:.3f}）  '
              f'《{c["file"]}》第 {c["line"]} 行')
        print('    ' + c['text'].replace('\n', ' ')[:120] + ('…' if len(c['text']) > 120 else ''))
        print()


def cmd_ask(a):
    ans, hits = core.ask(a.query, a.k, a.vec_weight, 1 - a.vec_weight)
    print('── 回答 ' + '─' * 50)
    print(ans)
    warns = core.verify_citations(ans, hits)
    if warns:
        print('\n── 引用自检 ' + '─' * 46)
        for w in warns:
            print('  ⚠ ' + w)
    print('\n── 参考来源 ' + '─' * 46)
    for i, (f, _, _, c) in enumerate(hits, 1):
        print(f'[{i}] 《{c["file"]}》第 {c["line"]} 行  ({c["text"][:40].replace(chr(10), " ")}…)')


def main():
    ap = argparse.ArgumentParser(prog='本地问答', description='全离线文档问答')
    sub = ap.add_subparsers(dest='cmd', required=True)

    p = sub.add_parser('health', help='检查 Ollama 与模型')
    p.set_defaults(func=cmd_health)

    p = sub.add_parser('index', help='给文档目录建索引')
    p.add_argument('--dir', required=True)
    p.set_defaults(func=cmd_index)

    p = sub.add_parser('search', help='只检索，不调大模型')
    p.add_argument('query')
    p.add_argument('-k', type=int, default=5)
    p.add_argument('--vec-weight', type=float, default=0.4, dest='vec_weight')
    p.set_defaults(func=cmd_search)

    p = sub.add_parser('ask', help='检索 + 作答')
    p.add_argument('query')
    p.add_argument('-k', type=int, default=5)
    p.add_argument('--vec-weight', type=float, default=0.4, dest='vec_weight')
    p.set_defaults(func=cmd_ask)

    a = ap.parse_args()
    try:
        a.func(a)
    except core.QAError as e:
        print(f'\n[错误] {e}', file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == '__main__':
    main()
