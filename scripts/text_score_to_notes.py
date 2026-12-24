#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把 B 站专栏常见的「数字谱」文本（作者键位写法）解析成 BetterGI 曲谱 JSON（用于无图/快速预览）。

数字谱约定（部分作者）：
  每行 = 1 小节 = 4 拍，用 `/` 分隔拍（行末的 `/` 忽略）；一行通常 4 个拍格（偶有弱起 5 格）。
  每拍格内用空格分隔先后音；`-6` = 低八度 6，`+3` = 高八度 3（只作用于紧跟的数字）；
  `(1 3 5)` / `(-725+2)` = 同时按下的和弦；`6765` = 连续几个音；`[...]` = 长和弦。
  注意：文本谱的节奏多为拍内均分近似，且有些作者会省略纯延音小节，不与图片简谱逐小节对应。
  精确谱请优先用图片简谱 + AI 视觉转录 + build_score.py 流程。本脚本适合做交叉核对或初版。

用法：
  python text_score_to_notes.py --txt 原文.txt --bpm 82 --name 雨爱 --out 数字谱预览.json
      [--start-marker 数字：] [--sections 前奏,主歌] [--tempo 结尾:80]
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_score import to_midi_json, SIX, MIDI2KEY  # noqa: E402

SEMI = {1: 0, 2: 2, 3: 4, 4: 5, 5: 7, 6: 9, 7: 11}
BAR_TICKS = SIX * 16


def parse_token(tok):
    """把 '(‑725+2)' 或 '-6+3' 或 '6765' 拆成 [(音级, 八度), ...]"""
    tok = tok.strip('()[]').strip()
    out = []
    octv = 0
    for ch in tok:
        if ch in '-–—':
            octv = -1
        elif ch == '+':
            octv = 1
        elif ch.isdigit() and ch != '0':
            out.append((int(ch), octv))
            octv = 0
        elif ch == '0':
            octv = 0
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--txt', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--bpm', type=float, default=80)
    ap.add_argument('--name', default='数字谱转换')
    ap.add_argument('--author', default='数字谱文本转换')
    ap.add_argument('--gap', type=int, default=30)
    ap.add_argument('--start-marker', default='数字：',
                    help='从此行之后开始解析；传空字符串 "" 则全文解析')
    ap.add_argument('--sections', default='',
                    help='只取这些段（逗号分隔，如 前奏,主歌,副歌），不填全取')
    ap.add_argument('--tempo', default='', help='段落变速，如 "结尾:80"，在该段第一小节处插入 *80')
    args = ap.parse_args()

    txt = open(args.txt, encoding='utf-8-sig').read().splitlines()
    start = 0
    if args.start_marker:
        start = next((i for i, l in enumerate(txt) if l.strip() == args.start_marker), 0)

    want_secs = set(s for s in args.sections.split(',') if s) or None
    tempo_map = {}
    for kv in args.tempo.split(','):
        if ':' in kv:
            k, v = kv.split(':')
            tempo_map[k.strip()] = float(v)

    section, rows = None, []
    for l in txt[start:]:
        s = l.replace('\xa0', ' ').strip()
        if not s:
            continue
        if s.endswith('：') and '/' not in s:
            section = s[:-1]
            continue
        if '/' in s:
            if want_secs is None or section in want_secs or section is None:
                rows.append((section, s))

    notes = []
    t = 0
    for section, line in rows:
        segs = list(line.split('/'))
        if segs and not segs[-1].strip():
            segs = segs[:-1]
        if len(segs) == 5:       # 弱起行：首格弱起，其余 4 格一拍一小节（本工具只做简单跳过首格外处理）
            segs = segs[1:]
        if len(segs) != 4:
            print(f'!! 拍格数 {len(segs)} 的行跳过: {line!r}')
            continue

        for bi, seg in enumerate(segs):
            toks = [x for x in seg.split(' ') if x]
            beat_t = int(t + bi * (BAR_TICKS // 4))
            beat_d = BAR_TICKS // 4
            if not toks:
                continue
            if toks[0].strip().startswith('['):
                for deg, octv in parse_token(toks[0]):
                    notes.append({'t': beat_t, 'd': beat_d * 4, 'k': 60 + 12 * octv + SEMI[deg]})
                continue
            if toks[0].strip().startswith('(') and len(toks) > 1:
                chord_d = beat_d // 2
                for deg, octv in parse_token(toks[0]):
                    notes.append({'t': beat_t, 'd': chord_d, 'k': 60 + 12 * octv + SEMI[deg]})
                beat_t += chord_d
                beat_d -= chord_d
                toks = toks[1:]
            seq = []
            for tok in toks:
                ps = parse_token(tok)
                if not ps:
                    continue
                if tok.strip().startswith('('):
                    seq.append(ps)
                else:
                    for p in ps:
                        seq.append([p])
            span = max(30, beat_d // max(1, len(seq)))
            ut = beat_t
            for ps in seq:
                for deg, octv in ps:
                    notes.append({'t': ut, 'd': span, 'k': 60 + 12 * octv + SEMI[deg]})
                ut += span
        t += BAR_TICKS

    tc = []
    sec_done = set()
    for i, (section, _) in enumerate(rows):
        if section in tempo_map and section not in sec_done:
            sec_done.add(section)
            tc.append((i + 1, tempo_map[section]))

    notes = [n for n in notes if n['k'] in MIDI2KEY and n['d'] > 0]
    starts_map = {i + 1: i * BAR_TICKS for i in range(max(1, len(rows)))}
    js = to_midi_json(notes, args.name, args.author, args.bpm, args.gap,
                      '数字谱文本转换（拍内均分近似）', tc or None, starts_map)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    open(args.out, 'w', encoding='utf-8').write(js)
    print(f'解析小节 {len(rows)}，音符 {len(notes)}，输出 {args.out}')


if __name__ == '__main__':
    main()
