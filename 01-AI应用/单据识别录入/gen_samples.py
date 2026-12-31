# -*- coding: utf-8 -*-
"""生成 3 张合成测试单据（含 1 张故意有问题的），用于演示与校验测试。
全部为虚构数据，不对应任何真实主体。"""
import os
from PIL import Image, ImageDraw, ImageFont

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'samples')
os.makedirs(OUT, exist_ok=True)
FP = r'C:\Windows\Fonts\msyh.ttc'

def f(sz):
    try:
        return ImageFont.truetype(FP, sz)
    except Exception:
        return ImageFont.load_default()


def make(path, title, rows, width=900, height=None, tail=None):
    h = height or (110 + len(rows) * 44 + (90 if tail else 20))
    img = Image.new('RGB', (width, h), 'white')
    d = ImageDraw.Draw(img)
    d.rectangle([10, 10, width - 10, h - 10], outline='#333333', width=2)
    d.text((36, 26), title, font=f(32), fill='black')
    y = 96
    for k, v in rows:
        d.text((40, y), k, font=f(21), fill='#333333')
        d.text((250, y), v, font=f(21), fill='#111111')
        d.line([(36, y + 32), (width - 44, y + 32)], fill='#cccccc', width=1)
        y += 44
    if tail:
        for i, line in enumerate(tail):
            d.text((40, y + 8 + i * 30), line, font=f(18), fill='#666666')
    img.save(path, 'png')
    print('written', path)


# 1) 普通发票（标准排版）
make(os.path.join(OUT, '01_普通发票.png'), '增值税普通发票  No 04412233', [
    ('购买方名称', '珠海云帆科技有限公司'),
    ('纳税人识别号', '91440400MA4KX2R09L'),
    ('开票日期', '2026年11月28日'),
    ('项目名称', '服务器租用费'),
    ('金额', '12,800.00'),
    ('税率', '6%'),
    ('税额', '768.00'),
    ('价税合计', '13,568.00'),
], tail=['收款人：林某    复核：张某    开票人：陈某'])

# 2) 电子发票（另一套排版 + 差旅内容）
make(os.path.join(OUT, '02_电子发票.png'), '电子发票（普通发票）  发票号码 25332000000098765432', [
    ('销售方名称', '广州天河快捷酒店有限公司'),
    ('销售方税号', '91440101MA5ABCDE3T'),
    ('开票日期', '2026-11-19'),
    ('项目', '住宿服务 *住宿费'),
    ('金额', '1,320.00'),
    ('税率', '6%'),
    ('税额', '79.20'),
    ('价税合计', '1,399.20'),
], tail=['备注：出差住宿 3 晚'])

# 3) 故意做错的：发票号与第 1 张重复 + 金额合计对不上
make(os.path.join(OUT, '03_可疑发票.png'), '增值税普通发票  No 04412233', [
    ('购买方名称', '珠海启程贸易有限公司'),
    ('纳税人识别号', '91440400MA4KY7X21P'),
    ('开票日期', '2026年12月15日'),
    ('项目名称', '办公用品'),
    ('金额', '3,600.00'),
    ('税率', '13%'),
    ('税额', '468.00'),
    ('价税合计', '4,680.00'),
], tail=['注：本张发票号与 01 重复，且价税合计与金额+税额不符 —— 用于测试校验层'])
