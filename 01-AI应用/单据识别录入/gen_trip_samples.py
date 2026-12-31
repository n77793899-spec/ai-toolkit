# -*- coding: utf-8 -*-
"""生成两种版式的「行程单」样本，用来补测分流的方向二（行程单能不能被认出来）。

真票只有 1 份滴滴行程单，样本太单薄；这里造 2 种不同排布：
    1. 高德打车风格：窄表 + 底部合计
    2. 通用差旅报销汇总单：抬头 + 明细 + 大写合计
两者字段值已知，可直接当标准答案比对。
"""
import json
import os

from PIL import Image, ImageDraw, ImageFont

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'samples_trip')
os.makedirs(OUT, exist_ok=True)
FP = [r'C:\Windows\Fonts\simsun.ttc', r'C:\Windows\Fonts\msyh.ttc']


def F(sz):
    for p in FP:
        try:
            return ImageFont.truetype(p, sz)
        except Exception:
            continue
    return ImageFont.load_default()


def money(x):
    return f'{x:,.2f}'


CASES = [
    dict(file='01_高德式行程单.png', traveler='13500001111',
         period=('2026-11-01', '2026-11-20'), trips=5, total=128.40,
         rows=[('11-01', '08:20', '香洲区|珠海站', '金湾区|珠海科技学院', '32.10'),
               ('11-05', '09:05', '金湾区|珠海科技学院', '香洲区|珠海站', '30.80'),
               ('11-11', '14:30', '香洲区|扬名广场', '香洲区|珠海站', '18.50'),
               ('11-18', '07:45', '金湾区|珠海科技学院', '金湾机场-T1航站楼', '26.00'),
               ('11-20', '21:10', '金湾机场-T1航站楼', '金湾区|珠海科技学院', '21.00')]),
    dict(file='02_差旅报销汇总单.png', traveler='张某',
         period=('2026-09-01', '2026-09-30'), trips=12, total=356.70,
         rows=None),
]


def draw_amap(path, c):
    W, H = 900, 640
    img = Image.new('RGB', (W, H), 'white')
    d = ImageDraw.Draw(img)
    d.rectangle([10, 10, W - 10, H - 10], outline='#333', width=2)
    d.text((W // 2 - 90, 20), '高德打车行程单', font=F(28), fill='#111')
    d.text((30, 70), f'行程人：{c["traveler"]}', font=F(15), fill='#222')
    d.text((470, 70), f'共{c["trips"]}笔行程', font=F(15), fill='#222')
    d.text((30, 96), f'行程起止：{c["period"][0]} 至 {c["period"][1]}', font=F(14), fill='#444')

    xs = [30, 90, 160, 400, 660, 790]
    heads = ['序号', '日期', '上车时间', '起点', '终点', '金额[元]']
    d.line([(28, 130), (W - 28, 130)], fill='#333')
    for i, h in enumerate(heads):
        d.text((xs[i] + 4, 136), h, font=F(13), fill='#111')
    d.line([(28, 160), (W - 28, 160)], fill='#333')

    y = 170
    for i, (dt, tm, s, e, amt) in enumerate(c['rows'], 1):
        d.text((xs[0] + 4, y), str(i), font=F(13), fill='#111')
        d.text((xs[1] + 4, y), dt, font=F(13), fill='#111')
        d.text((xs[2] + 4, y), tm, font=F(13), fill='#111')
        d.text((xs[3] + 4, y), s[:18], font=F(12), fill='#111')
        d.text((xs[4] + 4, y), e[:16], font=F(12), fill='#111')
        d.text((xs[5] + 4, y), amt, font=F(13), fill='#111')
        y += 34

    d.line([(28, y + 6), (W - 28, y + 6)], fill='#333')
    d.text((30, y + 18), '合计', font=F(16), fill='#111')
    d.text((660, y + 18), f'{money(c["total"])}', font=F(18), fill='#111')
    d.text((30, H - 56), '本行程单仅为行程记录，报销请附电子发票', font=F(12), fill='#777')
    img.save(path, 'png')


def draw_travel_claim(path, c):
    W, H = 820, 720
    img = Image.new('RGB', (W, H), 'white')
    d = ImageDraw.Draw(img)
    d.rectangle([10, 10, W - 10, H - 10], outline='#333', width=2)
    d.text((W // 2 - 110, 22), '差旅费报销汇总单', font=F(28), fill='#111')
    d.text((30, 76), f'报销人：{c["traveler"]}', font=F(15), fill='#222')
    d.text((420, 76), '填报日期：2026-10-08', font=F(15), fill='#222')
    d.text((30, 102), f'出差起止：{c["period"][0]} 至 {c["period"][1]}', font=F(14), fill='#444')
    d.text((30, 126), f'行程笔数：{c["trips"]} 笔', font=F(14), fill='#444')

    xs = [30, 110, 300, 520, 640, 740]
    heads = ['序号', '日期', '事由', '交通方式', '里程', '金额']
    d.line([(28, 156), (W - 28, 156)], fill='#333')
    for i, h in enumerate(heads):
        d.text((xs[i] + 4, 162), h, font=F(13), fill='#111')
    d.line([(28, 186), (W - 28, 186)], fill='#333')

    y = 196
    per = c['total'] / c['trips']
    for i in range(1, c['trips'] + 1):
        d.text((xs[0] + 4, y), str(i), font=F(12), fill='#111')
        d.text((xs[1] + 4, y), f'09-{i:02d}', font=F(12), fill='#111')
        d.text((xs[2] + 4, y), '市内交通', font=F(12), fill='#111')
        d.text((xs[3] + 4, y), '出租车', font=F(12), fill='#111')
        d.text((xs[4] + 4, y), f'{round(4 + i * 0.7, 1)}', font=F(12), fill='#111')
        d.text((xs[5] + 4, y), money(round(per, 2)), font=F(12), fill='#111')
        y += 30

    d.line([(28, y + 4), (W - 28, y + 4)], fill='#333')
    d.text((30, y + 16), '合计金额（小写）', font=F(15), fill='#111')
    d.text((600, y + 14), f'¥{money(c["total"])}', font=F(20), fill='#111')
    d.text((30, y + 50), '合计金额（大写）叁佰伍拾陆圆柒角整', font=F(14), fill='#222')
    d.text((30, H - 60), '部门负责人：___   财务审核：___', font=F(13), fill='#555')
    img.save(path, 'png')


def main():
    truth = []
    for c in CASES:
        p = os.path.join(OUT, c['file'])
        if c['rows']:
            draw_amap(p, c)
        else:
            draw_travel_claim(p, c)
        truth.append({'file': c['file'], 'dtype': 'trip',
                      'trip_count': c['trips'],
                      'trip_period': f'{c["period"][0]}~{c["period"][1]}',
                      'total': c['total'], 'traveler': c['traveler']})
        print('written', p)
    with open(os.path.join(OUT, 'ground_truth.json'), 'w', encoding='utf-8') as fh:
        json.dump(truth, fh, ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
