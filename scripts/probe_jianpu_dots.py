#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""像素级探针：检查简谱局部区域里数字与点的精确位置，解决「八度点 vs 附点/弧线」「跳音点」争议。

两种模式：
  ascii  : 打印局部像素 ASCII 图（一眼看清点的位置，适合 1~3 个音符，绝对不产生误读）
  list   : 列出区域内所有连通域的外接框（x/y 范围、宽高、面积），按 y 分行、x 排序

用法：
  python probe_jianpu_dots.py <图片路径> <x0,x1,y0,y1> [--mode ascii|list] [--thresh 140] [--scale 4]

坐标提示：先用 ViewImage 看整张分块图估算像素区域，再用 ascii 模式精确核对；
对 790px 宽的低清图，数字高度约 12px、八度点约 3×3px、点在数字正上方（距离数字顶约 4~10px）或减时线下方。
"""
import argparse
from collections import deque

import numpy as np
from PIL import Image


def connected_boxes(a):
    """二值矩阵 a (H,W) bool → 8 连通域列表 [(x0,x1,y0,y1,area)]（闭区间坐标）。"""
    H, W = a.shape
    vis = np.zeros((H, W), dtype=bool)
    out = []
    for y in range(H):
        for x in range(W):
            if a[y, x] and not vis[y, x]:
                q = deque([(y, x)])
                vis[y, x] = True
                minx = maxx = x
                miny = maxy = y
                area = 0
                while q:
                    cy, cx = q.popleft()
                    area += 1
                    if cx < minx:
                        minx = cx
                    elif cx > maxx:
                        maxx = cx
                    if cy < miny:
                        miny = cy
                    elif cy > maxy:
                        maxy = cy
                    for dy in (-1, 0, 1):
                        for dx in (-1, 0, 1):
                            ny, nx = cy + dy, cx + dx
                            if 0 <= ny < H and 0 <= nx < W and a[ny, nx] and not vis[ny, nx]:
                                vis[ny, nx] = True
                                q.append((ny, nx))
                out.append((minx, maxx, miny, maxy, area))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('image')
    ap.add_argument('box', help='x0,x1,y0,y1（原图像素，闭区间端点范围）')
    ap.add_argument('--mode', choices=['ascii', 'list'], default='ascii')
    ap.add_argument('--thresh', type=int, default=140)
    ap.add_argument('--save-zoom', default='', help='可选：把该框按最近邻放大保存为 png，方便肉眼复核')
    args = ap.parse_args()

    x0, x1, y0, y1 = [int(v) for v in args.box.split(',')]
    im = Image.open(args.image).convert('L')
    gray = np.array(im)[y0:y1 + 1, x0:x1 + 1]

    if args.save_zoom:
        im.crop((x0, y0, x1 + 1, y1 + 1)).resize(
            ((x1 - x0 + 1) * 4, (y1 - y0 + 1) * 4), Image.NEAREST).save(args.save_zoom)

    if args.mode == 'ascii':
        tens = ''.join(str((x // 10) % 10) if x % 10 == 0 else ' ' for x in range(x0, x1 + 1))
        ones = ''.join(str(x % 10) for x in range(x0, x1 + 1))
        print('     ' + tens)
        print('     ' + ones)
        for yy in range(y0, y1 + 1):
            row = gray[yy - y0]
            s = ''.join('#' if v < 120 else ('+' if v < 190 else '.') for v in row)
            print(f'{yy:4d} {s}')
    else:
        boxes = connected_boxes(gray < args.thresh)
        boxes = [b for b in boxes if b[4] >= 4]
        boxes.sort(key=lambda b: (b[2] // 8, b[0]))
        seen = set()
        for bx0, bx1, by0, by1, area in boxes:
            bx0 += x0
            bx1 += x0
            by0 += y0
            by1 += y0
            key = (bx0, bx1, by0, by1)
            if key in seen:
                continue
            seen.add(key)
            w, h = bx1 - bx0 + 1, by1 - by0 + 1
            tag = '数字?' if (10 <= h <= 50 and w >= 4 and area >= 30) else ('小点?' if (w <= 4 and h <= 4 and area >= 5) else ('横线?' if (w >= 15 and h <= 3) else ''))
            print(f'x={bx0:4d}-{bx1:4d} y={by0:4d}-{by1:4d} (w={w:2d}, h={h:2d}) area={area:4d}  {tag}')


if __name__ == '__main__':
    main()
