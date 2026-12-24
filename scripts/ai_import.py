#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""校验并汇总 AI 返回的简谱转录 JSON。

用法：
    python tools/ai_import.py  <json目录或文件...>

规则：
  - 每小节 4 拍 = 16 个十六分，up / low 各自必须等于 16
  - 音级 1-7 映射到 C 大调；八度 0=中音(C4)，-1=低八度，+1=高八度
  - 风物之诗琴音域 C3(48)–B5(83)，超出的音会被游戏折八度，需要单独提示
"""
import json, sys, os, glob

if sys.platform == 'win32':
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

SEMI = {1: 0, 2: 2, 3: 4, 4: 5, 5: 7, 6: 9, 7: 11}
KEYNAME = {0: 'C', 2: 'D', 4: 'E', 5: 'F', 7: 'G', 9: 'A', 11: 'B'}
LOW, HIGH = 48, 83


def load(fp):
    txt = open(fp, encoding='utf-8-sig').read().strip()
    if txt.startswith('```'):
        txt = txt.split('```')[1]
        if txt.lstrip().startswith('json'):
            txt = txt.lstrip()[4:]
    i, j = txt.find('{'), txt.rfind('}')
    return json.loads(txt[i:j + 1])


def midi(deg, octv):
    try:
        d = int(str(deg).replace('.', '').replace('-', '').replace('+', ''))
    except Exception:
        return None
    if d == 0:
        return None
    if d not in SEMI:
        return None
    return 60 + 12 * int(octv) + SEMI[d]


def check_measure(m):
    errs, warns = [], []
    n = m.get('n')
    meter = (m.get('meter') or '4/4').replace(' ', '')
    need = {'4/4': 16, '2/4': 8, '3/4': 12, '6/8': 12}.get(meter)
    if need is None:
        warns.append(f'未知拍号 {meter}，按 16 校验')
        need = 16
    unit12 = (m.get('unit') == 12 or m.get('unit') == '12')
    if unit12:
        need *= 3   # 1/12 拍为单位：每小节 48
    for staff in ('up', 'low'):
        seq = m.get(staff) or []
        if seq and all(len(e) >= 4 for e in seq):
            # 有 pos 时，小节长度 = max(pos+时值)，这样允许两条 pos 相同的记录
            total = max(int(e[3]) + int(e[2]) for e in seq)
        else:
            total = sum(int(e[2]) for e in seq)
        if total != need:
            errs.append(f'{staff} 合计 {total}（{meter} 应为 {need}）')
        # pos 校验：允许「同一 pos 的两条记录」（伴奏两个声部同时按下、时值不同）
        has_pos = any(len(e) >= 4 for e in seq)
        if has_pos:
            run = 0
            last_pos = -1
            for e in seq:
                if len(e) < 4:
                    errs.append(f'{staff} 部分音缺 pos')
                    break
                pos = int(e[3])
                if pos != run and pos != last_pos:
                    errs.append(f'{staff} pos 不连续：音 {e[0]} 标 {pos}，应为 {run}')
                    break
                last_pos = pos
                run = max(run, pos + int(e[2]))
            else:
                if run != need:
                    errs.append(f'{staff} pos+时值 收在 {run}（{meter} 应为 {need}）')
        # 拉平检测：整小节全等值且音数不是 4/8/16（含休止，避免误报）
        durs = [int(e[2]) for e in seq]
        if len(durs) >= 5 and len(set(durs)) == 1 and len(durs) not in (8, 16):
            warns.append(f'{staff} {len(durs)} 个音时值全等于 {durs[0]}，疑似拉平')
        for e in seq:
            deg, octv, t = e[0], e[1], e[2]
            if int(t) <= 0:
                errs.append(f'{staff} 有时值为 0 的音 {e}')
            allowed = set(range(1, 49)) if unit12 else (1, 2, 3, 4, 6, 8, 10, 12, 16)
            if int(t) not in allowed:
                warns.append(f'{staff} 非常规时值 {t}（音 {deg}）')
            ds = deg if isinstance(deg, list) else [deg]
            octs = octv if isinstance(octv, list) else [octv] * len(ds)
            if len(octs) != len(ds):
                errs.append(f'{staff} 和弦 {deg} 与八度列表长度不符')
                continue
            seen = set()
            for d, oo in zip(ds, octs):
                if str(d) == '0':
                    continue
                mm = midi(d, oo)
                if mm is None:
                    errs.append(f'{staff} 音级非法 {d}')
                    continue
                if not (LOW <= mm <= HIGH):
                    warns.append(f'{staff} {d}(八度{oo}) 超出琴域 → MIDI {mm}')
                if mm in seen:
                    warns.append(f'{staff} 和弦内重复同音 MIDI {mm}')
                seen.add(mm)
    # 歌词字数 vs 旋律音数（一字一音，明显不符说明漏读；过滤休止符）
    lyric = (m.get('lyric') or '').replace(' ', '')
    if lyric:
        up_seq = m.get('up') or []
        cnt = len([e for e in up_seq if str(e[0]) != '0'])
        if abs(len(lyric) - cnt) >= 3:
            warns.append(f'歌词 {len(lyric)} 字 / 旋律 {cnt} 音，差距偏大')
    return n, errs, warns


def main(paths):
    files = []
    for p in paths:
        if os.path.isdir(p):
            files += sorted(glob.glob(os.path.join(p, '*.json')))
        else:
            files.append(p)
    if not files:
        print('没有找到 JSON 文件')
        return

    # 跳过上一次的合并结果，否则旧数据会覆盖新转录
    files = [f for f in files if os.path.basename(f) != '简谱转录_合并.json']
    if not files:
        print('只剩合并文件，没有单张转录')
        return

    allm, bad = {}, []
    for fp in files:
        try:
            data = load(fp)
        except Exception as e:
            print(f'[跳过] {os.path.basename(fp)} 解析失败: {e}')
            continue
        funit = data.get('unit', data.get('time_unit'))
        for m in data.get('measures', []):
            if funit == 12 and 'unit' not in m:
                m['unit'] = 12
            allm[int(m.get('n'))] = m

    print(f'共读入 {len(allm)} 个小节，覆盖 {min(allm)}–{max(allm)}' if allm else '无小节')
    missing = [i for i in range(min(allm), max(allm) + 1) if i not in allm] if allm else []
    if missing:
        print('缺小节:', missing)

    for n in sorted(allm):
        m = allm[n]
        _, errs, warns = check_measure(m)
        if errs:
            bad.append(n)
            print(f'✗ 第 {n} 小节: ' + '; '.join(errs))
        if warns:
            print(f'! 第 {n} 小节: ' + '; '.join(warns))
        if m.get('uncertain'):
            print(f'? 第 {n} 小节 待确认: ' + ' | '.join(map(str, m['uncertain'])))

    out = os.path.join(os.path.dirname(files[0]) or '.', '简谱转录_合并.json')
    json.dump({'measures': [allm[n] for n in sorted(allm)]}, open(out, 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    print(f'\n合格 {len(allm)-len(bad)} / {len(allm)}；不合格 {bad}')
    print('已合并写出:', out)


if __name__ == '__main__':
    main(sys.argv[1:] or ['.'])
