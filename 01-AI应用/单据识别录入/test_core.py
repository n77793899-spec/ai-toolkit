# -*- coding: utf-8 -*-
"""纯逻辑单测：不联网，秒级跑完。覆盖比对、校验、拆页校验。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core

fails = []


def check(name, cond, extra=''):
    print(('  PASS  ' if cond else '  FAIL  ') + name + (f'   {extra}' if extra else ''))
    if not cond:
        fails.append(name)


print('== 1. 两次结果比对 diff_fields ==')
a = {'invoice_no': '1', 'date': '2026-01-01', 'amount': 100, 'tax': 6, 'total': 106}
check('完全一致 → 无差异', core.diff_fields(a, dict(a)) == [])

b = dict(a, invoice_no='2', total=107.5)
d = core.diff_fields(a, b)
check('票号不同被抓', any('票号' in x for x in d), str(d))
check('合计不同被抓', any('价税合计' in x for x in d), str(d))
check('金额一致不误报', not any('金额' in x for x in d), str(d))

check('金额差 0.01 在容差内', core.diff_fields({'amount': 100}, {'amount': 100.01}) == [])
check('金额差 0.03 要报', core.diff_fields({'amount': 100}, {'amount': 100.03}) != [])
check('两边都空算一致', core.diff_fields({'buyer': None}, {'buyer': 'null'}) == [])
check('一边空一边有要报', core.diff_fields({'buyer': None}, {'buyer': 'X'}) != [])
check('大小写不敏感', core.diff_fields({'invoice_no': 'ab12'}, {'invoice_no': 'AB12'}) == [])
check('金额千分位不影响比对',
      core.diff_fields({'amount': '12,800.00'}, {'amount': 12800}) == [])

print('== 2. 校验规则 validate ==')
seen = {}
r = {'invoice_no': '01842369', 'date': '2026-11-02',
     'amount': 3600, 'tax': 468, 'total': 4680,
     'buyer_tax_id': '91440400MA4KX2R099'}
iss = core.validate(r, seen, 'a.png')
check('合计不符被抓', any('合计不符' in x for x in iss), str(iss))
check('合法税号不误报', not any('税号' in x for x in iss), str(iss))

r2 = {'invoice_no': '01842369', 'date': '2026-11-02', 'amount': 100, 'total': 100}
iss2 = core.validate(r2, seen, 'b.png')
check('票号跨文件重复被抓', any('票号重复' in x for x in iss2), str(iss2))

r3 = {'invoice_no': '0184', 'date': '2026-11-02', 'amount': 100, 'total': 100}
check('票号位数异常被抓', any('票号存疑' in x for x in core.validate(r3, {}, 'c.png')))

r4 = {'invoice_no': '01842370', 'date': '2026-11-02', 'total': 50}
iss4 = core.validate(r4, {}, 'd.png')
check('定额票缺金额不误报', not any('缺金额' in x for x in iss4), str(iss4))

r5 = {'invoice_no': '01842371', 'date': '2026-11-02', 'tax': 6, 'total': 106}
check('有税额却缺金额要报', any('缺金额' in x for x in core.validate(r5, {}, 'e.png')))

print('== 3. 统一社会信用代码校验位 ==')
check('合法码通过', core.uscc_ok('91440400MA4KX2R099'))
check('错一位被识破', not core.uscc_ok('91440400MA4KX2R098'))
check('末位改字母被识破', not core.uscc_ok('91440400MA4KX2R09W'))
check('17 位被识破', not core.uscc_ok('91440400MA4KX2R09'))

print('== 4. 拆页与格式校验 page_images ==')
try:
    core.page_images(b'not really a png', 'x.png')
    check('垃圾字节被拒', False)
except Exception as e:
    check('垃圾字节被拒', isinstance(e, ValueError), type(e).__name__)

try:
    core.page_images(b'%PDF-1.4 broken', 'x.pdf')
    check('损坏 PDF 被拒', False)
except Exception as e:
    check('损坏 PDF 被拒', True, type(e).__name__)

png = os.path.join(core.HERE, 'samples', '01_普通发票.png')
if os.path.exists(png):
    pages = core.page_images(open(png, 'rb').read(), '01_普通发票.png')
    check('图片返回 1 页', len(pages) == 1 and pages[0][2] == 'image/png')
else:
    # 样例文件缺了要报错，不能静默跳过——少跑一条断言等于 CI 少一道防线
    check('图片返回 1 页（样例缺失）', False, 'samples/01_普通发票.png 不在仓库里')


def _synth_pdf3():
    """现场合成一份 3 页 PDF：真实票据样本不进仓库，但「PDF 拆成 3 页」这条断言必须一直能跑。"""
    import tempfile
    import pymupdf
    path = os.path.join(tempfile.mkdtemp(prefix='pdf3_'), '三页发票.pdf')
    doc = pymupdf.open()
    for i in range(3):
        page = doc.new_page()
        page.insert_text((72, 120), f'发票样本 第 {i + 1} 页 / 共 3 页',
                          fontsize=18, fontname='china-s')
    doc.save(path)
    doc.close()
    return path


pdf = os.path.join(core.HERE, 'samples_pdf', '三页发票.pdf')
if not os.path.exists(pdf):
    pdf = _synth_pdf3()
pages = core.page_images(open(pdf, 'rb').read(), os.path.basename(pdf))
check('PDF 拆成 3 页', len(pages) == 3, str(len(pages)))
check('页标签正确', [p[0] for p in pages] == ['#p1', '#p2', '#p3'],
      str([p[0] for p in pages]))

print('== 5. 一页多票切分 split_regions ==')
multi = os.path.join(core.HERE, 'samples_multi')
single = os.path.join(core.HERE, 'samples2')
cases = [
    (os.path.join(multi, '一页贴两张.png'), 2, '横排两张'),
    (os.path.join(multi, '上下两张.png'), 2, '上下两张'),
    (os.path.join(multi, '三张不同票.png'), 3, '三张不同票'),
    (os.path.join(multi, '三张并排.png'), 3, '三张同号（切得开）'),
    (os.path.join(single, '01_专票_多云明细.png'), 1, '单张专票不误切'),
    (os.path.join(single, '03_普通发票_办公用品.png'), 1, '单张普通发票不误切'),
    (os.path.join(single, '04_出租车票.png'), 1, '单张出租车票不误切'),
    (os.path.join(single, '06_专票_手机翻拍.jpg'), 1, '灰底翻拍件不切'),
    (os.path.join(core.HERE, 'samples', '01_普通发票.png'), 1, '早期样例不误切'),
]
for p, want, name in cases:
    if not os.path.exists(p):
        continue
    mime = 'image/jpeg' if p.lower().endswith('.jpg') else 'image/png'
    got = len(core.split_regions(open(p, 'rb').read(), mime))
    check(f'{name} → {want} 块', got == want, f'实际 {got}')

# 关了开关就应该永远返回 1 块
core.SPLIT_ON = False
p1 = os.path.join(multi, '一页贴两张.png')
if os.path.exists(p1):
    check('DOC_SPLIT=0 时不切', len(core.split_regions(open(p1, 'rb').read())) == 1)
core.SPLIT_ON = True

print('== 6. 单据类型分流 + 行程单规则 ==')
check('有票号 → 发票',
      core.classify_rec({'invoice_no': '26447000002438055787'}) == 'invoice')
check('有税额 → 发票',
      core.classify_rec({'invoice_no': None, 'tax': 7.16}) == 'invoice')
check('行程单关键词 → 行程单',
      core.classify_rec({'invoice_no': None, 'tax': None,
                         'item': '滴滴出行行程单'}) == 'trip')
check('读不到票号也不误判成行程单',
      core.classify_rec({'invoice_no': None, 'tax': None,
                         'item': '办公用品'}) == 'invoice')

seen_trip = {}
t = {'_dtype': 'trip', 'trip_count': 8, 'total': 246.10,
     '_period_start': '2026-10-07', '_period_end': '2026-11-22'}
iss = core.validate(t, seen_trip, 'a.pdf')
check('正常行程单零告警', iss == [], str(iss))
check('行程单不报「缺票号」', not any('票号' in x for x in iss))

t2 = dict(t)
iss2 = core.validate(t2, seen_trip, 'b.pdf')
check('重复报销被抓', any('重复报销' in x for x in iss2), str(iss2))

t3 = {'_dtype': 'trip', 'trip_count': 0, 'total': -5,
      '_period_start': '2026-11-22', '_period_end': '2026-10-07'}
iss3 = core.validate(t3, {}, 'c.pdf')
check('笔数/金额/日期颠倒各自报警', len(iss3) >= 3, str(iss3))

check('行程单身份能区分不同合计',
      core._identity(t) != core._identity(dict(t, total=100)))

print('== 7. 行程单 ↔ 发票 交叉核对 ==')


def _trip(tot):
    return {'_dtype': 'trip', '_file': 't.pdf', 'total': tot,
            'item': '滴滴出行行程单', '_issues': []}


def _inv(tot, seller='广东横琴滴滴畅行科技有限公司'):
    return {'_dtype': 'invoice', '_file': 'i.pdf', 'total': tot,
            'seller': seller, '_issues': []}


r1 = [_trip(246.10), _inv(246.10)]
core.cross_check(r1)
check('金额一致不报警', core.cross_bad_count(r1) == 0, str(r1[0]['_issues']))

r2 = [_trip(246.10), _inv(246.50)]
core.cross_check(r2)
check('金额差 4 毛要报', core.cross_bad_count(r2) == 1, str(r2[0]['_issues']))

r_tol = [_trip(246.10), _inv(246.11)]
core.cross_check(r_tol)
check('1 分以内算一致（四舍五入容差）', core.cross_bad_count(r_tol) == 0,
      str(r_tol[0]['_issues']))

r3 = [_trip(246.10), _inv(88.00)]
core.cross_check(r3)
check('无关发票不误报', core.cross_bad_count(r3) == 0, str(r3[0]['_issues']))

r_v = [_trip(246.10), _inv(246.50, seller='广州文具批发有限公司')]
core.cross_check(r_v)
check('金额接近但供应商不同 → 不报', core.cross_bad_count(r_v) == 0, str(r_v[0]['_issues']))

check('供应商同款能认出', core.same_vendor({'item': '滴滴出行行程单'},
                                          {'seller': '广东横琴滴滴畅行科技有限公司'}))
check('通用词不算同款', not core.same_vendor({'item': '服务费'}, {'seller': '某某服务有限公司'}))
check('行程单无文本则放弃比对', not core.same_vendor({'item': ''}, {'seller': '滴滴畅行'}))

r4 = [_trip(246.10)]
core.cross_check(r4)
check('只有行程单不报', core.cross_bad_count(r4) == 0)

core.cross_check(r2)
core.cross_check(r2)
check('重复调用不叠加标记',
      len([i for i in r2[0]['_issues'] if '交叉核对' in str(i)]) == 1, str(r2[0]['_issues']))

r2[1]['total'] = 246.10
core.cross_check(r2)
check('金额改对后标记自动消失', core.cross_bad_count(r2) == 0, str(r2[0]['_issues']))

print('== 8. 大写金额解析与交叉校验 ==')
cases = [
    ('肆佰圆整', 400.00), ('壹仟叁佰玖拾玖元玖角捌分', 1399.98),
    ('贰佰肆拾陆圆壹角整', 246.10), ('壹万贰仟捌佰元整', 12800.00),
    ('叁佰伍拾陆圆柒角', 356.70), ('零元整', 0.00), ('拾元整', 10.00),
]
for txt, want in cases:
    got = core.cn_money_to_num(txt)
    check(f'解析 {txt}', got is not None and abs(got - want) < 0.005, f'得到 {got}')
check('解析不了返回 None（不误报）', core.cn_money_to_num('abc') is None)
check('没有「元」也返回 None', core.cn_money_to_num('肆佰') is None)

base_rec = {'invoice_no': '01842369', 'date': '2026-11-02',
            'amount': 377.36, 'tax': 22.64, 'total': 400.00,
            'total_cn': '肆佰圆整'}
check('大小写一致不报警', core.validate(dict(base_rec), {}, 'a.png') == [],
      str(core.validate(dict(base_rec), {}, 'a.png')))

bad = dict(base_rec, total_cn='壹仟圆整')
iss = core.validate(bad, {}, 'b.png')
check('大小写不一致被抓', any('大小写' in x for x in iss), str(iss))

# 小写被读错一位，大写仍是对的 —— 这正是加这道校验的目的
typo = dict(base_rec, total=4000.00, total_cn='肆佰圆整')
iss2 = core.validate(typo, {}, 'c.png')
check('小写错一位能被大写抓住', any('大小写' in x for x in iss2), str(iss2))

no_cn = dict(base_rec)
no_cn['total_cn'] = None
check('没有大写字段不误报', not any('大小写' in x for x in core.validate(no_cn, {}, 'd.png')))

print('== 9. 归档不覆盖同名原件 ==')
# 回归用：以前同一秒撞名会走 shutil.move 的复制覆盖分支，把已归档的原件冲掉
import tempfile
import shutil
import watch

_tmp = tempfile.mkdtemp(prefix='arc_')
watch.ARCHIVE = os.path.join(_tmp, '已处理')
watch.OUTDIR = _tmp
watch.LOG = os.path.join(_tmp, 'log.txt')
os.makedirs(watch.ARCHIVE)

_srcs = []
for _i in range(3):
    _d = os.path.join(_tmp, f'in{_i}')
    os.makedirs(_d)
    _p = os.path.join(_d, '发票.png')          # 三份同名
    with open(_p, 'wb') as _fh:
        _fh.write(b'CONTENT-%d' % _i)
    _srcs.append(_p)

_outs = [watch.archive_file(_p) for _p in _srcs]
_names = [os.path.basename(o) for o in _outs if o]
check('三个同名文件都归档成功', None not in _outs and len(_names) == 3, str(_names))
check('归档名互不相同', len(set(_names)) == 3, str(_names))
check('内容没被覆盖',
      sorted(open(o, 'rb').read() for o in _outs if o)
      == [b'CONTENT-0', b'CONTENT-1', b'CONTENT-2'])
shutil.rmtree(_tmp, ignore_errors=True)

print('== 10. 不会命中的旧缓存自动清理 ==')
# 缓存目录只放本工具的缓存，命中条件 = 文件名恰为 <key>.<SCHEMA_V>.json
_ctmp = tempfile.mkdtemp(prefix='cache_')
_old_cache = core.CACHE
core.CACHE = _ctmp
_names = ['abc.p5.json', 'abc.p4.json', 'abc.p3.json', 'abc.p12.json',
          'legacy_key.json', 'notes.txt']
for _n in _names:
    with open(os.path.join(_ctmp, _n), 'w', encoding='utf-8') as _fh:
        _fh.write('{}')

core._pruned = False
_removed = core.prune_cache()
_left = sorted(os.listdir(_ctmp))
check('删掉 4 个死缓存', _removed == 4, f'删了 {_removed} 个，剩 {_left}')
check('当前版本 p5 保留', 'abc.p5.json' in _left, str(_left))
check('无版本号的遗留缓存也清掉', 'legacy_key.json' not in _left, str(_left))
check('非 json 文件不动', 'notes.txt' in _left, str(_left))
core._pruned = False
check('再跑一次是空转', core.prune_cache() == 0)
core.CACHE = _old_cache
shutil.rmtree(_ctmp, ignore_errors=True)

print('== 11. 行程单二次采样必须用行程单 prompt ==')
# 回归用：以前拿发票 CHECK_PROMPT 去复采行程单，抽不出日期/金额/合计，
# 于是每张行程单都被判「两次不一致」，全是误报。
_calls = []
_orig_extract = core.extract_bytes


def _fake_extract(data, client, cache_key=None, mime='image/png', prompt=None):
    kind = 'trip' if prompt is core.TRIP_PROMPT else 'invoice'
    _calls.append((cache_key, kind))
    if kind == 'trip':
        return {'trip_count': '8', 'traveler': '13800138000',
                'period_start': '2026-10-07', 'period_end': '2026-11-22',
                'total': '246.10'}
    return {}


core.extract_bytes = _fake_extract
try:
    _rec = {'trip_count': 8, 'traveler': '13800138000',
            '_period_start': '2026-10-07', '_period_end': '2026-11-22',
            'trip_period': '2026-10-07~2026-11-22', 'total': 246.10,
            '_dtype': 'trip'}
    _iss = core._check_trip(b'x', 'image/png', None, 'k', _rec)
    check('复采用的是 TRIP_PROMPT', _calls and _calls[-1][1] == 'trip', str(_calls))
    check('两次一致时不误报', _iss == [], str(_iss))
    _iss2 = core._check_trip(b'x', 'image/png', None, 'k2', dict(_rec, trip_count=7))
    check('笔数不一致被抓', any('笔数' in x for x in _iss2), str(_iss2))
    _iss3 = core._check_trip(b'x', 'image/png', None, 'k3', dict(_rec, total=999.0))
    check('合计不一致被抓', any('合计' in x for x in _iss3), str(_iss3))
finally:
    core.extract_bytes = _orig_extract

print('== 12. 自动转正（图片歪了先掰正）==')
from PIL import Image
_orig_osd = core._osd_rotate
try:
    core._osd_rotate = lambda im: (0, 0.0)
    _im = Image.new('RGB', (400, 200), 'white')
    _out, _deg = core.auto_orient(_im, [], 'x')
    check('判定 0° 时原样返回', _deg == 0 and _out.size == (400, 200), str(_out.size))

    core._osd_rotate = lambda im: (90, 12.0)
    _notes = []
    _out, _deg = core.auto_orient(_im, _notes, 'x.jpg')
    check('判定 90° 时旋转且长宽互换', _deg == 90 and _out.size == (200, 400), str(_out.size))
    check('转正动作记进了 notes', bool(_notes) and '90' in _notes[0], str(_notes))

    core._osd_rotate = lambda im: (180, 12.0)
    _out, _deg = core.auto_orient(_im, None, 'x')
    check('判定 180° 时尺寸不变', _deg == 180 and _out.size == (400, 200), str(_out.size))
finally:
    core._osd_rotate = _orig_osd

# 关键：没有 tesseract 必须安静退化成「不转」，不能把流水线拖垮
_orig_tess = core.TESS
try:
    core.TESS = None
    _r = core._osd_rotate(Image.new('RGB', (50, 50), 'white'))
    check('没装 tesseract 时返回 0° 不报错', _r == (0, 0.0), str(_r))
finally:
    core.TESS = _orig_tess

# 置信度太低时不转——宁可不动，也不能把好图转坏
_orig_run = core.subprocess.run
_orig_tess2 = core.TESS


def _fake_run(stdout: bytes):
    return lambda *a, **k: type('R', (), {'stdout': stdout, 'returncode': 0})()


try:
    # 这里测的是「阈值与角度判断」这段逻辑，不是 tesseract 本身：
    # 把 TESS 指向一个假路径，让函数走完（已被替换的）subprocess 调用。
    # 否则没装 tesseract 的环境会在函数入口就短路返回 (0, 0.0)，断言就名存实亡。
    core.TESS = _orig_tess2 or 'tesseract'

    core.subprocess.run = _fake_run(
        b'Orientation in degrees: 90\nRotate: 90\nOrientation confidence: 0.8\n')
    _deg_low, _conf_low = core._osd_rotate(Image.new('RGB', (60, 40), 'white'))
    check('置信度低于阈值时不转', _deg_low == 0 and abs(_conf_low - 0.8) < 1e-6,
          f'deg={_deg_low} conf={_conf_low}')

    core.subprocess.run = _fake_run(
        b'Orientation in degrees: 180\nRotate: 180\nOrientation confidence: 9.5\n')
    _deg_ok, _conf_ok = core._osd_rotate(Image.new('RGB', (60, 40), 'white'))
    check('置信度够就转', _deg_ok == 180, f'deg={_deg_ok} conf={_conf_ok}')

    core.subprocess.run = _fake_run(b'Rotate: 45\nOrientation confidence: 9.5\n')
    _deg_bad, _ = core._osd_rotate(Image.new('RGB', (60, 40), 'white'))
    check('非法角度(45°)不转', _deg_bad == 0, f'deg={_deg_bad}')
finally:
    core.subprocess.run = _orig_run
    core.TESS = _orig_tess2

print()
if fails:
    print(f'❌ {len(fails)} 项失败：' + '、'.join(fails))
    sys.exit(1)
print('✅ 全部通过')
