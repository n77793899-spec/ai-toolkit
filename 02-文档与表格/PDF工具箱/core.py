# -*- coding: utf-8 -*-
"""
PDF & 图片批量工具箱 —— 核心逻辑

覆盖接单平台上最常被点名的几件事：合并、拆分、提取页面、加文字水印、
PDF 转图片、图片转 PDF、压缩。

两条设计原则：
    1. 能原样保留的就原样保留。合并/拆分/提取都是「移动页面」，不重新渲染，
       所以文字层、书签、清晰度都不受影响。
    2. 只有「压缩」是有损的，且必须把压缩前后的大小和做法如实报出来，
       不能让人以为文件「变干净了」其实是被压糊了。
"""
import io
import os

import pymupdf
from PIL import Image

SUPPORTED_IMG = ('.png', '.jpg', '.jpeg', '.webp', '.bmp', '.tif', '.tiff')

# 中文水印必须有中文字体，Windows 自带的这几个够用
CJK_FONTS = [
    r'C:\Windows\Fonts\msyh.ttc',
    r'C:\Windows\Fonts\msyhl.ttc',
    r'C:\Windows\Fonts\simhei.ttf',
    r'C:\Windows\Fonts\simsun.ttc',
]


class PdfError(Exception):
    """给使用者看的错误。"""


def _find_cjk_font():
    for p in CJK_FONTS:
        if os.path.exists(p):
            return p
    return None


def parse_pages(spec, total):
    """把 '1-3,5,7-' 解析成 0 基页码列表。整份用 'all'。"""
    if not spec or spec.strip().lower() in ('all', '*'):
        return list(range(total))
    out = []
    for part in str(spec).replace('，', ',').split(','):
        part = part.strip()
        if not part:
            continue
        try:
            if '-' in part:
                a, _, b = part.partition('-')
                start = int(a) if a.strip() else 1
                end = int(b) if b.strip() else total
                if start < 1 or end > total or start > end:
                    raise PdfError(f'页码范围不合法：{part}（共 {total} 页）')
                out.extend(range(start - 1, end))
            else:
                n = int(part)
                if n < 1 or n > total:
                    raise PdfError(f'页码超出范围：{n}（共 {total} 页）')
                out.append(n - 1)
        except ValueError:
            raise PdfError(f'看不懂的页码范围：{part!r}（正确写法如 1-3,5,7-）')
    seen, uniq = set(), []
    for i in out:
        if i not in seen:
            seen.add(i)
            uniq.append(i)
    if not uniq:
        raise PdfError(f'没有选中任何页面：{spec}')
    return uniq


def _open(path):
    if not os.path.exists(path):
        raise PdfError(f'文件不存在：{path}')
    try:
        return pymupdf.open(path)
    except Exception as e:
        raise PdfError(f'打不开 PDF：{os.path.basename(path)} → {type(e).__name__}')


# ---------------- 合并 ----------------
def merge_pdfs(paths, out, ops=None):
    """按给定顺序合并多个 PDF。不重新渲染，书签和文字层都保留。"""
    if not paths:
        raise PdfError('没有要合并的文件')
    dst = pymupdf.open()
    total = 0
    for p in paths:
        src = _open(p)
        try:
            dst.insert_pdf(src)
            total += src.page_count
            if ops is not None:
                ops.append(f'{os.path.basename(p)}：{src.page_count} 页')
        finally:
            src.close()
    os.makedirs(os.path.dirname(os.path.abspath(out)) or '.', exist_ok=True)
    dst.save(out, garbage=3, deflate=True)
    dst.close()
    if ops is not None:
        ops.append(f'合并 {len(paths)} 个文件 → {total} 页')
    return total


# ---------------- 拆分 / 提取 ----------------
def extract_pages(src_path, out, spec='all', ops=None):
    """提取指定页面，输出为新 PDF。单页时也照常输出一个一页的 PDF。"""
    src = _open(src_path)
    try:
        pages = parse_pages(spec, src.page_count)
        dst = pymupdf.open()
        for i in pages:
            dst.insert_pdf(src, from_page=i, to_page=i)
        os.makedirs(os.path.dirname(os.path.abspath(out)) or '.', exist_ok=True)
        dst.save(out, garbage=3, deflate=True)
        dst.close()
        if ops is not None:
            ops.append(f'提取 {len(pages)} 页（原 {src.page_count} 页）→ '
                       f'{os.path.basename(out)}')
        return len(pages)
    finally:
        src.close()


def split_pdf(src_path, outdir, mode='page', n=1, ops=None):
    """拆分。mode='page' 每页一个文件；mode='chunk' 每 n 页一个文件。"""
    src = _open(src_path)
    try:
        os.makedirs(outdir, exist_ok=True)
        stem = os.path.splitext(os.path.basename(src_path))[0]
        total = src.page_count
        made = []
        if mode == 'page':
            groups = [(i, i, f'{stem}_p{i + 1:03d}.pdf') for i in range(total)]
        else:
            n = max(1, int(n))
            groups = []
            for start in range(0, total, n):
                end = min(start + n, total) - 1
                groups.append((start, end,
                               f'{stem}_p{start + 1:03d}-{end + 1:03d}.pdf'))
        for start, end, name in groups:
            dst = pymupdf.open()
            dst.insert_pdf(src, from_page=start, to_page=end)
            p = os.path.join(outdir, name)
            dst.save(p, garbage=3, deflate=True)
            dst.close()
            made.append(p)
        if ops is not None:
            ops.append(f'{total} 页按{mode}拆成 {len(made)} 个文件 → {outdir}')
        return made
    finally:
        src.close()


# ---------------- 水印 ----------------
def watermark(src_path, out, text='内部资料 请勿外传', size=36,
              color=(0.78, 0.78, 0.78), angle=35, gap=260, ops=None):
    """加平铺斜文字水印。中文需要系统字体，找不到就报错而不是画成一堆问号。

    实现说明：PyMuPDF 的 page.insert_text() 只吃 90° 的整数倍旋转，
    任意角度必须走 TextWriter + morph（先写平铺文字，再整体旋转）。
    颜色用浅灰而不是真透明：TextWriter 不支持逐字透明度，浅灰在白纸上
    看起来就是水印，且不会把底层内容糊住。
    """
    font_path = _find_cjk_font()
    has_cjk = any('\u4e00' <= ch <= '\u9fff' for ch in text)
    if has_cjk and not font_path:
        raise PdfError('水印含中文，但没找到可用的中文字体'
                       '（试过 C:\\Windows\\Fonts 下的 msyh/simhei/simsun）')
    font = pymupdf.Font(fontfile=font_path) if has_cjk else pymupdf.Font('helv')

    doc = _open(src_path)
    try:
        for page in doc:
            w, h = page.rect.width, page.rect.height
            tw = pymupdf.TextWriter(page.rect)
            y = -gap
            while y < h + gap:
                x = -gap
                while x < w + gap:
                    tw.append(pymupdf.Point(x, y), text, font=font, fontsize=size)
                    x += max(60, gap * 2.2)
                y += gap
            mat = pymupdf.Matrix(1, 1)
            mat.prerotate(angle)
            tw.write_text(page, color=color,
                          morph=(pymupdf.Point(w / 2, h / 2), mat))
        os.makedirs(os.path.dirname(os.path.abspath(out)) or '.', exist_ok=True)
        doc.save(out, garbage=3, deflate=True)
        if ops is not None:
            ops.append(f'已给 {doc.page_count} 页加上 {angle}° 水印「{text}」')
        return doc.page_count
    finally:
        doc.close()


# ---------------- 互转 ----------------
def pdf_to_images(src_path, outdir, dpi=150, fmt='png', ops=None):
    """每页导出成一张图片。dpi 只影响清晰度，不改原文件。"""
    doc = _open(src_path)
    try:
        os.makedirs(outdir, exist_ok=True)
        stem = os.path.splitext(os.path.basename(src_path))[0]
        made = []
        for i, page in enumerate(doc, 1):
            pix = page.get_pixmap(dpi=int(dpi))
            name = f'{stem}_p{i:03d}.{fmt}'
            p = os.path.join(outdir, name)
            pix.save(p)
            made.append(p)
        if ops is not None:
            sizes = [os.path.getsize(p) / 1024 for p in made]
            ops.append(f'{len(made)} 页 → {fmt.upper()} @ {dpi}dpi'
                       f'（单页 {min(sizes):.0f}–{max(sizes):.0f} KB）')
        return made
    finally:
        doc.close()


def images_to_pdf(paths, out, dpi=None, ops=None):
    """图片合成 PDF。默认不缩放（保持原分辨率），按 A4 等比居中。"""
    if not paths:
        raise PdfError('没有要转换的图片')
    doc = pymupdf.open()
    A4 = pymupdf.paper_rect('a4')
    for p in paths:
        if not os.path.exists(p):
            raise PdfError(f'图片不存在：{p}')
        try:
            img = Image.open(p)
            img.load()
        except Exception as e:
            raise PdfError(f'不是有效图片：{os.path.basename(p)} → {type(e).__name__}')
        page = doc.new_page(width=A4.width, height=A4.height)
        iw, ih = img.size
        k = min(A4.width / iw, A4.height / ih) * 0.92
        w, h = iw * k, ih * k
        rect = pymupdf.Rect((A4.width - w) / 2, (A4.height - h) / 2,
                            (A4.width + w) / 2, (A4.height + h) / 2)
        page.insert_image(rect, filename=p)
    os.makedirs(os.path.dirname(os.path.abspath(out)) or '.', exist_ok=True)
    doc.save(out, garbage=3, deflate=True)
    doc.close()
    if ops is not None:
        ops.append(f'{len(paths)} 张图片 → {os.path.basename(out)}')
    return len(paths)


# ---------------- 压缩（唯一有损的操作）----------------
def compress_pdf(src_path, out, dpi=120, quality=65, ops=None):
    """把每页重渲染成 JPEG 再打包。**有损**，文字层会消失，必须说明。"""
    src = _open(src_path)
    try:
        before = os.path.getsize(src_path)
        dst = pymupdf.open()
        for page in src:
            pix = page.get_pixmap(dpi=int(dpi))
            img = Image.open(io.BytesIO(pix.tobytes('png'))).convert('RGB')
            buf = io.BytesIO()
            img.save(buf, 'JPEG', quality=int(quality), optimize=True)
            buf.seek(0)
            p = dst.new_page(width=page.rect.width, height=page.rect.height)
            p.insert_image(p.rect, stream=buf.getvalue())
        os.makedirs(os.path.dirname(os.path.abspath(out)) or '.', exist_ok=True)
        dst.save(out, garbage=4, deflate=True)
        dst.close()
        after = os.path.getsize(out)
        ratio = (1 - after / before) * 100 if before else 0
        if ops is not None:
            ops.append(f'{before / 1024 / 1024:.2f} MB → {after / 1024 / 1024:.2f} MB'
                       f'（减少 {ratio:.0f}%）')
            ops.append('⚠ 这是有损压缩：每页被重新渲染成 JPEG，'
                       '**文字层和书签会丢失**，不能再复制文字')
        return before, after
    finally:
        src.close()


def compress_image(src_path, out, max_side=1600, quality=80, ops=None):
    """图片压缩：等比缩到 max_side 以内 + 降质量。"""
    try:
        img = Image.open(src_path)
        img.load()
    except Exception as e:
        raise PdfError(f'不是有效图片：{os.path.basename(src_path)} → {type(e).__name__}')
    before = os.path.getsize(src_path)
    if max(img.size) > max_side:
        k = max_side / max(img.size)
        img = img.resize((int(img.width * k), int(img.height * k)), Image.LANCZOS)
    os.makedirs(os.path.dirname(os.path.abspath(out)) or '.', exist_ok=True)
    if img.mode in ('RGBA', 'P'):
        img = img.convert('RGB')
    img.save(out, 'JPEG', quality=int(quality), optimize=True)
    after = os.path.getsize(out)
    if ops is not None:
        ops.append(f'{before / 1024:.0f} KB → {after / 1024:.0f} KB'
                   f'（{img.width}×{img.height}）')
    return before, after


def info(path):
    """看一眼这个 PDF 有什么。"""
    doc = _open(path)
    try:
        d = {'文件': os.path.basename(path),
             '页数': doc.page_count,
             '大小MB': round(os.path.getsize(path) / 1024 / 1024, 2),
             '加密': doc.is_encrypted,
             '元数据': {k: v for k, v in (doc.metadata or {}).items() if v}}
        p0 = doc[0]
        d['首页尺寸'] = f'{p0.rect.width:.0f}×{p0.rect.height:.0f} pt'
        d['首页文字量'] = len(p0.get_text().strip())
        return d
    finally:
        doc.close()
