# -*- coding: utf-8 -*-
"""
生成一套「仿真版式」测试集 + 标准答案（ground_truth.json）。

为什么要自己造：
    真实发票是别人的税务数据，抓取和测试都不合适。测试集自己造，还能同时拿到标准答案，
    从而算出逐字段准确率——这比"看起来像没像"靠谱得多。

覆盖版式：
    1 增值税专用发票（多行明细 + 大写金额 + 密码区 + 红章）
    2 电子发票（20 位数电票号，另一套排布）
    3 增值税普通发票（简版）
    4 出租车发票（窄条小票，无税号）
    5 定额发票（极简）
    6 拍照版专票（旋转 + 灰底 + JPEG 噪点，模拟手机翻拍）
    7 问题票（合计对不上 + 票号重复，用于验证校验层）

输出：samples2/*.png|jpg 和 samples2/ground_truth.json
"""
import json
import os
import random
from datetime import date, timedelta

from PIL import Image, ImageDraw, ImageFont

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'samples2')
os.makedirs(OUT, exist_ok=True)

random.seed(20261202)

FONT_CANDS = [r'C:\Windows\Fonts\simsun.ttc', r'C:\Windows\Fonts\msyh.ttc',
              r'C:\Windows\Fonts\simhei.ttf']


def F(sz):
    for p in FONT_CANDS:
        try:
            return ImageFont.truetype(p, sz)
        except Exception:
            continue
    return ImageFont.load_default()


def tw(d, s, f):
    b = d.textbbox((0, 0), s, font=f)
    return b[2] - b[0]


def ctext(d, cx, y, s, f, fill='#111'):
    d.text((cx - tw(d, s, f) / 2, y), s, font=f, fill=fill)


DIGITS = '0123456789'
UPPER = '壹贰叁肆伍陆柒捌玖'
UNIT = ['', '拾', '佰', '仟']
BIG = ['', '万', '亿']

# 统一社会信用代码用的 31 进制字符表（不含 I O S V Z）与权重
USCC_CHARS = '0123456789ABCDEFGHJKLMNPQRTUWXY'
USCC_W = [1, 3, 9, 27, 19, 26, 16, 17, 20, 29, 25, 13, 8, 24, 10, 30, 28]


def uscc_check(body17: str) -> str:
    s = sum(USCC_CHARS.index(c) * w for c, w in zip(body17, USCC_W))
    c = 31 - s % 31
    return USCC_CHARS[0 if c == 31 else c]


def uscc_ok(code: str) -> bool:
    code = (code or '').strip().upper()
    return (len(code) == 18 and all(c in USCC_CHARS for c in code)
            and uscc_check(code[:17]) == code[17])


def rmb_upper(x: float) -> str:
    """数字 → 人民币大写（简化实现，够用）"""
    n = int(round(x * 100))
    jiao, fen = (n // 10) % 10, n % 10
    yuan = n // 100
    if yuan == 0:
        s = '零元'
    else:
        groups, g = [], yuan
        while g:
            groups.append(g % 10000)
            g //= 10000
        parts = []
        for i in range(len(groups) - 1, -1, -1):
            v = groups[i]
            if v == 0:
                continue
            seg, zero = '', False
            for j in range(3, -1, -1):
                dv = (v // 10 ** j) % 10
                if dv:
                    if zero and seg:
                        seg += '零'
                        zero = False
                    seg += UPPER[dv - 1] + UNIT[j]
                elif seg:
                    zero = True
            parts.append(seg + BIG[i])
        s = ''.join(parts) + '元'
    if jiao == 0 and fen == 0:
        return s + '整'
    out = s
    if jiao:
        out += UPPER[jiao - 1] + '角'
    elif fen:
        out += '零'
    if fen:
        out += UPPER[fen - 1] + '分'
    return out


def money(x):
    return f'{x:,.2f}'


# ---------------- 版式一：增值税专用发票 ----------------
def draw_zhuanpiao(d, W, H, rec, red='#8C2B2B'):
    d.rectangle([12, 12, W - 12, H - 12], outline=red, width=3)
    f_title, f_s, f_m, f_l = F(30), F(15), F(13), F(11)
    ctext(d, W / 2, 24, '增值税专用发票', f_title, red)
    ctext(d, W / 2, 62, '此联不作报销、扣税凭证使用', F(10), '#7a5a5a')

    # 右上角信息
    rx = W - 330
    d.text((rx, 84), f'发票代码  {rec["code"]}', font=f_m, fill='#111')
    d.text((rx, 104), f'发票号码  {rec["invoice_no"]}', font=f_m, fill='#111')
    d.text((rx, 124), f'开票日期  {rec["date_cn"]}', font=f_m, fill='#111')
    d.text((rx, 144), f'校验码  {rec["check"]}', font=f_l, fill='#555')

    # 购买方 / 销售方
    y = 172
    for tag, name, tid, addr in (('购买方', rec['buyer'], rec['tax_id'], rec['buyer_addr']),
                                 ('销售方', rec['seller'], rec['seller_tid'], rec['seller_addr'])):
        d.text((30, y + 4), tag, font=f_m, fill=red)
        d.text((100, y), f'名        称：{name}', font=f_m, fill='#111')
        d.text((100, y + 21), f'纳税人识别号：{tid}', font=f_m, fill='#111')
        d.text((100, y + 42), f'地址、电话：{addr}', font=f_l, fill='#444')
        d.text((100, y + 62), f'开户行及账号：{rec["bank"]}', font=f_l, fill='#444')
        y += 90

    # 明细表：表体只到 x=880，右侧 890 之后留给密码区
    ty = 356
    f_cell = F(10)
    cols = [30, 310, 390, 425, 470, 560, 670, 720, 880, 880]
    heads = ['货物或应税劳务、服务名称', '规格型号', '单位', '数量',
             '单价', '金额', '税率', '税额']
    d.rectangle([cols[0], ty, cols[-1], ty + 26], outline='#333', width=1)
    d.text((cols[0] + 6, ty + 7), heads[0], font=f_cell, fill='#111')
    for i in range(1, len(heads)):
        d.text((cols[i] + 4, ty + 7), heads[i], font=f_cell, fill='#111')
        d.line([(cols[i], ty), (cols[i], ty + 26)], fill='#333')

    ry = ty + 26
    for it in rec['items']:
        d.rectangle([cols[0], ry, cols[-1], ry + 30], outline='#333', width=1)
        vals = [it['name'], it['spec'], it['unit'], it['qty'], it['price'],
                money(it['amount']), it['rate'], money(it['tax'])]
        for i, v in enumerate(vals):
            d.text((cols[i] + 4, ry + 8), v, font=f_cell, fill='#111')
            if i:
                d.line([(cols[i], ry), (cols[i], ry + 30)], fill='#333')
        ry += 30

    # 合计行
    d.rectangle([cols[0], ry, cols[-1], ry + 28], outline='#333', width=1)
    d.text((cols[0] + 6, ry + 7), '合  计', font=f_cell, fill='#111')
    d.text((cols[5] + 4, ry + 7), money(rec['amount']), font=f_cell, fill='#111')
    d.text((cols[7] + 4, ry + 7), money(rec['tax']), font=f_cell, fill='#111')
    for i in (5, 7):
        d.line([(cols[i], ry), (cols[i], ry + 28)], fill='#333')
    ry += 28

    # 价税合计行：大写占左侧，小写贴右，都在 880 以内
    d.rectangle([cols[0], ry, cols[-1], ry + 30], outline='#333', width=1)
    d.text((cols[0] + 6, ry + 8), f'价税合计（大写）  {rec["upper"]}', font=f_cell, fill='#111')
    d.text((cols[6] + 4, ry + 8), f'¥{money(rec["total"])}', font=F(11), fill='#8C2B2B')
    d.line([(cols[6], ry), (cols[6], ry + 30)], fill='#333')
    ry += 30

    d.text((cols[0] + 6, ry + 10), f'备  注：{rec["memo"]}', font=f_cell, fill='#333')

    # 密码区：完全放在表格右侧空白区，不与任何文字重叠
    px0, py0, px1 = 894, ty, W - 24
    d.rectangle([px0, py0, px1, py0 + 150], outline='#888', width=1)
    d.text((px0 + 6, py0 + 4), '密码区', font=F(10), fill='#777')
    for i in range(6):
        row = ''.join(random.choice(DIGITS + 'ABCDEF') for _ in range(14))
        d.text((px0 + 6, py0 + 26 + i * 19), row, font=F(10), fill='#666')

    # 底部
    by = H - 70
    d.line([(30, by), (W - 30, by)], fill='#333')
    d.text((40, by + 14), f'收款人：{rec["payee"]}', font=f_l, fill='#333')
    d.text((300, by + 14), f'复  核：{rec["reviewer"]}', font=f_l, fill='#333')
    d.text((520, by + 14), f'开票人：{rec["drawer"]}', font=f_l, fill='#333')
    d.text((760, by + 14), '销售方（章）', font=f_l, fill='#333')

    # 监制章：放在密码区正下方，不与表格和底栏重叠
    cx, cy, r = 1040, py0 + 210, 44
    d.ellipse([cx - r, cy - r, cx + r, cy + r], outline='#C0392B', width=3)
    ctext(d, cx, cy - 22, '全国统一', F(11), '#C0392B')
    ctext(d, cx, cy - 4, '发票监制章', F(11), '#C0392B')
    ctext(d, cx, cy + 16, '广东', F(10), '#C0392B')


def base_rec(**kw):
    r = dict(code='044002100111', invoice_no=None, date_cn=None, check=None,
             buyer='', tax_id='', buyer_addr='珠海市香洲区某某路 18 号 0756-8888xxxx',
             seller='', seller_tid='', seller_addr='', bank='某某银行珠海分行 4400xxxxxxx',
             items=[], amount=0.0, tax=0.0, total=0.0, rate='6%',
             memo='', payee='林某', reviewer='张某', drawer='陈某', upper='')
    r.update(kw)
    # 合成税号必须是校验位合法的，否则测出来的"校验失败"是自造的假异常
    for k in ('tax_id', 'seller_tid'):
        v = r.get(k) or ''
        if len(v) == 18 and not uscc_ok(v):
            r[k] = v[:17] + uscc_check(v[:17])
    return r


def fill_amounts(r):
    r['amount'] = round(sum(i['amount'] for i in r['items']), 2)
    r['tax'] = round(sum(i['tax'] for i in r['items']), 2)
    r['total'] = round(r['amount'] + r['tax'], 2)
    r['upper'] = rmb_upper(r['total'])
    return r


def d2cn(s):
    y, m, dd = s.split('-')
    return f'{y}年{int(m)}月{int(dd)}日'


def zhuanpiao_image(rec, size=(1200, 760)):
    img = Image.new('RGB', size, 'white')
    draw_zhuanpiao(ImageDraw.Draw(img), size[0], size[1], rec)
    return img


def make_zhuanpiao(path, rec, size=(1200, 760)):
    zhuanpiao_image(rec, size).save(path, 'png')
    return path


# ---------------- 版式二：电子发票 ----------------
def make_dianzi(path, rec, size=(980, 560)):
    W, H = size
    img = Image.new('RGB', size, 'white')
    d = ImageDraw.Draw(img)
    f_t, f_m, f_l = F(26), F(13), F(11)
    d.rectangle([14, 14, W - 14, H - 14], outline='#2E6DA4', width=2)
    ctext(d, W / 2, 26, '电子发票（普通发票）', f_t, '#1F4E79')
    d.text((40, 74), f'发票号码：{rec["invoice_no"]}', font=f_m, fill='#111')
    d.text((40, 96), f'开票日期：{rec["date"]}', font=f_m, fill='#111')
    d.text((W - 300, 74), f'机器编号：{rec["check"]}', font=f_l, fill='#555')

    y = 130
    d.text((40, y), f'购买方名称：{rec["buyer"]}', font=f_m, fill='#111')
    d.text((40, y + 22), f'统一社会信用代码：{rec["tax_id"]}', font=f_m, fill='#111')
    y += 56
    d.text((40, y), f'销售方名称：{rec["seller"]}', font=f_m, fill='#111')
    d.text((40, y + 22), f'统一社会信用代码：{rec["seller_tid"]}', font=f_m, fill='#111')
    y += 58

    heads = ['项目名称', '规格型号', '单位', '数量', '单价', '金额', '税率/征收率', '税额']
    xs = [40, 300, 380, 430, 500, 600, 700, 830]
    d.rectangle([40, y, W - 40, y + 26], outline='#333')
    for i, h in enumerate(heads):
        d.text((xs[i] + 4, y + 5), h, font=f_l, fill='#111')
        if i:
            d.line([(xs[i], y), (xs[i], y + 26)], fill='#333')
    y += 26
    for it in rec['items']:
        d.rectangle([40, y, W - 40, y + 30], outline='#333')
        vals = [it['name'], it['spec'], it['unit'], it['qty'], it['price'],
                money(it['amount']), it['rate'], money(it['tax'])]
        for i, v in enumerate(vals):
            d.text((xs[i] + 4, y + 7), v, font=f_l, fill='#111')
            if i:
                d.line([(xs[i], y), (xs[i], y + 30)], fill='#333')
        y += 30
    d.rectangle([40, y, W - 40, y + 30], outline='#333')
    d.text((44, y + 7), f'合  计   {rec["upper"]}', font=f_l, fill='#111')
    d.text((600, y + 7), money(rec['amount']), font=f_l, fill='#111')
    d.text((830, y + 7), money(rec['tax']), font=f_l, fill='#111')
    y += 30
    d.rectangle([40, y, W - 40, y + 30], outline='#333')
    d.text((44, y + 7), f'价税合计（大写）{rec["upper"]}', font=f_l, fill='#111')
    d.text((650, y + 7), f'¥{money(rec["total"])}', font=f_m, fill='#111')

    d.text((44, H - 40), f'开票人：{rec["drawer"]}    备注：{rec["memo"]}', font=f_l, fill='#444')
    img.save(path, 'png')
    return path


# ---------------- 版式三：普通发票（简版） ----------------
def make_putong(path, rec, size=(900, 540)):
    W, H = size
    img = Image.new('RGB', size, 'white')
    d = ImageDraw.Draw(img)
    f_t, f_m, f_l = F(28), F(14), F(12)
    d.rectangle([12, 12, W - 12, H - 12], outline='#5B3A29', width=2)
    ctext(d, W / 2, 26, '增值税普通发票', f_t, '#5B3A29')
    d.text((W - 300, 74), f'发票代码 {rec["code"]}', font=f_l, fill='#111')
    d.text((W - 300, 94), f'发票号码 {rec["invoice_no"]}', font=f_l, fill='#111')
    d.text((W - 300, 114), f'开票日期 {rec["date_cn"]}', font=f_l, fill='#111')

    y = 146
    d.text((40, y), f'购买方名称：{rec["buyer"]}', font=f_m, fill='#111')
    d.text((40, y + 22), f'纳税人识别号：{rec["tax_id"]}', font=f_m, fill='#111')
    y += 56
    d.text((40, y), f'销售方名称：{rec["seller"]}', font=f_m, fill='#111')
    d.text((40, y + 22), f'纳税人识别号：{rec["seller_tid"]}', font=f_m, fill='#111')
    y += 58
    d.text((40, y), f'项目：{rec["items"][0]["name"]}', font=f_m, fill='#111')
    y += 32
    d.text((40, y), f'金额：¥{money(rec["amount"])}    税率：{rec["rate"]}    税额：¥{money(rec["tax"])}',
           font=f_m, fill='#111')
    y += 32
    d.text((40, y), f'价税合计（大写）{rec["upper"]}', font=f_m, fill='#111')
    d.text((40, y + 24), f'（小写）¥{money(rec["total"])}', font=f_m, fill='#111')
    d.text((40, H - 42), f'开票人：{rec["drawer"]}    收款人：{rec["payee"]}', font=f_l, fill='#444')
    img.save(path, 'png')
    return path


# ---------------- 版式四：出租车发票（窄条） ----------------
def make_taxi(path, rec, size=(420, 620)):
    W, H = size
    img = Image.new('RGB', size, '#FFFDF6')
    d = ImageDraw.Draw(img)
    f_t, f_m, f_l = F(20), F(13), F(11)
    d.rectangle([6, 6, W - 6, H - 6], outline='#333')
    ctext(d, W / 2, 20, '珠海市出租汽车专用发票', f_t, '#111')
    d.text((24, 60), f'发票代码：{rec["code"]}', font=f_l, fill='#333')
    d.text((24, 80), f'发票号码：{rec["invoice_no"]}', font=f_l, fill='#333')
    d.line([(20, 104), (W - 20, 104)], fill='#999')
    rows = [('车号', '粤C·T8821'), ('日期', rec['date_cn']), ('上车', '08:12'),
            ('下车', '08:47'), ('单价', '2.60 元/公里'), ('里程', '11.4 公里'),
            ('等候', '00:03:20'), ('金额', f'¥{rec["total"]:.2f}')]
    y = 118
    for k, v in rows:
        d.text((24, y), k, font=f_m, fill='#333')
        d.text((110, y), v, font=f_m, fill='#111')
        y += 34
    d.line([(20, y + 6), (W - 20, y + 6)], fill='#999')
    d.text((24, y + 18), f'合计（大写）{rec["upper"]}', font=f_l, fill='#111')
    d.text((24, y + 42), '（小写）', font=f_l, fill='#111')
    d.text((110, y + 38), f'¥{rec["total"]:.2f}', font=F(22), fill='#111')
    d.text((24, H - 70), '珠海市交通运输局监制', font=f_l, fill='#777')
    d.text((24, H - 48), f'开票人：{rec["drawer"]}', font=f_l, fill='#777')
    img.save(path, 'png')
    return path


# ---------------- 版式五：定额发票 ----------------
def make_dinge(path, rec, size=(420, 260)):
    W, H = size
    img = Image.new('RGB', size, 'white')
    d = ImageDraw.Draw(img)
    d.rectangle([8, 8, W - 8, H - 8], outline='#333', width=2)
    ctext(d, W / 2, 18, '广东省地方税务局通用定额发票', F(16), '#111')
    d.text((22, 58), f'发票代码：{rec["code"]}', font=F(11), fill='#333')
    d.text((22, 76), f'发票号码：{rec["invoice_no"]}', font=F(11), fill='#333')
    ctext(d, W / 2, 108, f'¥{rec["total"]:.2f}', F(40), '#111')
    ctext(d, W / 2, 166, f'（大写）{rec["upper"]}', F(12), '#333')
    d.text((22, H - 42), f'开票日期：{rec["date_cn"]}', font=F(11), fill='#333')
    img.save(path, 'png')
    return path


# ---------------- 拍照效果 ----------------
def photo_effect(src, dst, angle=-2.6):
    """src 可以是 PIL Image 也可以是路径"""
    img = src.convert('RGB') if hasattr(src, 'convert') else Image.open(src).convert('RGB')
    bg = Image.new('RGB', (img.width + 90, img.height + 90), '#C9C4BA')
    bg.paste(img, (45, 45))
    r = bg.rotate(angle, resample=Image.BICUBIC, fillcolor='#C9C4BA')
    r = r.resize((int(r.width * 0.94), int(r.height * 0.94)), Image.LANCZOS)
    r.save(dst, 'jpeg', quality=72)
    return dst


# ---------------- 造数据 ----------------
def build():
    truths = []
    today = date(2026, 11, 2)

    def rec_date(i):
        return (today - timedelta(days=i * 3)).isoformat()

    # 1 专票（多行明细）
    d1 = rec_date(1)
    r1 = base_rec(invoice_no='01842369', date_cn=d2cn(d1), check='0482 6917 3350 8821',
                  buyer='珠海云帆科技有限公司', tax_id='91440400MA4KX2R09L',
                  seller='广州启明信息技术有限公司', seller_tid='91440101MA9F7T2X3B',
                  seller_addr='广州市天河区科韵路 16 号 020-3888xxxx',
                  items=[dict(name='*信息技术服务*云服务器', spec='ECS-4C8G', unit='月',
                              qty='12', price='1,000.00', amount=12000.00,
                              rate='6%', tax=720.00),
                         dict(name='*信息技术服务*技术支持', spec='—', unit='次',
                              qty='2', price='400.00', amount=800.00,
                              rate='6%', tax=48.00)],
                  memo='2026 年度第 4 季度', rate='6%')
    fill_amounts(r1)
    p1 = make_zhuanpiao(os.path.join(OUT, '01_专票_多云明细.png'), r1)
    truths.append((p1, dict(doc_type='发票', invoice_no='01842369', date=d1,
                            seller=r1['seller'], buyer=r1['buyer'], buyer_tax_id=r1['tax_id'], seller_tax_id=r1['seller_tid'],
                            item=None, amount=r1['amount'], tax=r1['tax'], total=r1['total'])))

    # 2 电子发票（20 位数电票号）
    d2 = rec_date(4)
    r2 = base_rec(invoice_no='25332000000098765432', date=d2, check='M1002',
                  buyer='珠海启程贸易有限公司', tax_id='91440400MA4KY7X21P',
                  seller='广州天河快捷酒店有限公司', seller_tid='91440101MA5ABCDE3T',
                  seller_addr='广州市天河区体育西路 88 号',
                  items=[dict(name='*住宿服务*住宿费', spec='标准间', unit='晚',
                              qty='3', price='440.00', amount=1320.00,
                              rate='6%', tax=79.20)],
                  memo='出差住宿 11/19-11/21')
    fill_amounts(r2)
    p2 = make_dianzi(os.path.join(OUT, '02_电子发票_住宿.png'), r2)
    truths.append((p2, dict(doc_type='发票', invoice_no='25332000000098765432', date=d2,
                            seller=r2['seller'], buyer=r2['buyer'], buyer_tax_id=r2['tax_id'], seller_tax_id=r2['seller_tid'],
                            item=None, amount=r2['amount'], tax=r2['tax'], total=r2['total'])))

    # 3 普通发票（13% 税率）
    d3 = rec_date(6)
    r3 = base_rec(invoice_no='07331845', date_cn=d2cn(d3), check='2201',
                  buyer='珠海市香洲区某某图文店', tax_id='92440402MA5C7N8B1K',
                  seller='广州文具批发有限公司', seller_tid='91440101MA6H2W9L4C',
                  items=[dict(name='*办公用品*A4 复印纸', spec='80g/500张', unit='箱',
                              qty='8', price='450.00', amount=3600.00,
                              rate='13%', tax=468.00)], rate='13%', memo='')
    fill_amounts(r3)
    p3 = make_putong(os.path.join(OUT, '03_普通发票_办公用品.png'), r3)
    truths.append((p3, dict(doc_type='发票', invoice_no='07331845', date=d3,
                            seller=r3['seller'], buyer=r3['buyer'], buyer_tax_id=r3['tax_id'], seller_tax_id=r3['seller_tid'],
                            item=None, amount=r3['amount'], tax=r3['tax'], total=r3['total'])))

    # 4 出租车票
    d4 = rec_date(8)
    r4 = dict(invoice_no='00982137', code='244040400111', date_cn=d2cn(d4),
              total=38.60, upper=rmb_upper(38.60), drawer='系统自动')
    p4 = make_taxi(os.path.join(OUT, '04_出租车票.png'), r4)
    truths.append((p4, dict(doc_type='收据', invoice_no='00982137', date=d4,
                            seller=None, buyer=None, buyer_tax_id=None, seller_tax_id=None, item=None,
                            amount=None, tax=None, total=38.60)))

    # 5 定额发票
    d5 = rec_date(9)
    r5 = dict(invoice_no='00052188', code='244040400222', date_cn=d2cn(d5),
              total=50.00, upper=rmb_upper(50.00))
    p5 = make_dinge(os.path.join(OUT, '05_定额发票.png'), r5)
    truths.append((p5, dict(doc_type='收据', invoice_no='00052188', date=d5,
                            seller=None, buyer=None, buyer_tax_id=None, seller_tax_id=None, item=None,
                            amount=None, tax=None, total=50.00)))

    # 6 拍照版专票（旋转+灰底+JPEG 噪点）
    d6 = rec_date(11)
    r6 = base_rec(invoice_no='01840077', date_cn=d2cn(d6), check='9910 2255 7788 4411',
                  buyer='珠海格信电子有限公司', tax_id='91440400MA4P1Q8R7N',
                  seller='深圳速达物流有限公司', seller_tid='91440300MA5D3Y6K2J',
                  seller_addr='深圳市宝安区福永街道 0755-2666xxxx',
                  items=[dict(name='*运输服务*货物运输', spec='整车', unit='车',
                              qty='1', price='8,490.57', amount=8490.57,
                              rate='9%', tax=764.15)],
                  memo='珠海—深圳 单程')
    fill_amounts(r6)
    p6 = photo_effect(zhuanpiao_image(r6), os.path.join(OUT, '06_专票_手机翻拍.jpg'))
    truths.append((p6, dict(doc_type='发票', invoice_no='01840077', date=d6,
                            seller=r6['seller'], buyer=r6['buyer'], buyer_tax_id=r6['tax_id'], seller_tax_id=r6['seller_tid'],
                            item=None, amount=r6['amount'], tax=r6['tax'], total=r6['total'])))

    # 7 问题票：合计对不上 + 票号与 01 重复
    d7 = (today + timedelta(days=13)).isoformat()
    r7 = base_rec(invoice_no='01842369', date_cn=d2cn(d7), check='1122 3344',
                  buyer='珠海启程贸易有限公司', tax_id='91440400MA4KY7X21P',
                  seller='广州文具批发有限公司', seller_tid='91440101MA6H2W9L4C',
                  items=[dict(name='*办公用品*打印耗材', spec='—', unit='批',
                              qty='1', price='3,600.00', amount=3600.00,
                              rate='13%', tax=468.00)], rate='13%', memo='本张合计故意写错')
    fill_amounts(r7)
    r7['total'] = 4680.00            # 故意写错：3600+468=4068 ≠ 4680
    r7['upper'] = rmb_upper(4680.00)
    p7 = make_putong(os.path.join(OUT, '07_问题票_合计不符且票号重复.png'), r7)
    truths.append((p7, dict(doc_type='发票', invoice_no='01842369', date=d7,
                            seller=r7['seller'], buyer=r7['buyer'], buyer_tax_id=r7['tax_id'], seller_tax_id=r7['seller_tid'],
                            item=None, amount=r7['amount'], tax=r7['tax'], total=r7['total'])))

    gt = []
    for p, t in truths:
        t = dict(t)
        t['file'] = os.path.basename(p)
        gt.append(t)
    with open(os.path.join(OUT, 'ground_truth.json'), 'w', encoding='utf-8') as fh:
        json.dump(gt, fh, ensure_ascii=False, indent=1)

    print(f'生成 {len(gt)} 份测试单据 → {OUT}')
    for t in gt:
        print(f"  {t['file']:<36} 票号={t['invoice_no']}  合计={t['total']}")


if __name__ == '__main__':
    build()
