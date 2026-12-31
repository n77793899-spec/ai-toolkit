# -*- coding: utf-8 -*-
"""离线单测：不联网，秒级跑完。全部在临时目录里造样本。"""
import io
import os
import shutil
import sys
import tempfile

import pymupdf
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core

fails = []
TMP = tempfile.mkdtemp(prefix='pdfkit_')


def check(name, cond, extra=''):
    print(('  PASS  ' if cond else '  FAIL  ') + name + (f'   {extra}' if extra else ''))
    if not cond:
        fails.append(name)


def make_pdf(path, n=5, with_image=False):
    """造一个 n 页的 PDF，每页有中文文字（需要字体时用系统字体）。"""
    font = core._find_cjk_font()
    doc = pymupdf.open()
    for i in range(n):
        page = doc.new_page(width=595, height=842)
        txt = f'第{i + 1}页 测试内容 hello'
        if font:
            page.insert_text((72, 100), txt, fontsize=18,
                             fontname='cjk', fontfile=font)
        else:
            page.insert_text((72, 100), f'page {i + 1}', fontsize=18)
        if with_image:
            img = Image.linear_gradient('L').resize((900, 900))
            buf = io.BytesIO()
            img.convert('RGB').save(buf, 'PNG')
            buf.seek(0)
            page.insert_image(pymupdf.Rect(72, 200, 500, 628), stream=buf.getvalue())
    doc.save(path, garbage=3, deflate=True)
    doc.close()
    return path


print('== 1. 页码范围解析 ==')
check('all → 全部', core.parse_pages('all', 5) == [0, 1, 2, 3, 4])
check('1-3 → 前三页', core.parse_pages('1-3', 5) == [0, 1, 2])
check('1-3,5 → 含第5页', core.parse_pages('1-3,5', 5) == [0, 1, 2, 4])
check('7- 开放结尾', core.parse_pages('3-', 5) == [2, 3, 4])
check('重复页去重', core.parse_pages('1,1,2', 5) == [0, 1])
check('中文逗号也能认', core.parse_pages('1，3', 5) == [0, 2])
for bad in ('0', '9', '4-2', 'abc'):
    try:
        core.parse_pages(bad, 5)
        check(f'非法范围要报错：{bad}', False)
    except core.PdfError:
        check(f'非法范围要报错：{bad}', True)

print('== 2. 合并（不重新渲染，文字层保留）==')
a = make_pdf(os.path.join(TMP, 'a.pdf'), 3)
b = make_pdf(os.path.join(TMP, 'b.pdf'), 2)
out = os.path.join(TMP, 'merged.pdf')
ops = []
n = core.merge_pdfs([a, b], out, ops)
check('页数相加 3+2=5', n == 5)
chk = pymupdf.open(out)
check('实际文件也是 5 页', chk.page_count == 5)
t = chk[0].get_text()
check('文字层保留（不是被渲染成图片）', '第1页' in t or 'page 1' in t, repr(t[:30]))
chk.close()

print('== 3. 提取页面 ==')
ex = os.path.join(TMP, 'ex.pdf')
n = core.extract_pages(out, ex, '2-3', [])
chk = pymupdf.open(ex)
check('提取 2 页', n == 2 and chk.page_count == 2)
check('提取的第 1 页是原文第 2 页', '第2页' in chk[0].get_text(), repr(chk[0].get_text()[:20]))
chk.close()

print('== 4. 拆分 ==')
d1 = os.path.join(TMP, 'split_page')
made = core.split_pdf(out, d1, 'page')
check('每页一个文件 → 5 个', len(made) == 5)
check('文件都生成了', all(os.path.exists(p) for p in made))
d2 = os.path.join(TMP, 'split_chunk')
made2 = core.split_pdf(out, d2, 'chunk', n=2)
check('每 2 页一份 → 3 个', len(made2) == 3)
check('最后一份是 1 页', pymupdf.open(made2[-1]).page_count == 1)

print('== 5. 水印 ==')
wm = os.path.join(TMP, 'wm.pdf')
ops = []
n = core.watermark(out, wm, '内部资料 请勿外传', size=28, ops=ops)
chk = pymupdf.open(wm)
check('页数不变', n == 5 and chk.page_count == 5)
has_cjk = core._find_cjk_font() is not None
if has_cjk:
    check('中文水印真的画上去了', '内部资料' in chk[0].get_text(), repr(chk[0].get_text()[:40]))
    check('水印不破坏原有文字', '第1页' in chk[0].get_text())
chk.close()

if has_cjk:
    # 没字体时必须报错，而不是画成一堆问号
    orig = core._find_cjk_font
    core._find_cjk_font = lambda: None
    try:
        core.watermark(out, os.path.join(TMP, 'x.pdf'), '中文水印')
        check('中文没字体要报错', False)
    except core.PdfError:
        check('中文没字体要报错', True)
    finally:
        core._find_cjk_font = orig

print('== 6. PDF 转图片 ==')
dimg = os.path.join(TMP, 'imgs')
made = core.pdf_to_images(out, dimg, dpi=72)
check('5 页 → 5 张图', len(made) == 5)
im = Image.open(made[0])
check('图片能正常打开且有尺寸', im.width > 100 and im.height > 100, f'{im.size}')

print('== 7. 图片转 PDF ==')
p1 = os.path.join(TMP, 'i1.png')
p2 = os.path.join(TMP, 'i2.jpg')
Image.new('RGB', (800, 600), (200, 30, 30)).save(p1)
Image.new('RGB', (400, 900), (30, 30, 200)).save(p2, 'JPEG')
ip = os.path.join(TMP, 'img2pdf.pdf')
n = core.images_to_pdf([p1, p2], ip)
chk = pymupdf.open(ip)
check('2 张图 → 2 页', n == 2 and chk.page_count == 2)
check('页面是 A4 尺寸', abs(chk[0].rect.width - 595) < 2, f'{chk[0].rect.width:.0f}')
chk.close()

print('== 8. 压缩（唯一有损操作）==')
big = make_pdf(os.path.join(TMP, 'big.pdf'), 2, with_image=True)
small = os.path.join(TMP, 'small.pdf')
ops = []
before, after = core.compress_pdf(big, small, dpi=80, quality=55, ops=ops)
check('压缩后变小', after < before, f'{before/1024:.0f}KB → {after/1024:.0f}KB')
check('有损压缩有明确警告', any('有损' in s for s in ops), str(ops))
chk = pymupdf.open(small)
check('压缩后页数不变', chk.page_count == 2)
chk.close()

p_big = os.path.join(TMP, 'photo.png')
Image.linear_gradient('L').resize((2400, 2400)).convert('RGB').save(p_big)
p_small = os.path.join(TMP, 'photo_small.jpg')
b2, a2 = core.compress_image(p_big, p_small, max_side=800, quality=70)
check('图片压缩后变小', a2 < b2, f'{b2/1024:.0f}KB → {a2/1024:.0f}KB')
check('图片缩到 800 长边', max(Image.open(p_small).size) <= 800)

print('== 9. 概况 ==')
d = core.info(out)
check('页数正确', d['页数'] == 5, str(d['页数']))
check('有大小信息', d['大小MB'] > 0)
check('能读出首页文字量', d['首页文字量'] > 0, str(d['首页文字量']))

print('== 10. 异常输入 ==')
try:
    core.info(os.path.join(TMP, 'nope.pdf'))
    check('文件不存在要报错', False)
except core.PdfError:
    check('文件不存在要报错', True)
badp = os.path.join(TMP, 'bad.pdf')
with open(badp, 'wb') as fh:
    fh.write(b'not a real pdf at all')
try:
    core.info(badp)
    check('坏 PDF 要报错', False)
except core.PdfError:
    check('坏 PDF 要报错', True)

shutil.rmtree(TMP, ignore_errors=True)

print()
if fails:
    print(f'❌ {len(fails)} 项失败：' + '、'.join(fails))
    sys.exit(1)
print('✅ 全部通过')
