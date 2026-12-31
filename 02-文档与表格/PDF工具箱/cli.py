# -*- coding: utf-8 -*-
"""
PDF & 图片批量工具箱 —— 命令行入口

用法示例：
    python cli.py info       --pdf 合同.pdf
    python cli.py merge      --pdf a.pdf b.pdf c.pdf --out 合并.pdf
    python cli.py split      --pdf 汇总.pdf --mode chunk --n 5 --outdir 拆分
    python cli.py extract    --pdf 汇总.pdf --pages 1-3,7 --out 摘录.pdf
    python cli.py watermark  --pdf 标书.pdf --text "内部资料" --out 标书_水印.pdf
    python cli.py toimg      --pdf 材料.pdf --outdir 图片 --dpi 200
    python cli.py img2pdf    --images a.jpg b.jpg --out 相册.pdf
    python cli.py compress   --input 大文件.pdf --out 小文件.pdf
"""
import argparse
import os
import sys

import core


def _ops(lines):
    for s in lines:
        print('  · ' + s)


def cmd_info(a):
    d = core.info(a.pdf)
    for k, v in d.items():
        print(f'  {k}：{v}')


def cmd_merge(a):
    ops = []
    core.merge_pdfs(a.pdf, a.out, ops)
    _ops(ops)
    print(f'\n已生成：{os.path.abspath(a.out)}')


def cmd_split(a):
    ops = []
    made = core.split_pdf(a.pdf, a.outdir, a.mode, a.n, ops)
    _ops(ops)
    print(f'\n前 3 个：{[os.path.basename(p) for p in made[:3]]}')


def cmd_extract(a):
    ops = []
    core.extract_pages(a.pdf, a.out, a.pages, ops)
    _ops(ops)
    print(f'\n已生成：{os.path.abspath(a.out)}')


def cmd_watermark(a):
    ops = []
    core.watermark(a.pdf, a.out, a.text, a.size, angle=a.angle, gap=a.gap, ops=ops)
    _ops(ops)
    print(f'\n已生成：{os.path.abspath(a.out)}')


def cmd_toimg(a):
    ops = []
    core.pdf_to_images(a.pdf, a.outdir, a.dpi, a.fmt, ops)
    _ops(ops)
    print(f'\n输出目录：{os.path.abspath(a.outdir)}')


def cmd_img2pdf(a):
    ops = []
    core.images_to_pdf(a.images, a.out, ops=ops)
    _ops(ops)
    print(f'\n已生成：{os.path.abspath(a.out)}')


def cmd_compress(a):
    ops = []
    ext = os.path.splitext(a.input)[1].lower()
    if ext == '.pdf':
        core.compress_pdf(a.input, a.out, a.dpi, a.quality, ops)
    elif ext in core.SUPPORTED_IMG:
        core.compress_image(a.input, a.out, a.max_side, a.quality, ops)
    else:
        raise core.PdfError(f'不认识的文件类型：{ext}')
    _ops(ops)
    print(f'\n已生成：{os.path.abspath(a.out)}')


def main():
    ap = argparse.ArgumentParser(prog='PDF工具箱', description='PDF & 图片批量处理')
    sub = ap.add_subparsers(dest='cmd', required=True)

    p = sub.add_parser('info', help='查看 PDF 概况')
    p.add_argument('--pdf', required=True)
    p.set_defaults(func=cmd_info)

    p = sub.add_parser('merge', help='合并多个 PDF')
    p.add_argument('--pdf', nargs='+', required=True)
    p.add_argument('--out', required=True)
    p.set_defaults(func=cmd_merge)

    p = sub.add_parser('split', help='拆分 PDF')
    p.add_argument('--pdf', required=True)
    p.add_argument('--outdir', required=True)
    p.add_argument('--mode', default='page', choices=['page', 'chunk'])
    p.add_argument('--n', type=int, default=5, help='chunk 模式下每份页数')
    p.set_defaults(func=cmd_split)

    p = sub.add_parser('extract', help='提取指定页')
    p.add_argument('--pdf', required=True)
    p.add_argument('--pages', default='all', help="如 1-3,7,10- ；默认 all")
    p.add_argument('--out', required=True)
    p.set_defaults(func=cmd_extract)

    p = sub.add_parser('watermark', help='加平铺文字水印')
    p.add_argument('--pdf', required=True)
    p.add_argument('--out', required=True)
    p.add_argument('--text', default='内部资料 请勿外传')
    p.add_argument('--size', type=int, default=36)
    p.add_argument('--angle', type=int, default=35)
    p.add_argument('--gap', type=int, default=260)
    p.set_defaults(func=cmd_watermark)

    p = sub.add_parser('toimg', help='PDF 每页导出成图片')
    p.add_argument('--pdf', required=True)
    p.add_argument('--outdir', required=True)
    p.add_argument('--dpi', type=int, default=150)
    p.add_argument('--fmt', default='png', choices=['png', 'jpg'])
    p.set_defaults(func=cmd_toimg)

    p = sub.add_parser('img2pdf', help='图片合成 PDF')
    p.add_argument('--images', nargs='+', required=True)
    p.add_argument('--out', required=True)
    p.set_defaults(func=cmd_img2pdf)

    p = sub.add_parser('compress', help='压缩 PDF 或图片（有损，会提示）')
    p.add_argument('--input', required=True)
    p.add_argument('--out', required=True)
    p.add_argument('--dpi', type=int, default=120, help='PDF 压缩时的渲染 dpi')
    p.add_argument('--quality', type=int, default=70, help='JPEG 质量 1-95')
    p.add_argument('--max-side', type=int, default=1600, dest='max_side')
    p.set_defaults(func=cmd_compress)

    a = ap.parse_args()
    try:
        a.func(a)
    except core.PdfError as e:
        print(f'\n[错误] {e}', file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == '__main__':
    main()
