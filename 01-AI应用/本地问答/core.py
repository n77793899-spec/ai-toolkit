# -*- coding: utf-8 -*-
"""
本地知识库问答 —— 核心逻辑（全离线）

链路：文档 → 切块 → 嵌入(Ollama nomic-embed-text) → 混合检索 → 本地大模型作答(带引用)

为什么要「混合检索」而不是纯向量：
    nomic-embed-text 是英文为主的模型，中文语义相似度并不稳。
    而中文短查询靠「字面重合」其实很强。所以这里同时算两路：
      · 向量余弦（管近义、换说法）
      · 字符二元组 TF-IDF（管专有名词、型号、编号这类字面必须对上的）
    两路归一化后加权融合。权重可调，默认字面略重（0.4 / 0.6）。
"""
import json
import math
import os
import re
from collections import Counter

import numpy as np
import requests

def _resolve_base():
    """解析 Ollama 地址。

    坑：OLLAMA_HOST 是 Ollama 自己的环境变量，本机设的是 0.0.0.0:11434（监听地址，
    不带协议，而且 0.0.0.0 是"绑定所有网卡"的意思，不是可连接的主机）。
    所以这里故意优先读自己的 QA_OLLAMA，其次才兼容 OLLAMA_HOST，并统一补齐协议、
    把 0.0.0.0 换成 127.0.0.1。
    """
    raw = (os.environ.get('QA_OLLAMA')
           or os.environ.get('OLLAMA_HOST')
           or 'http://127.0.0.1:11434').strip()
    if '://' not in raw:
        raw = 'http://' + raw
    raw = raw.rstrip('/')
    if '://0.0.0.0' in raw:
        raw = raw.replace('://0.0.0.0', '://127.0.0.1')
    return raw


OLLAMA = _resolve_base()
EMBED_MODEL = os.environ.get('QA_EMBED', 'nomic-embed-text')
GEN_MODEL = os.environ.get('QA_GEN', 'qwen2.5-7b')
INDEX_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '索引')

TEXT_EXTS = ('.txt', '.md', '.markdown', '.py', '.json', '.csv')

CHUNK_SIZE = 500        # 每块目标字符数
CHUNK_OVERLAP = 80      # 相邻块重叠，避免答案被切断


class QAError(Exception):
    """给使用者看的错误。"""


# ---------------- Ollama ----------------
def _post(path, payload, timeout=180):
    url = OLLAMA.rstrip('/') + path
    try:
        r = requests.post(url, json=payload, timeout=timeout)
    except requests.exceptions.ConnectionError:
        raise QAError(
            f'连不上 Ollama（{OLLAMA}）。先启动它：\n'
            f'    D:\\Ollama\\ollama.exe serve\n'
            f'再确认模型在：ollama list')
    except requests.exceptions.Timeout:
        raise QAError(f'Ollama 响应超时（{timeout}s）：{path}')
    if r.status_code != 200:
        raise QAError(f'Ollama 返回 {r.status_code}：{r.text[:200]}')
    return r.json()


def health():
    """返回可用模型列表，用于启动前自检。"""
    try:
        r = requests.get(OLLAMA.rstrip('/') + '/api/tags', timeout=5)
        names = [m['name'] for m in r.json().get('models', [])]
        return names
    except Exception:
        return []


def embed(texts):
    """批量取嵌入向量。优先用 /api/embed（支持批量），不行再退回逐个 /api/embeddings。"""
    if not texts:
        return np.zeros((0, 1), dtype=np.float32)
    try:
        d = _post('/api/embed', {'model': EMBED_MODEL, 'input': list(texts)})
        vecs = d.get('embeddings')
        if vecs and len(vecs) == len(texts):
            return np.asarray(vecs, dtype=np.float32)
    except QAError:
        pass
    out = []
    for t in texts:
        d = _post('/api/embeddings', {'model': EMBED_MODEL, 'prompt': t})
        out.append(d['embedding'])
    return np.asarray(out, dtype=np.float32)


def generate(prompt, temperature=0.2):
    d = _post('/api/generate', {
        'model': GEN_MODEL, 'prompt': prompt, 'stream': False,
        'options': {'temperature': temperature, 'num_ctx': 8192},
    })
    return (d.get('response') or '').strip()


# ---------------- 切块 ----------------
_SENT = re.compile(r'[^。！？!?；;\n]+[。！？!?；;]?|\n')


def chunk_text(text, size=CHUNK_SIZE, overlap=CHUNK_OVERLAP):
    """按句子边界切块，保留起始字符偏移（用来换算行号）。"""
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    sents = [(m.group(0), m.start()) for m in _SENT.finditer(text)]
    if not sents:
        return []
    chunks, buf, buf_start, buf_len = [], [], None, 0
    for s, pos in sents:
        if buf_start is None:
            buf_start = pos
        buf.append(s)
        buf_len += len(s)
        if buf_len >= size:
            chunks.append((''.join(buf), buf_start))
            # 尾部重叠：从本块末尾截一段作为下一块开头
            tail = ''.join(buf)
            keep = tail[-overlap:] if overlap > 0 else ''
            buf = [keep] if keep else []
            buf_start = pos + len(s) - len(keep)
            buf_len = len(keep)
    if buf and ''.join(buf).strip():
        chunks.append((''.join(buf), buf_start if buf_start is not None else 0))
    return [(c.strip(), p) for c, p in chunks if c.strip()]


def _line_of(text, pos):
    return text.count('\n', 0, pos) + 1


# ---------------- 词法检索：字符二元组 TF-IDF ----------------
_WORD = re.compile(r'[a-zA-Z0-9_]+')
_CJK = re.compile(r'[\u4e00-\u9fff]+')


def tokens(s):
    """中文取字符二元组（单字词保留单字），英文/数字取整词。"""
    out = []
    for w in _WORD.findall(s.lower()):
        out.append(w)
    for run in _CJK.findall(s):
        if len(run) == 1:
            out.append(run)
        else:
            out.extend(run[i:i + 2] for i in range(len(run) - 1))
    return out


def build_lexical(chunks):
    """建 TF-IDF 权重表。返回 (df, idf, doc_vecs, N)。"""
    dfs = Counter()
    doc_tfs = []
    for c in chunks:
        tf = Counter(tokens(c))
        doc_tfs.append(tf)
        for w in tf:
            dfs[w] += 1
    N = len(chunks)
    idf = {w: math.log((N + 1) / (d + 1)) + 1.0 for w, d in dfs.items()}
    vecs = []
    for tf in doc_tfs:
        v = {w: (1 + math.log(n)) * idf[w] for w, n in tf.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        vecs.append({w: x / norm for w, x in v.items()})
    return idf, vecs, N


def lexical_scores(query, idf, doc_vecs):
    if not doc_vecs:
        return np.zeros(0, dtype=np.float32)
    qtf = Counter(tokens(query))
    qv = {w: (1 + math.log(n)) * idf.get(w, math.log(len(doc_vecs) + 1) + 1.0)
          for w, n in qtf.items()}
    norm = math.sqrt(sum(x * x for x in qv.values())) or 1.0
    qv = {w: x / norm for w, x in qv.items()}
    out = np.zeros(len(doc_vecs), dtype=np.float32)
    for i, dv in enumerate(doc_vecs):
        out[i] = sum(qv[w] * dv.get(w, 0.0) for w in qv)
    return out


def _norm(x):
    """按最大值归一化。

    不用 min-max：当某一整路分数都挤在一起（比如字面分全是 0.020~0.024，
    说明其实没什么字面重合），min-max 会把这点噪声放大成 0~1，让噪声获得和
    信号一样的权重。除以最大值只压缩尺度、不放大差异，全接近 0 时保持接近 0。
    """
    if len(x) == 0:
        return x
    hi = float(np.max(x))
    if hi <= 1e-6:
        return np.zeros_like(x)
    return (x / hi).astype(np.float32)


# ---------------- 读文档 ----------------
def read_doc(path):
    ext = os.path.splitext(path)[1].lower()
    if ext not in TEXT_EXTS:
        raise QAError(f'暂不支持的格式：{ext}（当前支持 {" ".join(TEXT_EXTS)}）')
    for enc in ('utf-8-sig', 'utf-8', 'gbk', 'gb18030'):
        try:
            with open(path, encoding=enc) as fh:
                return fh.read()
        except UnicodeDecodeError:
            continue
    raise QAError(f'读不出编码：{path}')


def collect_files(root):
    if os.path.isfile(root):
        return [root]
    out = []
    for dirpath, _, files in os.walk(root):
        for f in sorted(files):
            if os.path.splitext(f)[1].lower() in TEXT_EXTS:
                out.append(os.path.join(dirpath, f))
    return sorted(out)


# ---------------- 建索引 ----------------
def build_index(root, out_dir=INDEX_DIR, progress=None):
    files = collect_files(root)
    if not files:
        raise QAError(f'{root} 下没有可索引的文件（支持 {" ".join(TEXT_EXTS)}）')
    rows = []
    for p in files:
        try:
            text = read_doc(p)
        except QAError as e:
            if progress:
                progress(f'跳过 {os.path.basename(p)}：{e}')
            continue
        for c, pos in chunk_text(text):
            rows.append({
                'file': os.path.relpath(p, root if os.path.isdir(root) else os.path.dirname(root)),
                'line': _line_of(text, pos),
                'text': c,
            })
        if progress:
            progress(f'{os.path.basename(p)}：{len([r for r in rows if r["file"].endswith(os.path.basename(p))])} 块')
    if not rows:
        raise QAError('没有切出任何内容')

    texts = [r['text'] for r in rows]
    batch = 16
    vecs = []
    for i in range(0, len(texts), batch):
        vecs.append(embed(texts[i:i + batch]))
        if progress:
            progress(f'嵌入 {min(i + batch, len(texts))}/{len(texts)}')
    E = np.vstack(vecs)
    E = E / (np.linalg.norm(E, axis=1, keepdims=True) + 1e-9)

    idf, lex_vecs, N = build_lexical(texts)

    os.makedirs(out_dir, exist_ok=True)
    np.save(os.path.join(out_dir, 'emb.npy'), E)
    with open(os.path.join(out_dir, 'meta.json'), 'w', encoding='utf-8') as fh:
        json.dump({'chunks': rows, 'idf': idf, 'N': N, 'files': len(files),
                   'embed_model': EMBED_MODEL}, fh, ensure_ascii=False)
    return len(rows), len(files)


def load_index(out_dir=INDEX_DIR):
    mpath = os.path.join(out_dir, 'meta.json')
    epath = os.path.join(out_dir, 'emb.npy')
    if not (os.path.exists(mpath) and os.path.exists(epath)):
        raise QAError('还没有索引。先跑：python cli.py index --dir 你的文档目录')
    with open(mpath, encoding='utf-8') as fh:
        meta = json.load(fh)
    E = np.load(epath)
    idf, lex_vecs, _ = build_lexical([c['text'] for c in meta['chunks']])
    return meta['chunks'], E, idf, lex_vecs


# ---------------- 检索 ----------------
def search(query, chunks, E, idf, lex_vecs, k=5, w_vec=0.4, w_lex=0.6):
    """混合检索，返回 [(分数, 向量分, 字面分, chunk)]。"""
    qv = embed([query])[0]
    qv = qv / (np.linalg.norm(qv) + 1e-9)
    vec = E @ qv
    lex = lexical_scores(query, idf, lex_vecs)
    fused = w_vec * _norm(vec) + w_lex * _norm(lex)
    order = np.argsort(-fused)[:k]
    return [(float(fused[i]), float(vec[i]), float(lex[i]), chunks[i]) for i in order]


# ---------------- 问答 ----------------
PROMPT = """你是文档问答助手。严格依据下面给出的资料回答，不要编造资料里没有的内容。

要求：
1. 每个结论后面用 [序号] 标注来源，例如「报销需要发票和行程单 [2]」。
2. 如果资料里找不到答案，直接说「资料里没有找到相关内容」，不要猜。
3. 用中文回答，简洁，不要复述资料原文。

==== 资料 ====
{context}

==== 问题 ====
{question}
"""


def verify_citations(answer, hits, min_cover=0.3):
    """检查回答里的 [n] 引用是否站得住。

    大模型很容易犯「答案对、引用错」：凭某段话的语感答题，却把编号标到另一段上。

    这里做一道廉价自检：取引用标记前面那句话，算它和被引用块的**字面覆盖率**
    （句子里的二元组有多少比例在该块中出现）。为什么不能只看「有没有交集」——
    「发票」这种泛词几乎每块都有，只要有一个交集就放行，等于没有检查。
    实测覆盖率能明显分开：张冠李戴约 10%，引用正确能到 70%+。

    注意这是**启发式**：覆盖率低不代表一定错（模型可能改写了措辞），
    所以只提示、不阻断。它的价值是把可疑处挑出来让人看一眼。
    """
    warns = []
    for m in re.finditer(r'\[(\d+)\]', answer):
        n = int(m.group(1))
        if not (1 <= n <= len(hits)):
            warns.append(f'引用了不存在的资料 [{n}]（检索只给了 {len(hits)} 条）')
            continue
        chunk = hits[n - 1][3]
        sent = answer[max(0, m.start() - 80):m.start()]
        sent = re.split(r'[。！？；\n]', sent)[-1]
        a, b = set(tokens(sent)), set(tokens(chunk['text']))
        if not a or not b:
            continue
        cover = len(a & b) / len(a)
        if cover < min_cover:
            warns.append(
                f'[{n}] 可能引用错了：《{chunk["file"]}》第 {chunk["line"]} 行'
                f'与「{sent.strip()[:24]}」字面重合仅 {cover:.0%}')
    return warns


def ask(query, k=6, w_vec=0.4, w_lex=0.6, temperature=0.2):
    chunks, E, idf, lex_vecs = load_index()
    hits = search(query, chunks, E, idf, lex_vecs, k, w_vec, w_lex)
    lines = []
    for i, (_, _, _, c) in enumerate(hits, 1):
        lines.append(f'[{i}] 《{c["file"]}》第 {c["line"]} 行：\n{c["text"]}')
    prompt = PROMPT.format(context='\n\n'.join(lines), question=query)
    answer = generate(prompt, temperature)
    return answer, hits
