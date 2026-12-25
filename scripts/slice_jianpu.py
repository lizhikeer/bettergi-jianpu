#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""简谱原图自动检测小节线并切分 2 小节一块的高清小图，支持选段、跨小节跳段拼接与重编号。

用法示例：
  # 全曲按每块 2 小节切分（文件名用原谱小节号 m01-02 ...）
  python slice_jianpu.py --images 简谱_1.png 简谱_2.png --out 简谱分块

  # 短版：只取原谱 m1-8、m20-52、m67-69，重编号为 n=1..44，每块 2 小节（跨行块自动拼接）
  python slice_jianpu.py --images 简谱_1.png 简谱_2.png 简谱_3.png 简谱_4.png \
      --out 简谱分块 --select "1-8,20-52,67-69" --relabel --prefix n --scale 3.0 --zip

  # 每张原图起始小节号不同（例如第2页从 m29 开始）时手动指定
  python slice_jianpu.py --images p1.png p2.png --start-bars "1,29" --out 简谱分块

依赖：Pillow、numpy。建议切完后人工抽查 2-3 张图，核对块数与小节号。
"""
import argparse
import json
import os
import sys
import zipfile

import numpy as np
from PIL import Image

if sys.platform == 'win32':
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass


def parse_select(spec):
    """'1-8,20-52,67-69' -> [1,2,...,8,20,...,52,67,68,69]"""
    out = []
    for part in spec.replace('，', ',').split(','):
        part = part.strip()
        if not part:
            continue
        if '-' in part or '–' in part:
            sep = '-' if '-' in part else '–'
            a, b = part.split(sep)
            a, b = int(a), int(b)
            step = 1 if b >= a else -1
            out.extend(range(a, b + step, step))
        else:
            out.append(int(part))
    return out


def find_systems(gray, min_run=None, thresh=180):
    """检测谱行（system）与小节线。

    原理（对简谱非常稳健）：
      - 简谱没有五线谱那种长符干，竖直方向上能形成长直黑线的只有小节线/起始纵线；
      - 起始小节线（或整组小节线）跨整个谱表组纵向贯通（允许 <=2px 抗锯齿微断裂），
        长度 >= max(60, 0.025*页高)（低分辨率图由 --min-run 覆盖）；
      - 按纵向重叠把这些长竖线聚成若干谱行区间 [y0, y1]；
      - 在每个谱行区间内统计每列暗像素数，>= 50% 区间高度 的列即小节线
        （可兼容小节线在谱表间断开的排版），相邻 20px 内的线合并（兼容双细终结线 ||）。

    返回按从上到下排列的 system 列表，每项含 bars=[(x0, x1), ...]。
    """
    H, W = gray.shape
    dark = gray < thresh
    seg_min = min_run if min_run else max(60, int(H * 0.025))
    bridge = 2

    segs = []
    pad = np.zeros(H + 2, dtype=np.int8)
    for x in range(W):
        pad[1:-1] = dark[:, x]
        d = np.diff(pad)
        ss = np.where(d == 1)[0]
        ee = np.where(d == -1)[0]
        merged = []
        for s, e in zip(ss.tolist(), ee.tolist()):
            if merged and s - merged[-1][1] <= bridge:
                merged[-1][1] = e
            else:
                merged.append([s, e])
        for s, e in merged:
            if e - s >= seg_min:
                segs.append((x, s, e))

    # 按 x 邻近（<=5px）分组，再合并同组内 y 重叠/接近（<=10px）的区间
    segs.sort(key=lambda t: t[0])
    xg = []
    for s in segs:
        if not xg or s[0] - xg[-1]['last_x'] > 5:
            xg.append({'last_x': s[0], 'xs': [s[0]], 'items': [s]})
        else:
            xg[-1]['last_x'] = s[0]
            xg[-1]['xs'].append(s[0])
            xg[-1]['items'].append(s)

    bands = []
    for g in xg:
        cx = sum(g['xs']) / len(g['xs'])
        ivs = []
        for it in sorted(g['items'], key=lambda t: t[1]):
            if ivs and it[1] - ivs[-1][1] <= 10:
                ivs[-1][1] = max(ivs[-1][1], it[2])
            else:
                ivs.append([it[1], it[2]])
        for a, b in ivs:
            bands.append((a, b, cx))

    # 按 y 重叠聚成谱行区间
    bands.sort()
    ys = []
    for a, b, cx in bands:
        if not ys or a > ys[-1][1]:
            ys.append([a, b])
        else:
            ys[-1][1] = max(ys[-1][1], b)

    row_ink = dark[:, int(W * 0.02):int(W * 0.98)].sum(axis=1)
    systems = []
    for i, (y0, y1) in enumerate(ys):
        bh = max(1, y1 - y0)
        # 候选列不仅要求暗像素总数 >= 0.5*bh，还要求存在「连续竖直段（桥接<=3px）>= 0.6*bh」，
        # 否则竖向波浪线琶音记号（横向来回折线、单列累计暗点很多但连续段极短）会被误判为小节线！
        cs = dark[y0:y1 + 1, :].sum(axis=0)
        cand = np.where(cs >= 0.35 * bh)[0]
        good_x = []
        for x in cand:
            col = dark[y0:y1 + 1, x].astype(np.int8)
            # 关键：不允许桥接空隙（bridge=0）！波浪线中心列会被斜笔连续穿过形成长暗段，
            # 一旦桥接 2~3px 间隙就会把整条波浪线连成假直线；真正的小节线是实心无间隙竖线。
            d = np.diff(np.concatenate(([0], col, [0])))
            ss = np.where(d == 1)[0].tolist()
            ee = np.where(d == -1)[0].tolist()
            longest = max((b - a for a, b in zip(ss, ee)), default=0)
            # 找最长连续段的区间，检查左右 6px 邻列在段内的暗像素比例：
            # 实心直小节线邻列几乎全白(<5%)，而波浪线沿中心轴来回摆动，左右 6px 邻列大面积被墨迹占据(>30%)。
            best_pair = max(((a, b) for a, b in zip(ss, ee)), key=lambda ab: ab[1] - ab[0], default=(0, 0))
            r0, r1 = y0 + best_pair[0], y0 + best_pair[1]
            seg_len = max(1, r1 - r0)
            side_frac = 0.0
            if r1 > r0 and 8 <= x < W - 8:
                side_frac = max(float(dark[r0:r1, x - 6].mean()), float(dark[r0:r1, x + 6].mean()))
            # 直线的最长连续段占其暗像素总数的比例高（跨两个谱表时每段约占一半 => >=0.42），
            # 而波浪线横向折返，最长连续段只占零头（~0.1），以此区分。
            # 单谱表小节线的连续段长度约为 0.028*页高（本批 ~121px / 页高 4329），
            # 门槛取 max(50, 0.018*页高)（~78-81px）：高于花括号弧尖(~63px)、波浪线折段(~15px)、数字1(~40px)，低于小节线(121px)。
            if (cs[x] >= 0.30 * bh and longest >= max(50.0, H * 0.021, 0.40 * cs[x])
                    and side_frac < 0.25):
                good_x.append(int(x))
        xs = np.array(good_x, dtype=int)
        groups = []
        for x in xs:
            if not groups or x - groups[-1][-1] > 6:
                groups.append([int(x)])
            else:
                groups[-1].append(int(x))
        bx = []
        for g in groups:
            v = sum(g) / len(g)
            if bx and v - bx[-1] < 20:
                continue
            bx.append(v)
        # 防碎条保护：若出现远窄于常规小节宽度的细缝区间（< 0.3*中位小节宽），去掉产生细缝且 cs 较小的边界
        if len(bx) >= 3:
            widths = [bx[k + 1] - bx[k] for k in range(len(bx) - 1)]
            mw = float(np.median(widths))
            changed = True
            while changed and len(bx) >= 3:
                changed = False
                for k in range(len(bx) - 1):
                    if bx[k + 1] - bx[k] < 0.3 * mw:
                        xi0, xi1 = int(round(bx[k])), int(round(bx[k + 1]))
                        # 删掉 cs 较小的那个边界（首尾边界优先删非最外侧者）
                        drop_idx = k if (k > 0 and cs[xi0] < cs[xi1]) else (k + 1 if k + 1 < len(bx) - 1 else k)
                        bx.pop(drop_idx)
                        changed = True
                        break
        if len(bx) < 2:
            continue

        # 上下墨水范围（用于保留八度点、弧线等），不越过与相邻谱行的中点
        yc = (y0 + y1) / 2
        prev_y1 = ys[i - 1][1] if i > 0 else 0
        next_y0 = ys[i + 1][0] if i < len(ys) - 1 else H - 1
        up_limit = max(0, int((prev_y1 + y0) / 2)) if i > 0 else 0
        dn_limit = min(H - 1, int((y1 + next_y0) / 2)) if i < len(ys) - 1 else H - 1
        # 防止 prev_y1/y0 因非相邻区间交叉导致 limit 倒置
        up_limit = min(up_limit, y0)
        dn_limit = max(dn_limit, y1)

        gap_limit = max(10, int(bh * 0.10))
        ink_y0 = y0
        gap = 0
        yy = y0 - 1
        while yy > up_limit:
            if row_ink[yy] > 4:
                ink_y0 = yy
                gap = 0
            else:
                gap += 1
                if gap > gap_limit:
                    break
            yy -= 1
        ink_y1 = y1
        gap = 0
        yy = y1 + 1
        while yy < dn_limit:
            if row_ink[yy] > 4:
                ink_y1 = yy
                gap = 0
            else:
                gap += 1
                if gap > gap_limit:
                    break
            yy += 1

        bars = [(bx[k], bx[k + 1]) for k in range(len(bx) - 1)]
        systems.append({
            'y_top': y0, 'y_bot': y1,
            'ink_top': ink_y0, 'ink_bot': ink_y1,
            'up_limit': up_limit, 'dn_limit': dn_limit,
            'xs': bx, 'bars': bars,
        })
    return systems


def process_image(path, min_run=None, thresh=180):
    im = Image.open(path).convert('RGB')
    gray = np.array(im.convert('L'))
    systems = find_systems(gray, min_run=min_run, thresh=thresh)
    # 把原图所有小节按顺序展开为 [{bar_no, sys_idx, idx_in_sys, box_x, sys_top..}]
    bars = []
    cur_no = 0
    for sidx, s in enumerate(systems):
        nbar = len(s['bars'])
        widths = [x1 - x0 for x0, x1 in s['bars']]
        med_w = sorted(widths)[len(widths) // 2]
        pad_edge = max(4, int(round(med_w * 0.04)))
        pad_label = max(pad_edge, int(round(med_w * 0.30)))
        # 上下留白：在墨水上/下再各加一点余量，但不越过上下 system 中线
        top_extra = max(8, int(round(med_w * 0.07)))
        bot_extra = max(6, int(round(med_w * 0.04)))
        cy0 = max(s['up_limit'], s['ink_top'] - top_extra)
        cy1 = min(s['dn_limit'], s['ink_bot'] + bot_extra)
        for i, (x0, x1) in enumerate(s['bars']):
            cur_no += 1
            lx0 = max(0, int(round(x0 - (pad_label if i == 0 else pad_edge))))
            lx1 = min(im.width, int(round(x1 + pad_edge)))
            bars.append({
                'bar_no': cur_no, 'sys_idx': sidx, 'idx_in_sys': i, 'n_in_sys': nbar,
                'x0': lx0, 'x1': lx1, 'y0': cy0, 'y1': cy1,
                'sys_y0': s['y_top'], 'sys_y1': s['y_bot'],
                'raw_barline_x0': x0, 'raw_barline_x1': x1,
            })
    return im, systems, bars


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--images', nargs='+', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--select', default='', help='原谱小节范围，如 "1-8,20-52,67-69"')
    ap.add_argument('--relabel', action='store_true', help='把选中的小节节重编号为 1..N')
    ap.add_argument('--start-bars', default='', help='每张图的第 1 小节号（逗号分隔），默认按上张累计')
    ap.add_argument('--per-tile', type=int, default=2)
    ap.add_argument('--prefix', default='m')
    ap.add_argument('--zpad', type=int, default=2)
    ap.add_argument('--scale', type=float, default=1.3)
    ap.add_argument('--min-run', type=int, default=None, help='判定小节线的最小竖线像素长度（一般自动）')
    ap.add_argument('--join-gap', type=int, default=6, help='跨行拼接时两块之间的白边像素（原图像素）')
    ap.add_argument('--zip', action='store_true', help='同时打包 <out>.zip')
    ap.add_argument('--thresh', type=int, default=180, help='二值化灰度阈值（默认 180）')
    ap.add_argument('--dry-run', action='store_true', help='只打印检测到的谱行与小节，不写图片')
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    all_bars = []
    start_override = [int(x) for x in args.start_bars.split(',')] if args.start_bars else []
    next_expected = 1

    for img_idx, p in enumerate(args.images):
        im, systems, bars = process_image(p, min_run=args.min_run, thresh=args.thresh)
        first_no = start_override[img_idx] if img_idx < len(start_override) else next_expected
        offset = first_no - (bars[0]['bar_no'] if bars else 1)
        print(f'{os.path.basename(p)}: 检测到 {len(systems)} 个谱行, {len(bars)} 小节; '
              f'每行小节数 {[len(s["bars"]) for s in systems]}; 起始小节号={first_no}')
        for b in bars:
            b['orig_no'] = b['bar_no'] + offset
            b['im'] = im
            b['src_name'] = os.path.basename(p)
            all_bars.append(b)
        if bars:
            next_expected = bars[-1]['orig_no'] + 1

    if args.dry_run:
        print('（dry-run：未写出图片）')
        return

    by_orig = {b['orig_no']: b for b in all_bars}
    if args.select:
        wanted = parse_select(args.select)
    else:
        wanted = [b['orig_no'] for b in all_bars]

    missing = [n for n in wanted if n not in by_orig]
    if missing:
        raise SystemExit(f'选中的小节在图片中未检测到: {missing}（请检查 --start-bars 或 --min-run）')

    seq = []
    for i, orig_no in enumerate(wanted):
        n_out = (i + 1) if args.relabel else orig_no
        seq.append((n_out, orig_no))

    # 分组为每块 per_tile 小节；原谱小节号发生跳变（跨选段拼接）时必须断开，不能把两段的尾/头拼进同一块
    runs = []
    for item in seq:
        if not runs:
            runs.append([item])
            continue
        pn, po = runs[-1][-1]
        if item[0] == pn + 1 and item[1] == po + 1:
            runs[-1].append(item)
        else:
            runs.append([item])
    groups = []
    for r in runs:
        for i in range(0, len(r), args.per_tile):
            groups.append(r[i:i + args.per_tile])

    manifest = {'source_images': args.images, 'relabel': args.relabel,
                'mapping': [{'n': n_out, 'orig': orig} for n_out, orig in seq],
                'tiles': []}

    for g in groups:
        n0, o0 = g[0]
        n1, o1 = g[-1]
        b_first, b_last = by_orig[o0], by_orig[o1]
        im0 = b_first['im']
        s0 = str(n0).zfill(args.zpad)
        s1 = str(n1).zfill(args.zpad)
        name = f'{args.prefix}{s0}' if len(g) == 1 else f'{args.prefix}{s0}-{s1}'
        # 判断是否同一张图且同一谱行内相邻（可直接整矩形裁切，没有拼接缝）
        adjacent = all(
            by_orig[g[k][1]]['im'] is by_orig[g[k + 1][1]]['im']
            and by_orig[g[k][1]]['sys_idx'] == by_orig[g[k + 1][1]]['sys_idx']
            and by_orig[g[k][1]]['orig_no'] + 1 == by_orig[g[k + 1][1]]['orig_no']
            for k in range(len(g) - 1)
        )
        if adjacent:
            y0 = min(by_orig[o]['y0'] for _, o in g)
            y1 = max(by_orig[o]['y1'] for _, o in g)
            # 合并块内所有小节：首小节左缘到末小节右缘（中间的小节线全部保留）
            x0 = by_orig[g[0][1]]['x0']
            x1 = by_orig[g[-1][1]]['x1']
            crop = im0.crop((x0, y0, x1, y1))
        else:
            # 跨行拼接：按谱表小节线的纵向位置对齐各块，保证行A/行B/低音行水平对齐
            pieces = []
            up_margins, dn_margins = [], []
            for _, o in g:
                b = by_orig[o]
                c = b['im'].crop((b['x0'], b['y0'], b['x1'], b['y1']))
                pieces.append(c)
                up_margins.append(b['sys_y0'] - b['y0'])
                dn_margins.append(b['y1'] - b['sys_y1'])
            ref_up = max(up_margins)
            staff_h = max(by_orig[o]['sys_y1'] - by_orig[o]['sys_y0'] for _, o in g)
            total_h = ref_up + staff_h + max(dn_margins)
            w = sum(c.width for c in pieces) + args.join_gap * (len(pieces) - 1)
            canvas = Image.new('RGB', (w, total_h), (255, 255, 255))
            xx = 0
            for c, um in zip(pieces, up_margins):
                y_place = ref_up - um
                canvas.paste(c, (xx, y_place))
                xx += c.width + args.join_gap
            crop = canvas

        if args.scale and args.scale != 1.0:
            new_size = (max(1, int(round(crop.width * args.scale))),
                        max(1, int(round(crop.height * args.scale))))
            crop = crop.resize(new_size, Image.LANCZOS)
        outp = os.path.join(args.out, name + '.png')
        crop.save(outp)
        orig_span = [o for _, o in g]
        manifest['tiles'].append({'file': name + '.png', 'n': [nn for nn, _ in g], 'orig': orig_span,
                                  'joined': not adjacent})
        print(f'  {name}.png  n={ [nn for nn, _ in g] }  原谱 m={orig_span}  '
              f'{"拼接" if not adjacent else "直裁"}  {crop.width}x{crop.height}')

    mpath = os.path.join(args.out, '切分映射.json')
    json.dump(manifest, open(mpath, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    if args.zip:
        zpath = args.out.rstrip('/\\') + '.zip'
        with zipfile.ZipFile(zpath, 'w', zipfile.ZIP_DEFLATED) as zf:
            for t in manifest['tiles']:
                fp = os.path.join(args.out, t['file'])
                zf.write(fp, arcname=t['file'])
        print('已打包:', zpath)
    print(f'完成：共 {len(groups)} 块，覆盖输出 n={seq[0][0]}..{seq[-1][0]}。映射表 {mpath}')


if __name__ == '__main__':
    main()
