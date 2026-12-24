#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把 AI 转录的简谱 JSON（每小节 up/low 数组）构建成 BetterGI 曲谱（type: midi）。

两种用法：
  1) 外部配置 JSON（推荐，不用改代码）：
       python build_score.py --config my_song.json
     my_song.json 可以是单个配置对象：
       {"name":"晴天","src":".../简谱转录_合并.json","out":".../晴天.json","bpm":74, ...}
     也可以是 {key: {...}} 字典，此时加 --key 指定，或一次构建全部。

  2) 脚本内 CONFIG 字典（适合多首歌集中管理）：
       python build_score.py <key>

配置字段：
  src (必填)  : ai_import.py 生成的 简谱转录_合并.json 路径
  out (必填)  : 输出 BetterGI 曲谱 .json 路径
  name, author, desc : 曲名、署名、说明
  bpm (必填)  : 基础速度 ♩
  gap         : 同键两次起音的最小抬键间隔 tick（默认 30）
  tempo_changes: [[小节n, 新bpm], ...] —— 在该小节起点插入 *bpm 变速记号（n 为转录里的 n）
  cross_ties  : true 时启用跨小节延音合并（按音高支持单音/和弦/低音）
  no_tie_before: [n, ...] —— 在这些小节不做跨小节延音合并（用于人为跳段拼接处，防止跨缝误合并）
  trim_to     : 只取 n <= trim_to 的小节
  unit12      : true 时时值单位为 1/12 拍（三连音谱，一小节 48 单位；默认十六分单位，一小节 16）
  arp         : 琶音列表！只有这里明确列出的和弦才滚奏：
                [(n, 'up'|'low', pos), ...]（精确到和弦起始 pos），或 [(n, 'staff'), ...]（该小节该声部所有和弦都滚奏）。
                n 一律是转录 JSON 里的小节号 n！
  arp_ms      : 琶音每个音之间的间隔毫秒数（默认 50ms，按当前小节 bpm 折算 tick）
  patch       : [[n, 'up'|'low', 数组下标, 新八度], ...] —— 人工复核后修正八度的补丁
  triplets    : [[n, 'up'|'low', 起始pos, 占多少个16分单位, 音数], ...] —— 三连音 tick 级精确等分
"""
import json
import os
import sys

SEMI = {1: 0, 2: 2, 3: 4, 4: 5, 5: 7, 6: 9, 7: 11}
MIDI2KEY = {48: 'Z', 50: 'X', 52: 'C', 53: 'V', 55: 'B', 57: 'N', 59: 'M',
            60: 'A', 62: 'S', 64: 'D', 65: 'F', 67: 'G', 69: 'H', 71: 'J',
            72: 'Q', 74: 'W', 76: 'E', 77: 'R', 79: 'T', 81: 'Y', 83: 'U'}
TPQ = 480
SIX = TPQ // 4

CONFIG = {
    # 示例：
    # '示例曲': {
    #     'src': r'.../简谱转录_合并.json', 'out': r'.../示例曲.json',
    #     'name': '示例曲', 'author': '简谱转录', 'bpm': 100, 'gap': 30,
    #     'cross_ties': True, 'arp': [(4, 'low', 8)], 'arp_ms': 50, 'patch': [],
    # },
}

if sys.platform == 'win32':
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass


def midi(deg, octv):
    return 60 + 12 * int(octv) + SEMI[int(deg)]


def merge_cross_ties(notes, measures, starts, no_tie_before=None):
    """跨小节延音合并（按音高逐个合并，支持单音 / 和弦 / 低音声部）。

    小节开头 pos=0 的灰色音（记录在小节 gray 中），若上一小节末尾有同音高的音刚好持续到本小节起点，
    则把上一小节末音延长，并去掉本小节重复的起音；若本小节该声部整小节休止但 gray 有记录，也按时值延长。
    no_tie_before 列出的小节号跳过合并（人工跳段拼接处）。
    """
    skip_n = set(int(x) for x in (no_tie_before or []))

    def midi_of(e):
        ds = e[0] if isinstance(e[0], list) else [e[0]]
        octs = e[1] if isinstance(e[1], list) else [e[1]] * len(ds)
        return [midi(d, o) for d, o in zip(ds, octs) if str(d) != '0']

    merged = 0
    for i in range(1, len(measures)):
        cur, prv = measures[i], measures[i - 1]
        cur_n = int(cur['n'])
        if cur_n in skip_n:
            continue
        gr = cur.get('gray') or []
        if not gr:
            continue
        prv_n = int(prv['n'])
        cur_start = starts[cur_n]
        for g in gr:
            if len(g) >= 4 and int(g[3]) != 0:
                continue                      # 只看小节开头 pos=0 的灰音
            gkeys = midi_of(g)
            if not gkeys:
                continue
            for staff in ('up', 'low'):
                cur_seqs = cur.get(staff) or []
                all_rest = all(str(e[0]) == '0' for e in cur_seqs)
                cur_notes = [nt for nt in notes if nt['m'] == cur_n and nt['staff'] == staff
                             and nt['t'] == cur_start and nt['k'] in gkeys and nt['d'] > 0]
                if not cur_notes and not all_rest:
                    continue
                for k in gkeys:
                    prev_last = [nt for nt in notes if nt['m'] == prv_n and nt['staff'] == staff
                                 and nt['k'] == k and nt['d'] > 0 and nt['t'] + nt['d'] == cur_start]
                    if not prev_last:
                        continue
                    p = prev_last[-1]
                    c = next((nt for nt in cur_notes if nt['k'] == k and nt['d'] > 0), None)
                    if c is not None:
                        p['d'] += c['d']
                        c['d'] = 0
                        merged += 1
                    elif all_rest:
                        p['d'] += int(g[2]) * SIX
                        merged += 1
    notes[:] = [nt for nt in notes if nt['d'] > 0]
    return merged


def apply_even_triplets(notes, starts, specs):
    """把 16 分整数网格上近似的三连音改成 tick 级精确等分。
    specs: [(小节n, 声部, 起始pos, 跨多少个16分单位, 音数)]，如 (115,'up',4,4,3) → 4 个 16 分单位内 3 个音等分。"""
    done = 0
    for mno, staff, pos0, span, cnt in (specs or []):
        s = starts[int(mno)] + int(pos0) * SIX
        e = s + int(span) * SIX
        grp = sorted([nt for nt in notes if nt['m'] == int(mno) and nt['staff'] == staff
                      and s <= nt['t'] < e], key=lambda x: x['t'])
        if len(grp) != int(cnt) or (int(span) * SIX) % int(cnt):
            print(f'  ! 三连音未等分: m{mno} {staff} pos{pos0} 期望 {cnt} 个音，找到 {len(grp)} 个')
            continue
        each = (int(span) * SIX) // int(cnt)
        for i, nt in enumerate(grp):
            nt['t'] = s + i * each
            nt['d'] = each
        done += 1
    return done


def apply_patch(measures, patch):
    """patch: (小节n, 声部, 序号, 新八度)，直接改数组里的八度。"""
    if not patch:
        return 0
    by = {int(m['n']): m for m in measures}
    n = 0
    for mno, staff, idx, octv in patch:
        seq = by[int(mno)][staff]
        if idx < len(seq) and seq[idx][1] != octv:
            seq[idx][1] = octv
            n += 1
    return n


def build_notes(measures, arp=None, arp_ms=50, bpm=120, tempo_changes=None):
    """arp: [(小节n, 声部, 起始pos), ...] —— 明确列出的“带波浪线竖排和弦”才滚奏。
    每个音之间错开 arp_ms 毫秒（按该小节当时的速度换算 tick），并从低到高拨奏。
    默认不滚奏：普通柱式和弦必须同时按下。"""
    arp_any, arp_set = set(), set()
    for a in (arp or []):
        if len(a) == 2:
            arp_any.add((int(a[0]), str(a[1])))
        else:
            arp_set.add((int(a[0]), str(a[1]), int(a[2])))

    def bpm_at(n):
        v = bpm
        for st, tb in sorted(tempo_changes or []):
            if n >= st:
                v = tb
        return v

    notes, starts, t = [], {}, 0
    for m in measures:
        n = int(m['n'])
        starts[n] = t
        up, low = m.get('up') or [], m.get('low') or []

        def _span(seq):
            if seq and all(len(e) >= 4 for e in seq):
                return max(int(e[3]) + int(e[2]) for e in seq)
            return sum(int(e[2]) for e in seq)

        span = max(_span(up), _span(low))
        step = max(4, int(round(arp_ms * bpm_at(n) / 60000.0 * TPQ)))
        for staff, seq in (('up', up), ('low', low)):
            cur = t
            for e in seq:
                deg, octv, d = e[0], e[1], int(e[2])
                if len(e) >= 4:
                    cur = t + int(e[3]) * SIX
                if str(deg) != '0':
                    ds = deg if isinstance(deg, list) else [deg]
                    octs = octv if isinstance(octv, list) else [octv] * len(ds)
                    if len(octs) != len(ds):
                        raise ValueError(f'第 {n} 小节和弦 {deg} 与八度列表长度不符')
                    roll = isinstance(deg, list) and (
                        (n, staff) in arp_any or (n, staff, (cur - t) // SIX) in arp_set)
                    pairs = []
                    for dd, oo in zip(ds, octs):
                        k = midi(dd, oo)
                        if k not in MIDI2KEY:
                            raise ValueError(f'第 {n} 小节音高 MIDI {k} 超出 C3-B5 琴域（音级 {dd} 八度 {oo}）')
                        pairs.append(k)
                    if roll:
                        pairs.sort()          # 琶音一律从低到高依次拨响
                    for i, k in enumerate(pairs):
                        off = i * step if roll else 0
                        notes.append({'t': cur + off, 'd': d * SIX - off, 'k': k,
                                      'm': n, 'staff': staff})
                cur += d * SIX
        t += span * SIX
    return notes, starts, t


def to_midi_json(notes, name, author, bpm, gap, desc, tempo_changes=None, starts=None):
    """序列化为 BetterGI type:midi 曲谱 JSON 字符串（与项目里实测可用的格式一致）。"""
    byk = {}
    for nt in notes:
        byk.setdefault(nt['k'], []).append(nt)
    for arr in byk.values():
        arr.sort(key=lambda x: x['t'])
        for i in range(len(arr) - 1):
            end = arr[i]['t'] + arr[i]['d']
            if arr[i + 1]['t'] - end < gap:
                arr[i]['d'] = max(SIX // 2, arr[i + 1]['t'] - arr[i]['t'] - gap)

    evs = []
    for nt in notes:
        if nt['d'] <= 0:
            continue
        evs.append((nt['t'], 'D', nt['k']))
        evs.append((nt['t'] + nt['d'], 'U', nt['k']))
    evs.sort(key=lambda e: (e[0], 0 if e[1] == 'U' else 1))

    groups = []
    for t, typ, k in evs:
        if groups and groups[-1][0] == t and groups[-1][1] == typ:
            groups[-1][2].append(k)
        else:
            groups.append([t, typ, [k]])

    tc_points = []
    if tempo_changes and starts:
        for mno, new_bpm in tempo_changes:
            if int(mno) in starts:
                tc_points.append((starts[int(mno)], new_bpm))
        tc_points.sort()

    out, prev = [], 0
    tc_idx = 0
    for t, typ, ks in groups:
        while tc_idx < len(tc_points) and t >= tc_points[tc_idx][0]:
            out.append(f'*{tc_points[tc_idx][1]}|')
            tc_idx += 1
        letters = ''.join(sorted({MIDI2KEY[k] for k in ks}))
        out.append(f'{typ}{letters}{t - prev}|')
        prev = t
        if typ == 'U':
            out.append('U@0|')
    return json.dumps({'name': name, 'author': author, 'instrument': '风物之诗琴',
                       'type': 'midi', 'bpm': bpm, 'ticks': TPQ,
                       'time_signature': '4/4', 'description': desc,
                       'notes': ''.join(out)}, ensure_ascii=False, indent=2)


def merge_key_overlaps(notes, min_sep=0):
    """同一物理键在时间上交叠（或间隔小于 min_sep tick）的多个音符合并为一个连续按住区间，
    既防止内声部/伴奏短音的 U 事件把同键长旋律音提前松开，又保证每两次击键间至少有 min_sep 的
    真实抬键间隙（避免 to_midi_json 最小时长下限把前一个音延长到后一次 D 之后造成连按）。
    返回 (新音符列表, 合并掉的额外音符数)。"""
    byk = {}
    for nt in notes:
        byk.setdefault(nt['k'], []).append(nt)
    out = []
    for k, arr in byk.items():
        arr = sorted([dict(nt) for nt in arr if nt['d'] > 0], key=lambda x: (x['t'], -x['d']))
        cur = None
        for nt in arr:
            if cur is None:
                cur = dict(nt)
            elif nt['t'] < cur['t'] + cur['d'] + min_sep:
                new_end = max(cur['t'] + cur['d'], nt['t'] + nt['d'])
                cur['d'] = new_end - cur['t']
            else:
                out.append(cur)
                cur = dict(nt)
        if cur is not None:
            out.append(cur)
    out.sort(key=lambda x: (x['t'], x['k']))
    return out, len(notes) - len(out)


def compute_duration_seconds(starts, total_ticks, bpm, tempo_changes=None, measures=None):
    """考虑变速后的真实总秒数（按每个速度段覆盖的 tick 数计算）。"""
    # 变速点：(tick位置, 新bpm)。初始 bpm 从开头到第一个变速点
    tps = sorted([(starts[int(mno)], tb) for mno, tb in (tempo_changes or []) if int(mno) in starts])
    points = [(0, bpm)] + tps
    # 合并同位置变速（后一个生效）
    merged = []
    for pos, b in sorted(points, key=lambda x: x[0]):
        if merged and merged[-1][0] == pos:
            merged[-1] = (pos, b)
        else:
            merged.append((pos, b))
    sec = 0.0
    for i, (pos, b) in enumerate(merged):
        end = merged[i + 1][0] if i + 1 < len(merged) else total_ticks
        if end > pos:
            sec += (end - pos) / TPQ * 60.0 / b
    return sec


def dedupe_close(notes, ticks=24):
    """同一键在 ticks 内重复触发时只保留先按下的（合并延长其音尾），
    避免琶音滚奏的低音与旋律同音相撞（游戏会吞音）。"""
    by = {}
    for nt in notes:
        by.setdefault(nt['k'], []).append(nt)
    out, dropped = [], 0
    for k, arr in by.items():
        arr.sort(key=lambda x: x['t'])
        keep = []
        for nt in arr:
            if keep and nt['t'] - keep[-1]['t'] < ticks:
                keep[-1]['d'] = max(keep[-1]['d'], nt['t'] + nt['d'] - keep[-1]['t'])
                dropped += 1
            else:
                keep.append(nt)
        out += keep
    out.sort(key=lambda x: (x['t'], x['k']))
    return out, dropped


def build_one(cfg):
    global SIX
    src, out = cfg['src'], cfg['out']
    data = json.load(open(src, encoding='utf-8'))
    u12 = cfg.get('unit12') or data.get('unit') == 12 or (
        data['measures'] and data['measures'][0].get('unit') == 12)
    SIX = TPQ // 12 if u12 else TPQ // 4

    measures = sorted(data['measures'], key=lambda m: int(m['n']))
    if cfg.get('trim_to'):
        measures = [m for m in measures if int(m['n']) <= int(cfg['trim_to'])]
    if cfg.get('drop'):
        drop_set = set(int(x) for x in cfg['drop'])
        measures = [m for m in measures if int(m['n']) not in drop_set]

    patch = cfg.get('patch', [])
    fixed = apply_patch(measures, patch)
    bpm = cfg['bpm']
    tempo_changes = cfg.get('tempo_changes')
    arp = cfg.get('arp')
    arp_ms = cfg.get('arp_ms', 50)

    notes, starts, total = build_notes(measures, arp=arp, arp_ms=arp_ms,
                                       bpm=bpm, tempo_changes=tempo_changes)
    tri = apply_even_triplets(notes, starts, cfg.get('triplets'))
    tied = merge_cross_ties(notes, measures, starts,
                            cfg.get('no_tie_before')) if cfg.get('cross_ties') else 0
    notes, dropped = dedupe_close(notes)
    notes, ovl = merge_key_overlaps(notes)
    sec = compute_duration_seconds(starts, total, bpm, tempo_changes, measures)

    desc = cfg.get('desc', f'按简谱逐小节重建（♩={bpm}），旋律/伴奏分声部，同键留抬键间隙')
    js = to_midi_json(notes, cfg['name'], cfg.get('author', '简谱转录'), bpm,
                      cfg.get('gap', 30), desc, tempo_changes, starts)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    open(out, 'w', encoding='utf-8').write(js)

    print(f"{cfg.get('key_label', cfg['name'])}: 小节 {len(measures)} | 音符 {len(notes)} | "
          f"修正 {fixed} | 跨小节延音 {tied} | 三连音等分 {tri} | 同键去重 {dropped} | 同键重叠并音 {ovl}")
    print(f'  总时长 {sec:.2f}s（{int(sec // 60)}分{sec % 60:.1f}秒） | 输出 {out}（{os.path.getsize(out) // 1024} KB）')
    return out


def load_external_config(path, key=None):
    cfg_dir = os.path.dirname(os.path.abspath(path))
    raw = json.load(open(path, encoding='utf-8'))
    if 'src' in raw:          # 单个配置对象
        items = [(key or raw.get('name') or 'song', raw)]
    else:
        items = list(raw.items())
        if key:
            items = [(k, v) for k, v in items if k == key]
            if not items:
                raise SystemExit(f'配置 {path} 中找不到 key={key}')

    out_items = []
    for k, v in items:
        c = dict(v)
        for f in ('src', 'out'):
            if f in c and not os.path.isabs(c[f]):
                c[f] = os.path.normpath(os.path.join(cfg_dir, c[f]))
        c.setdefault('name', k)
        c['key_label'] = k
        out_items.append(c)
    return out_items


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('key_pos', nargs='?', default=None, help='内置 CONFIG 的 key')
    ap.add_argument('--config', help='外部 JSON 配置路径（单对象或 {key:cfg} 字典）')
    ap.add_argument('--key', help='--config 为字典时指定构建哪一个 key（不填则全部构建）')
    args = ap.parse_args()

    if args.config:
        for c in load_external_config(args.config, args.key):
            build_one(c)
    else:
        k = args.key_pos or (next(iter(CONFIG)) if CONFIG else None)
        if not k or k not in CONFIG:
            raise SystemExit('请用 --config 指定配置文件，或提供有效的内置 CONFIG key')
        build_one(dict(CONFIG[k], key_label=k))
