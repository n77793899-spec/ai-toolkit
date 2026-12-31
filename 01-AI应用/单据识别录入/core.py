# -*- coding: utf-8 -*-
"""
核心层：识别 + 校验 + 出 Excel。
CLI（recognize.py）和 Web（app.py）都从这里取，规则只有一份，不会漂移。

设计原则：模型只负责看图抽字段；所有判定在本地用规则算，不信任模型给的结论。
"""
import base64
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
from datetime import date, datetime

import openpyxl
import numpy as np
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openai import OpenAI
from PIL import Image

try:
    import pymupdf
except ImportError:          # 图片功能不依赖它，缺了只影响 PDF
    pymupdf = None

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, 'cache')
CACHE_ON = os.environ.get('DOC_CACHE', '1') != '0'
IMGS = ('.png', '.jpg', '.jpeg', '.webp', '.bmp')
EXTS = IMGS + ('.pdf',)
PDF_DPI = 200          # 发票文字小，150 会糊；200 够用且不至于太大
MAX_PDF_PAGES = 30     # 一份 PDF 最多拆这么多页，防误传整本年报
MAX_SIDE = 2200        # 渲染后最长边上限，控制 token 成本
MODEL = os.environ.get('DEEPSEEK_MODEL') or 'deepseek-chat'

# 缓存版本：只要改了 PROMPT / FIELDS / 路由规则就改这里，旧缓存会自动失效。
# 不加版本号会踩坑：旧缓存是旧字段结构（比如 tax_id），新代码找不到 buyer_tax_id，
# 校验会被静默跳过 —— 看起来"通过"，其实根本没校验。
SCHEMA_V = 'p5'

# 一页多票自动切分
SPLIT_ON = os.environ.get('DOC_SPLIT', '1') != '0'
MAX_SPLIT = 4          # 一页切出超过这么多块，基本可以断定切错了

PROMPT = (
    '这是一张发票或收据图片。只输出 JSON，不要解释、不要代码块。字段：\n'
    'doc_type(发票/收据/其他), '
    'title(单据顶部最大的那行标题，原样抄录，例如"增值税专用发票"或"差旅费报销汇总单"), '
    'invoice_no(只填"发票号码"，8-20 位，绝对不要包含发票代码), '
    'date(YYYY-MM-DD), seller(销售方名称), buyer(购买方名称), '
    'buyer_tax_id(购买方纳税人识别号), seller_tax_id(销售方纳税人识别号), '
    'item(主要项目名称), amount(金额合计), tax_rate(税率), tax(税额合计), '
    'total(价税合计), total_cn(价税合计的大写金额，原样抄录，例如"肆佰圆整")。\n'
    '注意：购买方和销售方各有一个税号，不要混用，也不要填成发票代码。\n'
    '要求：金额只保留数字和小数点，不要千分位、不要货币符号；看不清或没有的字段填 null。'
)

# 第二遍用的提示：同一套字段，外加「这页印了几张票」
CHECK_PROMPT = PROMPT + (
    '\n另外增加一个字段 invoice_count：这张图里一共印了几张独立的发票/收据（正常是 1；'
    '如果一页上并排或上下贴了多张不同的发票，填实际张数）。'
)

# 行程单/报销单专用抽取（和发票是两套字段，不能硬套）
TRIP_PROMPT = (
    '这是一张出行行程单或报销汇总单。只输出 JSON，不要解释、不要代码块。字段：\n'
    'doc_type(固定填"行程单"), trip_count(行程笔数，整数), '
    'period_start(行程起始日期 YYYY-MM-DD), period_end(行程结束日期 YYYY-MM-DD), '
    'total(合计金额，只保留数字和小数点), traveler(行程人或报销人的姓名/手机号), '
    'applicant_date(申请或打印日期 YYYY-MM-DD)。\n'
    '看不清或没有的字段填 null。'
)

FIELDS = ['doc_type', 'title', 'invoice_no', 'date', 'seller', 'buyer',
          'buyer_tax_id', 'seller_tax_id', 'item', 'amount', 'tax_rate', 'tax', 'total',
          'total_cn', 'trip_count', 'trip_period', 'traveler']
CN = {'doc_type': '单据类型', 'title': '单据标题', 'invoice_no': '票号', 'date': '日期',
      'seller': '销售方', 'buyer': '购买方', 'buyer_tax_id': '购买方税号',
      'seller_tax_id': '销售方税号', 'item': '项目', 'amount': '金额', 'tax_rate': '税率',
      'tax': '税额', 'total': '价税合计', 'total_cn': '价税合计大写',
      'trip_count': '行程笔数', 'trip_period': '行程起止', 'traveler': '行程人'}

# 两次结果要比对的字段（item 措辞太自由，不参与比对）
DIFF_FIELDS = ['invoice_no', 'date', 'buyer', 'seller',
               'buyer_tax_id', 'seller_tax_id', 'amount', 'tax', 'total']

# 判定为行程单的关键词（只有命中才改走行程单通道，否则一律按发票处理）。
# 注意：判断输入包含 title —— 光看 item 不可靠，模型会把 item 填成某一行的内容。
TRIP_HINTS = ('行程单', '行程明细', '行程表', '报销单', '报销汇总', '差旅费', '差旅',
              'Trip Table', 'TRIP TABLE')

VALID_RATES = {0, 0.01, 0.03, 0.06, 0.09, 0.13, 1, 3, 6, 9, 13}

# 统一社会信用代码：31 进制字符表（不含 I O S V Z）与权重，用于校验位比对
USCC_CHARS = '0123456789ABCDEFGHJKLMNPQRTUWXY'
USCC_W = [1, 3, 9, 27, 19, 26, 16, 17, 20, 29, 25, 13, 8, 24, 10, 30, 28]


def uscc_check(body17: str) -> str:
    s = sum(USCC_CHARS.index(c) * w for c, w in zip(body17, USCC_W))
    c = 31 - s % 31
    return USCC_CHARS[0 if c == 31 else c]


def uscc_ok(code: str) -> bool:
    code = (code or '').strip().upper()
    if len(code) != 18 or any(c not in USCC_CHARS for c in code):
        return False
    return uscc_check(code[:17]) == code[17]


# ---------------- 模型 ----------------
def make_client() -> OpenAI:
    key = os.environ.get('DEEPSEEK_API_KEY')
    if not key:
        raise RuntimeError('未设置 DEEPSEEK_API_KEY')
    return OpenAI(api_key=key, base_url='https://api.deepseek.com')


def to_json(text: str) -> dict:
    s = (text or '').strip()
    s = re.sub(r'^```(?:json)?|```$', '', s, flags=re.M).strip()
    a, b = s.find('{'), s.rfind('}')
    if a >= 0 and b > a:
        s = s[a:b + 1]
    return json.loads(s)


def extract_bytes(data: bytes, client: OpenAI, cache_key: str = None,
                  mime: str = 'image/png', prompt: str = None) -> dict:
    """图片字节 → 字段 dict。按内容哈希缓存，同一张图不重复计费。"""
    ck = None
    if CACHE_ON and cache_key:
        os.makedirs(CACHE, exist_ok=True)
        ck = os.path.join(CACHE, f'{cache_key}.{SCHEMA_V}.json')
        if os.path.exists(ck):
            try:
                with open(ck, encoding='utf-8') as fh:
                    return json.load(fh)
            except Exception:
                pass

    b64 = base64.b64encode(data).decode()
    last = None
    for _ in range(3):
        try:
            r = client.chat.completions.create(
                model=MODEL,
                messages=[{'role': 'user', 'content': [
                    {'type': 'text', 'text': prompt or PROMPT},
                    {'type': 'image_url',
                     'image_url': {'url': f'data:{mime};base64,{b64}'}},
                ]}],
                max_tokens=600,
            )
            data_obj = to_json(r.choices[0].message.content)
            if ck:
                try:
                    with open(ck, 'w', encoding='utf-8') as fh:
                        json.dump(data_obj, fh, ensure_ascii=False, indent=1)
                    prune_cache()          # 顺手清掉旧版本缓存，避免无限堆积
                except Exception:
                    pass
            return data_obj
        except Exception as e:
            last = e
    raise RuntimeError(f'识别失败：{type(last).__name__}: {str(last)[:120]}')


def hash_key(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:20]


_pruned = False


def prune_cache() -> int:
    """清掉不会命中的旧缓存（每个进程只做一次）。

    缓存目录只放本工具的缓存文件，命中条件是文件名等于 `<key>.<SCHEMA_V>.json`。
    所以除了当前版本的之外，其余 json 都是死文件：改了 PROMPT/FIELDS 升版本号后
    留下的旧版本，以及更早版本用过的无版本号命名。留着只占地方，还会让自检一直报警。
    """
    global _pruned
    n = 0
    if _pruned:
        return 0
    _pruned = True
    try:
        names = os.listdir(CACHE)
    except OSError:
        return 0
    alive = f'.{SCHEMA_V}.json'
    for fn in names:
        if not fn.endswith('.json') or fn.endswith(alive):
            continue
        try:
            os.remove(os.path.join(CACHE, fn))
            n += 1
        except OSError:
            pass
    return n


# ---------------- 二次采样：一致性 + 一页多票 ----------------
def _eq_str(a, b) -> bool:
    na, nb = str(a or '').strip(), str(b or '').strip()
    if na in ('', 'null') and nb in ('', 'null'):
        return True
    return na.upper() == nb.upper()


def diff_fields(a: dict, b: dict) -> list:
    """比对两次识别结果，返回人话描述的不一致项（空 = 两次一致）。"""
    out = []
    for f in DIFF_FIELDS:
        if f in ('amount', 'tax', 'total'):
            x, y = num(a.get(f)), num(b.get(f))
            if x is None or y is None:
                if x != y:
                    out.append(f'{CN.get(f, f)}一遍有值一遍没有({x} / {y})')
            elif abs(x - y) > 0.02:
                out.append(f'{CN.get(f, f)}两次不一致({x:g} / {y:g})')
        elif not _eq_str(a.get(f), b.get(f)):
            out.append(f'{CN.get(f, f)}两次不一致({a.get(f)} / {b.get(f)})')
    return out


def check_invoice(rec: dict, data: bytes, client: OpenAI, cache_key: str,
                  mime: str = 'image/png') -> list:
    """发票通道的二次采样（第一遍结果由调用方给出，不再重复抽）。

    第二遍顺带问「这页几张票」。返回人话描述的不一致项。
    两次不一致的字段不会被自动取舍——交给人工看，这正是这个功能的用处。
    """
    b = extract_bytes(data, client, cache_key + '-v2', mime, prompt=CHECK_PROMPT)
    issues = diff_fields(rec, b)

    try:
        n = int(float(str(b.get('invoice_count') or 1).strip()))
    except Exception:
        n = 1
    if n > 1:
        issues.append(f'本页疑似有 {n} 张发票，需拆页后重新上传')
    return issues


# ---------------- 单据类型分流 ----------------
def classify_rec(rec: dict) -> str:
    """判定是发票还是行程单。

    策略：**只有明确命中行程单关键词才改道**，其余一律按发票处理。
    反过来（「没读到票号就当行程单」）会把识别失败的发票误判成行程单，
    让本该报错的地方静默放过 —— 这是比漏抽更危险的错。
    """
    def blank(v):
        return str(v or '').strip().lower() in ('', 'null', 'none')

    if not blank(rec.get('invoice_no')) or not all(
            blank(rec.get(k)) for k in ('tax', 'tax_rate', 'seller_tax_id', 'buyer_tax_id')):
        return 'invoice'

    blob = ' '.join(str(rec.get(k) or '') for k in
                    ('title', 'doc_type', 'item', 'seller', 'buyer'))
    if any(h in blob for h in TRIP_HINTS):
        return 'trip'
    return 'invoice'


def _merge_trip(base: dict, blob: bytes, client: OpenAI, cache_key: str, mime: str) -> dict:
    """走行程单通道再抽一次，把笔数/起止/合计/行程人并进同一条记录。"""
    out = dict(base)
    out['_dtype'] = 'trip'
    out['doc_type'] = '行程单'
    try:
        t = extract_bytes(blob, client, cache_key + '-trip', mime, prompt=TRIP_PROMPT)
    except Exception as e:
        out['_trip_err'] = str(e)[:100]
        return out

    out['trip_count'] = t.get('trip_count')
    out['traveler'] = t.get('traveler')

    ps, pe = norm_date(t.get('period_start')), norm_date(t.get('period_end'))
    if ps:
        out['_period_start'] = ps
    if pe:
        out['_period_end'] = pe
    if ps and pe:
        out['trip_period'] = f'{ps}~{pe}'
    elif t.get('period_start') or t.get('period_end'):
        out['trip_period'] = f'{t.get("period_start") or "?"}~{t.get("period_end") or "?"}'

    total = num(t.get('total'))
    if total is not None:
        out['total'] = total
    if not out.get('date'):
        out['date'] = norm_date(t.get('applicant_date')) or t.get('applicant_date')
    return out


def _check_trip(blob: bytes, mime: str, client: OpenAI, cache_key: str, rec: dict) -> list:
    """行程单的二次采样：必须用**同一个** TRIP_PROMPT 再抽一遍。

    以前这里复用了发票通道的 CHECK_PROMPT，可发票 prompt 根本抽不出行程单的
    日期/金额/合计，于是每张行程单都会被判「两次不一致」——纯误报。
    比对的字段也换成行程单自己的：笔数、行程人、起止、合计。
    """
    try:
        t2 = extract_bytes(blob, client, cache_key + '-trip-v2', mime, prompt=TRIP_PROMPT)
    except Exception as e:
        return [f'行程单二次采样失败：{str(e)[:80]}']

    issues = []
    if not _eq_str(rec.get('trip_count'), t2.get('trip_count')):
        issues.append(f'行程笔数两次不一致({rec.get("trip_count")} / {t2.get("trip_count")})')
    if not _eq_str(rec.get('traveler'), t2.get('traveler')):
        issues.append(f'行程人两次不一致({rec.get("traveler")} / {t2.get("traveler")})')

    ps, pe = norm_date(t2.get('period_start')), norm_date(t2.get('period_end'))
    if not (_eq_str(rec.get('_period_start'), ps) and _eq_str(rec.get('_period_end'), pe)):
        issues.append(f'行程起止两次不一致({rec.get("trip_period")} / {ps}~{pe})')

    x, y = num(rec.get('total')), num(t2.get('total'))
    if x is None or y is None:
        if x != y:
            issues.append(f'合计一遍有值一遍没有({x} / {y})')
    elif abs(x - y) > 0.02:
        issues.append(f'合计两次不一致({x:g} / {y:g})')
    return issues


def _extract_one(blob: bytes, mime: str, client: OpenAI, cache_key: str, verify: bool):
    """抽一次 + 判定类型（行程单再多抽一次）。返回 (rec, extra_issues)"""
    rec = extract_bytes(blob, client, cache_key, mime)

    if classify_rec(rec) == 'trip':
        rec = _merge_trip(rec, blob, client, cache_key, mime)
        return rec, (_check_trip(blob, mime, client, cache_key, rec) if verify else [])

    if not verify:
        return rec, []

    return rec, check_invoice(rec, blob, client, cache_key, mime)


def _identity(rec: dict):
    """一条记录的「身份」，用来判断切出来的块是不是不同单据。"""
    no = str(rec.get('invoice_no') or '').strip().upper()
    if no and no != 'NULL':
        return 'inv:' + no
    if rec.get('_dtype') == 'trip':
        return 'trip:%s|%s|%s' % (rec.get('_period_start') or rec.get('trip_period'),
                                  rec.get('trip_count'), rec.get('total'))
    return None


# ---------------- 自动转正：图片歪了先把图掰正 ----------------
TESS = shutil.which('tesseract')
ORIENT_ON = os.environ.get('DOC_ORIENT', '1') != '0'
OSD_SIDE = 1600          # 缩到这个尺寸再做方向检测：0.9 秒/张，判对率不打折
OSD_MIN_CONF = 3.0       # 置信度低于这个就不转——宁可不动，也不能把好图转坏


def _osd_rotate(im) -> tuple:
    """用 tesseract 的方向检测（OSD）判断要顺时针转多少度。返回 (角度, 置信度)。

    拿不准（没装 tesseract、超时、读不出结果）一律返回 (0, 0)，即保持原样。
    失败必须是「不转」而不是报错：这是锦上添花的预处理，不能拖垮整条流水线。
    """
    if not (ORIENT_ON and TESS):
        return 0, 0.0
    tmp = None
    try:
        probe = im
        if max(probe.size) > OSD_SIDE:
            k = OSD_SIDE / max(probe.size)
            probe = probe.resize((int(probe.width * k), int(probe.height * k)),
                                 Image.LANCZOS)
        fd, tmp = tempfile.mkstemp(suffix='.png', prefix='osd_')
        with os.fdopen(fd, 'wb') as fh:
            probe.convert('RGB').save(fh, 'png')
        r = subprocess.run([TESS, tmp, '-', '--psm', '0'],
                           capture_output=True, timeout=25)
        txt = (r.stdout or b'').decode('utf-8', 'replace')
        m = re.search(r'Rotate:\s*(\d+)', txt)
        c = re.search(r'Orientation confidence:\s*([\d.]+)', txt)
        deg = int(m.group(1)) if m else 0
        conf = float(c.group(1)) if c else 0.0
        if deg not in (90, 180, 270) or conf < OSD_MIN_CONF:
            return 0, conf
        return deg, conf
    except Exception:
        return 0, 0.0
    finally:
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass


def auto_orient(im, notes: list = None, label: str = ''):
    """把侧放/倒放的票据掰正。返回 (图, 用掉的度数)。"""
    deg, conf = _osd_rotate(im)
    if not deg:
        return im, 0
    # OSD 给的 Rotate 是「顺时针转多少度能正」，PIL 的 rotate 正角度是逆时针
    out = im.rotate(-deg, expand=True)
    if notes is not None:
        notes.append(f'{label} 自动转正 {deg}°（置信度 {conf:.1f}）')
    return out, deg


# ---------------- 拆页：图片 1 页，PDF 每页 1 张 ----------------
def page_images(data: bytes, name: str, notes: list = None):
    """把一份文件拆成「可识别的图片页」。

    图片 → 一项；PDF → 每页渲染成一张 PNG（200dpi，长边 ≤2200）。
    返回 [(后缀标签, 图片字节, mime)]，PDF 的标签形如 '#p1'，会拼到文件名后面。

    图片会先做一次方向检测并自动掰正（见 auto_orient）；PDF 不做，
    因为 pymupdf 渲染时已经按 /Rotate 摆正了。
    """
    ext = os.path.splitext(name)[1].lower()

    if ext == '.pdf':
        if pymupdf is None:
            raise RuntimeError('未安装 PyMuPDF，无法处理 PDF（pip install pymupdf）')
        doc = pymupdf.open(stream=data, filetype='pdf')
        try:
            n = doc.page_count
            if n == 0:
                raise ValueError('PDF 里没有页面')
            if n > MAX_PDF_PAGES:
                raise ValueError(f'共 {n} 页，超过单份上限 {MAX_PDF_PAGES} 页，请拆分后再传')
            mat = pymupdf.Matrix(PDF_DPI / 72.0, PDF_DPI / 72.0)
            out = []
            for i in range(n):
                pix = doc.load_page(i).get_pixmap(
                    matrix=mat, colorspace=pymupdf.csRGB, alpha=False)
                im = Image.open(io.BytesIO(pix.tobytes('png')))
                if max(im.size) > MAX_SIDE:
                    k = MAX_SIDE / max(im.size)
                    im = im.resize((int(im.width * k), int(im.height * k)), Image.LANCZOS)
                buf = io.BytesIO()
                im.save(buf, 'png', optimize=True)
                out.append((f'#p{i + 1}', buf.getvalue(), 'image/png'))
            return out
        finally:
            doc.close()

    # 图片：真解码一次，防伪装文件；同时按实际格式决定 mime（扩展名可能撒谎）
    try:
        probe = Image.open(io.BytesIO(data))
        probe.verify()
        im = Image.open(io.BytesIO(data))       # verify() 之后对象不可再用，重新打开
        im.load()
    except Exception:
        raise ValueError('不是有效的图片文件')

    fmt = (im.format or '').upper()

    # 自动转正：手机拍的票经常侧放或倒放，模型读歪图会错字段
    im, turned = auto_orient(im, notes, name)
    if turned:
        fmt = ''                                 # 像素变了，原始字节不能再用

    if max(im.size) > MAX_SIDE:
        k = MAX_SIDE / max(im.size)
        im = im.resize((int(im.width * k), int(im.height * k)), Image.LANCZOS)
        fmt = ''                                 # 尺寸变了，原始字节不能再用
        buf = io.BytesIO()
        im.convert('RGB').save(buf, 'png')
        return [('', buf.getvalue(), 'image/png')]

    if fmt in ('PNG',):
        return [('', data, 'image/png')]
    if fmt in ('JPEG', 'JPG', 'MPO'):
        return [('', data, 'image/jpeg')]
    # webp / bmp / 其他 → 统一转 PNG，避免接口对 mime 挑食
    buf = io.BytesIO()
    im.convert('RGB').save(buf, 'png')
    return [('', buf.getvalue(), 'image/png')]


# ---------------- 一页多票：自动切分 ----------------
def _runs(flags, min_len):
    """找出连续 True 的区间，只保留长度够的"""
    out, i, n = [], 0, len(flags)
    while i < n:
        if flags[i]:
            j = i
            while j < n and flags[j]:
                j += 1
            if j - i >= min_len:
                out.append((i, j))
            i = j
        else:
            i += 1
    return out


def split_regions(data: bytes, mime: str = 'image/png'):
    """投影法找出一页里的多张单据，返回 [(bbox, png_bytes)]。

    原理：发票几乎都有边框，边框让「整列/整行没有任何墨点」只可能出现在单据之间，
    不会出现在单据内部。所以只沿真正的空白带切，单张票不会被切碎。

    保守策略：切不出 2~MAX_SPLIT 块就返回 1 块（原图），由上层回退整页。
    白底/扫描件/导出件效果好；深色或花背景的拍照件可能切不动（宁可不动，也不切错）。
    """
    if not SPLIT_ON or (mime or '').lower() == 'application/pdf':
        return [(None, data)]
    try:
        gray = Image.open(io.BytesIO(data)).convert('L')
    except Exception:
        return [(None, data)]

    W, H = gray.size
    if W < 40 or H < 40:
        return [(None, data)]

    scale = 1.0
    if max(W, H) > 1400:                      # 分析用缩略图，够判断空白带
        scale = 1400.0 / max(W, H)
        small = gray.resize((max(1, int(W * scale)), max(1, int(H * scale))),
                            Image.BILINEAR)
    else:
        small = gray

    arr = np.asarray(small, dtype=np.uint8)
    bg = float(np.percentile(arr, 90))
    thr = bg - 55.0
    if thr < 40:                              # 整图偏暗，阈值不可靠，直接不切
        return [(None, data)]
    mask = arr < thr
    if mask.sum() < 0.002 * mask.size:
        return [(None, data)]

    ys = np.flatnonzero(mask.any(axis=1))
    xs = np.flatnonzero(mask.any(axis=0))
    if ys.size == 0 or xs.size == 0:
        return [(None, data)]
    y0, y1 = int(ys[0]), int(ys[-1]) + 1
    x0, x1 = int(xs[0]), int(xs[-1]) + 1
    if y1 - y0 < 20 or x1 - x0 < 20:
        return [(None, data)]

    sub = mask[y0:y1, x0:x1]
    sh, sw = sub.shape

    # 列方向空白带 → 竖切。注意：贴着内容边界的空白带是页边距，不是分隔带
    col_empty = sub.sum(axis=0) <= max(1, int(0.0015 * sh))
    col_cuts = [(a + b) // 2 for a, b in _runs(col_empty, max(8, int(0.012 * sw)))
                if a > 0 and b < sw]
    slabs_x = [0] + col_cuts + [sw]

    regions = []
    for i in range(len(slabs_x) - 1):
        cx0, cx1 = slabs_x[i], slabs_x[i + 1]
        if cx1 - cx0 < max(12, int(0.05 * sw)):
            continue
        rsub = sub[:, cx0:cx1]
        row_empty = rsub.sum(axis=1) <= max(1, int(0.0015 * max(1, cx1 - cx0)))
        row_cuts = [(a + b) // 2 for a, b in _runs(row_empty, max(6, int(0.010 * sh)))
                    if a > 0 and b < sh]
        slabs_y = [0] + row_cuts + [sh]
        for j in range(len(slabs_y) - 1):
            ry0, ry1 = slabs_y[j], slabs_y[j + 1]
            if ry1 - ry0 < max(10, int(0.04 * sh)):
                continue
            regions.append((x0 + cx0, y0 + ry0, x0 + cx1, y0 + ry1))

    # 过滤碎片
    content_area = float((x1 - x0) * (y1 - y0))
    regions = [r for r in regions
               if (r[2] - r[0]) * (r[3] - r[1]) >= 0.06 * content_area]
    if len(regions) < 2 or len(regions) > MAX_SPLIT:
        return [(None, data)]

    # 几何合理性：一张票不会长成 5:1 的细长条。
    # 真实案例：滴滴行程单的「抬头」和「明细表」之间有一条全宽空白带，
    # 切出来是 1338x250（宽高比 5.35），显然不是一张票 —— 直接放弃切分。
    for (a, b, c, d) in regions:
        ar = (c - a) / max(1.0, float(d - b))
        if ar < 0.35 or ar > 4.5:
            return [(None, data)]

    src = Image.open(io.BytesIO(data)).convert('RGB')
    pad = 6
    out = []
    for (a, b, c, d) in regions:
        A, B = max(0, int(round(a / scale)) - pad), max(0, int(round(b / scale)) - pad)
        C, D = min(W, int(round(c / scale)) + pad), min(H, int(round(d / scale)) + pad)
        if C - A < 30 or D - B < 30:
            return [(None, data)]
        buf = io.BytesIO()
        src.crop((A, B, C, D)).save(buf, 'png')
        out.append(((A, B, C, D), buf.getvalue()))
    return out


def extract_page(blob: bytes, mime: str, label: str, client: OpenAI,
                 verify: bool = False, split: bool = None):
    """只做「切分 + 抽取」，不做校验。返回 rec 列表（切分成功时多条）。

    拆成两步是为了让批量处理能并发抽取、再按顺序校验——
    票号判重依赖顺序，并发校验会互相踩。
    """
    if split is None:
        split = SPLIT_ON
    regions = split_regions(blob, mime) if split else [(None, blob)]

    if len(regions) > 1:
        recs = []
        for i, (_bbox, rb) in enumerate(regions, 1):
            sub = f'{label}#r{i}'
            try:
                rec, extra = _extract_one(rb, 'image/png', client, hash_key(rb), verify)
            except Exception as e:
                rec, extra = {}, [f'识别失败：{str(e)[:120]}']
            rec['_file'] = sub
            rec['_extra'] = list(extra)
            recs.append(rec)

        ids = [_identity(r) for r in recs]
        if all(ids) and len(set(ids)) == len(ids):
            return recs
        # 切分不可信 → 回退整页

    try:
        rec, extra = _extract_one(blob, mime, client, hash_key(blob), verify)
    except Exception as e:
        rec, extra = {}, [f'识别失败：{str(e)[:120]}']
    rec['_file'] = label
    rec['_extra'] = list(extra)
    return [rec]


def finalize_page(recs, seen: dict):
    """给抽取结果补上校验问题。必须串行、按顺序调用。"""
    for rec in recs:
        extra = rec.pop('_extra', []) or []
        rec['_issues'] = validate(rec, seen, rec.get('_file')) + list(extra)
    return recs


def process_page(blob: bytes, mime: str, label: str, client: OpenAI, seen: dict,
                 verify: bool = False, split: bool = None):
    """抽取 + 校验一步到位（网页与自动流水线用这个）。"""
    return finalize_page(extract_page(blob, mime, label, client, verify, split), seen)


# ---------------- 校验 ----------------
def num(v):
    if v in (None, ''):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = re.sub(r'[¥￥,，\s元]', '', str(v))
    m = re.search(r'-?\d+(?:\.\d+)?', s)
    return float(m.group()) if m else None


def norm_date(v):
    if not v:
        return None
    s = str(v).strip()
    for fmt in ('%Y-%m-%d', '%Y/%m/%d', '%Y年%m月%d日', '%Y.%m.%d', '%Y%m%d'):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return None


# 人民币大写 → 数字。解析不了就返回 None（宁可不算，也不误报）
CN_DIGITS = {'零': 0, '壹': 1, '贰': 2, '叁': 3, '肆': 4, '伍': 5, '陆': 6, '柒': 7,
             '捌': 8, '玖': 9, '一': 1, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6,
             '七': 7, '八': 8, '九': 9, '两': 2}
CN_UNITS = {'拾': 10, '十': 10, '佰': 100, '百': 100, '仟': 1000, '千': 1000}
CN_BIG = {'万': 10000, '亿': 100000000}


def cn_money_to_num(s):
    """把「肆佰圆整」「壹仟叁佰玖拾玖元玖角捌分」这类大写金额转成数字。"""
    if not s:
        return None
    t = ''.join(ch for ch in str(s) if not ch.isspace())
    for junk in ('人民币', '￥', '¥', '整', '正'):
        t = t.replace(junk, '')
    t = t.replace('圆', '元')          # 发票上「圆」和「元」都有人写
    if not t:
        return None
    yuan_part, sep, rest = t.partition('元')
    if not sep:
        return None

    def parse_int(x):
        total = section = num_ = 0
        for ch in x:
            if ch in CN_DIGITS:
                num_ = CN_DIGITS[ch]
            elif ch in CN_UNITS:
                section += (num_ if num_ else 1) * CN_UNITS[ch]
                num_ = 0
            elif ch in CN_BIG:
                section = (section + num_) * CN_BIG[ch]
                total += section
                section = num_ = 0
            else:
                return None
        return total + section + num_

    iv = parse_int(yuan_part) if yuan_part else 0
    if iv is None:
        return None
    jiao = fen = 0
    if rest:
        if '角' in rest:
            a, _, rest = rest.partition('角')
            if a:
                if a[-1] not in CN_DIGITS:
                    return None
                jiao = CN_DIGITS[a[-1]]
        if '分' in rest:
            b = rest.split('分')[0]
            if b:
                if b[-1] not in CN_DIGITS:
                    return None
                fen = CN_DIGITS[b[-1]]
    return round(iv + jiao / 10 + fen / 100, 2)


def validate(rec: dict, seen: dict, fname: str = None) -> list:
    """返回问题列表（空 = 通过）。所有判断都在本地做。"""
    issues = []
    fname = fname or rec.get('_file') or ''

    # 行程单走另一套规则：它没有票号/税额，用发票规则只会得到一堆假警报
    if rec.get('_dtype') == 'trip':
        return _validate_trip(rec, seen, fname)

    # 1 必填。金额不是无条件必填：定额发票/出租车票只有面额合计，没有独立的金额行
    for k in ('invoice_no', 'date', 'total'):
        if rec.get(k) in (None, '', 'null'):
            issues.append(f'缺{CN[k]}')
    if rec.get('tax') not in (None, '', 'null') and rec.get('amount') in (None, '', 'null'):
        issues.append(f'缺{CN["amount"]}')

    # 2 合计自洽
    a, t, tot = num(rec.get('amount')), num(rec.get('tax')), num(rec.get('total'))
    if a is not None and tot is not None:
        calc = a + (t or 0)
        if abs(calc - tot) > 0.02:
            issues.append(f'合计不符(金额{a:g}+税{t or 0:g}={calc:g}≠{tot:g})')

    # 2b 大小写交叉校验：小写错一位时，大写往往还是对的，这是免费的独立冗余
    cn_txt = str(rec.get('total_cn') or '').strip()
    if cn_txt and cn_txt.lower() != 'null' and tot is not None:
        cn_val = cn_money_to_num(cn_txt)
        if cn_val is not None and abs(cn_val - tot) > 0.02:
            issues.append(f'大小写金额不一致(小写{tot:g} / 大写"{cn_txt}"={cn_val:g})')

    # 3 日期
    d = norm_date(rec.get('date'))
    if d:
        rec['date'] = d
        dd = date.fromisoformat(d)
        if dd > date.today():
            issues.append('日期在未来')
        if dd.year < 2000:
            issues.append('日期异常(早于2000年)')

    # 4 税号：格式 + 校验位。校验位能抓住单字符错（例如把 7 读成 T），肉眼完全看不出来
    for k in ('buyer_tax_id', 'seller_tax_id'):
        tid = str(rec.get(k) or '').strip().upper()
        if not tid or tid == 'NULL':
            continue
        # 有些票只有一个税号，模型可能把同一个值同时填进两栏，不算错
        if not re.fullmatch(r'[0-9A-Z]{18}', tid):
            issues.append(f'{CN[k]}格式不符(应18位)')
        elif not uscc_ok(tid):
            issues.append(f'{CN[k]}校验位不符({tid})')

    # 5 税率
    rate = rec.get('tax_rate')
    if rate not in (None, '', 'null'):
        r = num(rate)
        if r is not None and r not in VALID_RATES:
            issues.append(f'税率异常({rate})')

    # 6 票号
    no = str(rec.get('invoice_no') or '').strip()
    if no and no.lower() != 'null':
        if not re.fullmatch(r'[0-9A-Za-z]{8,20}', no):
            issues.append(f'票号存疑({len(no)}位:{no})')
        if no in seen:
            issues.append(f'票号重复(与{seen[no]}重复)')
        else:
            seen[no] = fname

    return issues


def _validate_trip(rec: dict, seen: dict, fname: str) -> list:
    """行程单/报销单的校验：笔数、起止日期、合计金额、重复报销。

    注意这里是「另一套」规则：行程单没有票号和税额，硬套发票规则只会误报。
    """
    issues = []

    # 1 笔数
    cnt = num(rec.get('trip_count'))
    if cnt is None:
        issues.append('缺行程笔数')
    elif cnt < 1:
        issues.append(f'行程笔数异常({rec.get("trip_count")})')
    elif abs(cnt - round(cnt)) > 1e-6:
        issues.append(f'行程笔数不是整数({rec.get("trip_count")})')

    # 2 合计金额
    tot = num(rec.get('total'))
    if tot is None:
        issues.append('缺合计金额')
    elif tot <= 0:
        issues.append(f'合计金额异常({tot:g})')

    # 3 行程起止
    ps = norm_date(rec.get('_period_start'))
    pe = norm_date(rec.get('_period_end'))
    if ps and pe:
        if ps > pe:
            issues.append('行程起止日期颠倒')
        else:
            rec['trip_period'] = f'{ps}~{pe}'
        if date.fromisoformat(pe) > date.today():
            issues.append('行程结束日期在未来')
    elif not rec.get('trip_period'):
        issues.append('缺行程起止日期')

    # 4 重复报销：同一段行程 + 同一笔数 + 同一金额，出现两次就有问题
    if tot is not None:
        key = 'trip|%s|%s|%s' % (ps or rec.get('trip_period'), cnt, round(tot, 2))
        if key in seen:
            issues.append(f'疑似重复报销(与{seen[key]}重复)')
        else:
            seen[key] = fname

    return issues


# ---------------- 行程单 ↔ 发票 交叉核对 ----------------
CROSS_TAG = '[交叉核对] '

# 这些二字词太通用，撞上它们不能说明是同一家供应商
GENERIC_BIGRAMS = {'服务', '有限', '公司', '运输', '费用', '发票', '行程', '合计',
                   '金额', '税号', '客运', '出行', '备注', '电子', '普通', '技术'}


def _bigrams(s) -> set:
    t = ''.join(str(s or '').split())
    return {t[i:i + 2] for i in range(len(t) - 1)}


def same_vendor(trip: dict, inv: dict) -> bool:
    """粗判两份单据是否来自同一家供应商（靠二维字符/词块重合）。

    没有这一步，就只能拿「金额接近」硬配：实测 k=5 张无关发票时误报率 61.65%，
    用户会很快开始无视所有告警。加上之后误报率降到 0。
    """
    a = _bigrams(trip.get('item')) | _bigrams(trip.get('seller'))
    b = _bigrams(inv.get('seller')) | _bigrams(inv.get('item')) | _bigrams(inv.get('buyer'))
    return bool((a & b) - GENERIC_BIGRAMS)


def cross_check(rows: list) -> list:
    """同一批里同时有行程单和发票时，核对金额是否对得上。

    只在「金额本来就接近」的票据之间比：
        行程单 246.10，批里有张 246.11 的发票 → 报「与发票金额不符」
        行程单 246.10，批里只有张 88 元的发票 → 不报（大概率不是同一笔）

    如果无脑拿行程单去比全批所有发票，一个正常批次里塞几张无关发票就会满屏误报。

    这个函数是幂等的：先清掉自己加的标记再重算，所以网页每次上传后可以重复调用。
    """
    for r in rows:
        r['_issues'] = [i for i in (r.get('_issues') or [])
                        if not str(i).startswith(CROSS_TAG)]

    trips = [r for r in rows if r.get('_dtype') == 'trip']
    invs = [r for r in rows if r.get('_dtype') != 'trip']
    if not trips or not invs:
        return rows

    for t in trips:
        tot = num(t.get('total'))
        if tot is None:
            continue
        exact, near = None, []
        for i in invs:
            it = num(i.get('total'))
            if it is None:
                continue
            diff = abs(it - tot)
            if diff <= 0.02:
                exact = i
                break
            # 两个条件都要满足：金额接近 + 看着像同一家供应商
            if diff <= max(1.0, 0.2 * abs(tot)) and same_vendor(t, i):
                near.append((diff, i))
        if exact is not None or not near:
            continue                      # 对上了，或压根没有可比的对象
        near.sort(key=lambda x: x[0])
        cand = near[0][1]
        t['_issues'].append(
            f'{CROSS_TAG}与发票金额不符(行程单 {tot:g} / 发票 {num(cand.get("total")):g})')

    return rows


def cross_bad_count(rows: list) -> int:
    return sum(1 for r in rows
               if any(str(i).startswith(CROSS_TAG) for i in (r.get('_issues') or [])))


# ---------------- Excel ----------------
def build_xlsx(rows: list) -> bytes:
    wb = openpyxl.Workbook()
    head_fill = PatternFill('solid', fgColor='1F3A5F')
    head_font = Font(color='FFFFFF', bold=True, size=10.5)
    bad_fill = PatternFill('solid', fgColor='FCE4E1')
    thin = Side(style='thin', color='D9D9D9')
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    def head(ws, ncol):
        for c in range(1, ncol + 1):
            cell = ws.cell(row=1, column=c)
            cell.fill, cell.font = head_fill, head_font
            cell.alignment = Alignment(horizontal='center', vertical='center')
        ws.freeze_panes = 'A2'
        ws.row_dimensions[1].height = 26

    ws = wb.active
    ws.title = '明细'
    cols = ['文件'] + [CN[k] for k in FIELDS] + ['金额(数)', '税额(数)', '价税合计(数)', '问题']
    ws.append(cols)
    for r in rows:
        ws.append([r.get('_file', '')] +
                  [r.get(k) if r.get(k) not in ('', None) else '' for k in FIELDS] +
                  [num(r.get('amount')), num(r.get('tax')), num(r.get('total')),
                   '；'.join(r.get('_issues') or [])])
        if r.get('_issues'):
            for c in range(1, len(cols) + 1):
                ws.cell(row=ws.max_row, column=c).fill = bad_fill
    head(ws, len(cols))
    widths = [22, 10, 22, 16, 12, 24, 24, 20, 20, 18, 12, 8, 11, 13, 22, 10,
              22, 14, 12, 12, 13, 44]
    for i, w in enumerate(widths[:len(cols)], start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    # 加筛选：单据类型一列就能把发票和行程单分开看
    ws.auto_filter.ref = f'A1:{get_column_letter(len(cols))}{max(1, ws.max_row)}'
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.border = border
            c.alignment = Alignment(vertical='center')
    # 数值列：文件 + 各字段之后，接下来三列
    for off in (1, 2, 3):
        letter = get_column_letter(1 + len(FIELDS) + off)
        for c in ws[letter][1:]:
            c.number_format = '#,##0.00'

    ws2 = wb.create_sheet('异常')
    ws2.append(['文件', '票号', '问题', '金额', '价税合计'])
    bad = [r for r in rows if r.get('_issues')]
    for r in bad:
        ws2.append([r.get('_file', ''), r.get('invoice_no') or '',
                    '；'.join(r['_issues']), num(r.get('amount')), num(r.get('total'))])
    head(ws2, 5)
    for i, w in enumerate([22, 16, 52, 12, 13], start=1):
        ws2.column_dimensions[get_column_letter(i)].width = w
    if not bad:
        ws2.append(['—', '', '无异常，全部通过', '', ''])

    ws3 = wb.create_sheet('汇总')
    inv = [r for r in rows if r.get('_dtype') != 'trip']
    trp = [r for r in rows if r.get('_dtype') == 'trip']
    ws3.append(['项目', '数值'])
    ws3.append(['处理张数', len(rows)])
    ws3.append(['通过张数', len(rows) - len(bad)])
    ws3.append(['异常张数', len(bad)])
    ws3.append(['发票张数', len(inv)])
    ws3.append(['发票价税合计', round(sum(num(r.get('total')) or 0 for r in inv), 2)])
    ws3.append(['行程单张数', len(trp)])
    ws3.append(['行程单合计金额', round(sum(num(r.get('total')) or 0 for r in trp), 2)])
    if inv and trp:
        ws3.append(['行程单-发票金额不符', cross_bad_count(rows)])
    ws3.append(['生成时间', datetime.now().strftime('%Y-%m-%d %H:%M')])
    ws3.append([])
    # 这里必须分开统计：行程单和它的发票往往覆盖同一笔钱，相加就是重复计算
    ws3.append(['说明', '行程单与发票可能是同一笔支出，两者金额不要相加'])
    head(ws3, 2)
    ws3.column_dimensions['A'].width = 16
    ws3.column_dimensions['B'].width = 22
    for c in ws3['B'][1:]:
        c.number_format = '#,##0.00'

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
