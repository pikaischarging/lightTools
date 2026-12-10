#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PDF <-> PNG 双向转换工具

功能:
  pdf-to-png : 将 PDF 每一页渲染为 PNG 图片, 按 1.png, 2.png, 3.png... 编号输出到指定目录
  png-to-pdf : 读取一个目录内以数字前缀编号 (1.png, 2.png, 10_xx.png...) 的图片,
               按数字顺序合并为一个 PDF 文件

依赖:
  PyMuPDF (pymupdf)  ->  PDF 渲染
  Pillow (PIL)       ->  图片处理与合成 PDF

用法示例:
  python pdf2png.py pdf-to-png input.pdf -o out_dir --dpi 200
  python pdf2png.py png-to-pdf img_dir -o result.pdf
"""

import argparse
import os
import re
import sys

try:
    import pymupdf  # PyMuPDF 新版推荐的导入名
except ImportError:  # pragma: no cover - 兼容旧版
    try:
        import fitz as pymupdf
    except ImportError:
        sys.exit("错误: 未安装 PyMuPDF, 请运行: pip install pymupdf")

try:
    from PIL import Image
except ImportError:
    sys.exit("错误: 未安装 Pillow, 请运行: pip install pillow")


# 支持的图片扩展名 (png-to-pdf 时识别这些文件)
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp")


def pdf_to_png(pdf_path: str, out_dir: str, dpi: int = 200, password: str = None) -> None:
    """将 PDF 每页渲染为 PNG, 以 1.png, 2.png ... 命名输出到 out_dir。

    若 PDF 加密, 通过 password 参数提供密码 (支持用户密码和属主密码)。
    """
    if not os.path.isfile(pdf_path):
        sys.exit(f"错误: 找不到 PDF 文件: {pdf_path}")

    os.makedirs(out_dir, exist_ok=True)

    # dpi 转缩放矩阵: PDF 默认 72 dpi
    zoom = dpi / 72.0
    matrix = pymupdf.Matrix(zoom, zoom)

    doc = pymupdf.open(pdf_path)
    try:
        # 处理加密 PDF
        if doc.needs_pass:
            if password is None:
                sys.exit("错误: 该 PDF 已加密, 请使用 -p/--password 提供打开密码")
            if not doc.authenticate(password):
                sys.exit("错误: PDF 密码不正确, 无法打开")
            print("已通过密码验证, 开始转换...")
        page_count = doc.page_count
        if page_count == 0:
            sys.exit("错误: 该 PDF 没有任何页面")

        for i, page in enumerate(doc, start=1):
            pix = page.get_pixmap(matrix=matrix)
            out_path = os.path.join(out_dir, f"{i}.png")
            pix.save(out_path)
            print(f"  [{i}/{page_count}] -> {out_path}")
    finally:
        doc.close()

    print(f"完成: 共导出 {page_count} 张 PNG 到 {out_dir}")


def _numeric_prefix_key(filename: str):
    """提取文件名开头的数字前缀作为排序键; 无数字前缀的排到最后。"""
    m = re.match(r"^(\d+)", os.path.basename(filename))
    if m:
        return (0, int(m.group(1)), filename)
    return (1, 0, filename)


def png_to_pdf(img_dir: str, out_pdf: str) -> None:
    """读取目录内以数字前缀编号的图片, 按数字顺序合并为一个 PDF。"""
    if not os.path.isdir(img_dir):
        sys.exit(f"错误: 找不到目录: {img_dir}")

    # 收集图片文件
    files = [
        os.path.join(img_dir, f)
        for f in os.listdir(img_dir)
        if f.lower().endswith(IMAGE_EXTS) and os.path.isfile(os.path.join(img_dir, f))
    ]
    if not files:
        sys.exit(f"错误: 目录中没有找到图片文件: {img_dir}")

    # 只保留以数字前缀开头的图片, 并按数字排序
    numbered = [f for f in files if re.match(r"^\d+", os.path.basename(f))]
    if not numbered:
        sys.exit("错误: 目录中没有以数字编号 (如 1.png, 2.png) 开头的图片")

    numbered.sort(key=_numeric_prefix_key)

    print("将按以下顺序合并:")
    for f in numbered:
        print(f"  {os.path.basename(f)}")

    # 打开图片并统一转为 RGB (PDF 不支持带 alpha 通道)
    images = []
    for f in numbered:
        im = Image.open(f)
        if im.mode in ("RGBA", "P", "LA"):
            im = im.convert("RGB")
        elif im.mode != "RGB":
            im = im.convert("RGB")
        images.append(im)

    out_dir = os.path.dirname(os.path.abspath(out_pdf))
    os.makedirs(out_dir, exist_ok=True)

    first, rest = images[0], images[1:]
    first.save(out_pdf, "PDF", resolution=100.0, save_all=True, append_images=rest)

    for im in images:
        im.close()

    print(f"完成: 已合并 {len(numbered)} 张图片 -> {out_pdf}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="PDF <-> PNG 双向转换工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # pdf-to-png
    p1 = sub.add_parser("pdf-to-png", help="PDF 转 PNG (每页一张, 按 1,2,3... 编号)")
    p1.add_argument("pdf", help="输入的 PDF 文件路径")
    p1.add_argument("-o", "--output", default="png_output",
                    help="输出目录 (默认: png_output)")
    p1.add_argument("--dpi", type=int, default=200,
                    help="渲染分辨率 DPI (默认: 200, 越大越清晰但文件越大)")
    p1.add_argument("-p", "--password", default=None,
                    help="PDF 打开密码 (加密文件需要, 用户密码或属主密码均可)")

    # png-to-pdf
    p2 = sub.add_parser("png-to-pdf", help="PNG 转 PDF (按数字前缀顺序合并)")
    p2.add_argument("dir", help="包含编号图片的输入目录")
    p2.add_argument("-o", "--output", default="output.pdf",
                    help="输出的 PDF 文件路径 (默认: output.pdf)")

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "pdf-to-png":
        pdf_to_png(args.pdf, args.output, args.dpi, args.password)
    elif args.command == "png-to-pdf":
        png_to_pdf(args.dir, args.output)


if __name__ == "__main__":
    main()
