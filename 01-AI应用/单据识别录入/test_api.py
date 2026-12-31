# -*- coding: utf-8 -*-
"""端到端接口测试：真实 HTTP 打到本地服务，验证上传→校验→导出全链路。"""
import io
import os
import sys

import httpx
import openpyxl
import pymupdf
from PIL import Image

BASE = 'http://127.0.0.1:8000'
HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, 'samples')
# 测试产物别堆在项目根：统一放 _测试产物/，可以随时整个删掉
TMP = os.path.join(HERE, '_测试产物')
os.makedirs(TMP, exist_ok=True)
OUT = os.path.join(TMP, 'web_test_result.xlsx')

fails = []


def check(name, cond, extra=''):
    print(('  PASS  ' if cond else '  FAIL  ') + name + (f'   {extra}' if extra else ''))
    if not cond:
        fails.append(name)


def build_pdf(path, imgs):
    """把几张图合成一个多页 PDF，用来测拆页"""
    doc = pymupdf.open()
    for p in imgs:
        im = Image.open(p).convert('RGB')
        buf = io.BytesIO()
        im.save(buf, 'png')
        pg = doc.new_page(width=im.width, height=im.height)
        pg.insert_image(pymupdf.Rect(0, 0, im.width, im.height), stream=buf.getvalue())
    doc.save(path)
    doc.close()
    return path


with httpx.Client(base_url=BASE, timeout=180) as c:
    print('== 1. 健康检查与首页 ==')
    check('health ok', c.get('/api/health').json().get('ok') is True)
    home = c.get('/')
    check('首页 200', home.status_code == 200)
    check('首页含标题', '单据识别录入' in home.text)
    check('首页不含密钥', 'DEEPSEEK' not in home.text and 'sk-' not in home.text)

    print('== 2. 建任务 ==')
    jid = c.post('/api/job').json()['job_id']
    check('拿到 job_id', bool(jid), jid)

    print('== 3. 逐张上传 ==')
    files = sorted(f for f in os.listdir(SAMPLES) if f.lower().endswith(('.png', '.jpg')))
    recs = []
    for fn in files:
        with open(os.path.join(SAMPLES, fn), 'rb') as fh:
            r = c.post(f'/api/upload/{jid}', files={'file': (fn, fh.read(), 'image/png')})
        check(f'{fn} 返回 200', r.status_code == 200, str(r.status_code))
        recs.append(r.json()['pages'][0])

    for r in recs:
        print(f"     {r.get('_file')}: 票号={r.get('invoice_no')} 金额={r.get('total')} 问题={r.get('_issues')}")

    check('三张都有字段', all(x.get('invoice_no') for x in recs))
    bad = [x for x in recs if x.get('_issues')]
    check('至少一张被判需复核', len(bad) >= 1, f'异常 {len(bad)} 张')
    dup = [x for x in recs if any('重复' in i for i in x.get('_issues', []))]
    check('票号重复被抓到', len(dup) >= 1)
    badamt = [x for x in recs if any('合计不符' in i for i in x.get('_issues', []))]
    check('合计不符被抓到', len(badamt) >= 1)

    print('== 4. 导出 Excel ==')
    r = c.get(f'/api/export/{jid}')
    check('导出 200', r.status_code == 200, str(r.status_code))
    check('是 xlsx 类型', 'spreadsheetml' in r.headers.get('content-type', ''))
    check('有文件名头', 'filename=' in r.headers.get('content-disposition', ''))
    with open(OUT, 'wb') as fh:
        fh.write(r.content)
    check('文件非空', os.path.getsize(OUT) > 4000, f'{os.path.getsize(OUT)} bytes')

    wb = openpyxl.load_workbook(OUT)
    check('三个 sheet', wb.sheetnames == ['明细', '异常', '汇总'], str(wb.sheetnames))
    check('明细行数 = 图数+1', wb['明细'].max_row == len(files) + 1, str(wb['明细'].max_row))
    check('异常表有内容', wb['异常'].max_row >= 2)
    check('汇总含发票价税合计', any(r[0] == '发票价税合计'
                                   for r in wb['汇总'].iter_rows(values_only=True)))

    print('== 5. PDF 拆页 ==')
    pdf_path = os.path.join(TMP, 'test_multipage.pdf')
    build_pdf(pdf_path, [os.path.join(SAMPLES, f) for f in files])
    check('测试 PDF 已生成', os.path.getsize(pdf_path) > 1000,
          f'{os.path.getsize(pdf_path)} bytes')
    with open(pdf_path, 'rb') as fh:
        r = c.post(f'/api/upload/{jid}',
                   files={'file': ('多页发票.pdf', fh.read(), 'application/pdf')})
    check('PDF 返回 200', r.status_code == 200, str(r.status_code))
    j = r.json()
    pages = j.get('pages', [])
    check('PDF 拆出 3 页', len(pages) == 3, str(len(pages)))
    check('页名带 #p 后缀', all('#p' in (p.get('_file') or '') for p in pages),
          str([p.get('_file') for p in pages]))
    check('每页都抽到票号', all(p.get('invoice_no') for p in pages),
          str([p.get('invoice_no') for p in pages]))

    r = c.get(f'/api/export/{jid}')
    with open(OUT, 'wb') as fh:
        fh.write(r.content)
    wb = openpyxl.load_workbook(OUT)
    check('明细行数 = 图片 + PDF 页 + 表头',
          wb['明细'].max_row == len(files) + 3 + 1, str(wb['明细'].max_row))

    print('== 6. 二次校验开关 ==')
    fn = files[0]
    with open(os.path.join(SAMPLES, fn), 'rb') as fh:
        r = c.post(f'/api/upload/{jid}?verify=1',
                   files={'file': ('二次校验_' + fn, fh.read(), 'image/png')})
    check('verify=1 返回 200', r.status_code == 200, str(r.status_code))
    pg = (r.json().get('pages') or [{}])[0]
    check('返回结构含 _issues', isinstance(pg.get('_issues'), list), str(pg.get('_issues')))

    print('== 7. 一页多票自动切分 ==')
    mp = os.path.join(HERE, 'samples_multi', '一页贴两张.png')
    with open(mp, 'rb') as fh:
        r = c.post(f'/api/upload/{jid}',
                   files={'file': ('一页两张.png', fh.read(), 'image/png')})
    check('多票页返回 200', r.status_code == 200, str(r.status_code))
    pp = r.json().get('pages') or []
    check('切成 2 条', len(pp) == 2, str(len(pp)))
    check('行名带 #r 后缀', all('#r' in (x.get('_file') or '') for x in pp),
          str([x.get('_file') for x in pp]))
    check('两张票号不同', len({x.get('invoice_no') for x in pp}) == 2,
          str([x.get('invoice_no') for x in pp]))
    check('返回整批 rows 供交叉核对', isinstance(j.get('rows'), list),
          str(type(j.get('rows'))))

    print('== 8. 异常路径 ==')
    with open(os.path.join(HERE, 'README.md'), 'rb') as fh:
        r = c.post(f'/api/upload/{jid}', files={'file': ('README.md', fh.read(), 'text/markdown')})
    check('非图片被拒 400', r.status_code == 400, str(r.status_code))

    bad_png = b'not really a png'
    r = c.post(f'/api/upload/{jid}', files={'file': ('fake.png', bad_png, 'image/png')})
    check('伪装图片被拒 400', r.status_code == 400, str(r.status_code))

    r = c.post(f'/api/upload/{jid}',
               files={'file': ('broken.pdf', b'%PDF-1.4 this is broken', 'application/pdf')})
    check('损坏 PDF 被拒 400', r.status_code == 400, str(r.status_code))

    r = c.get('/api/export/nonexistent')
    check('不存在的任务 404', r.status_code == 404, str(r.status_code))
    r = c.post('/api/upload/nonexistent', files={'file': ('a.png', b'x', 'image/png')})
    check('往不存在任务上传 404', r.status_code == 404, str(r.status_code))

print()
if fails:
    print(f'❌ {len(fails)} 项失败：' + '、'.join(fails))
    sys.exit(1)
print('✅ 全部通过')
