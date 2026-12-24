#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把 BetterGI 的 type:midi 曲谱渲染成 WAV 试听（正弦叠加，模拟琴声）。

用法： python tools/render_json.py <曲谱.json> <输出.wav> [起始秒] [时长秒]
"""
import json, sys, wave
import numpy as np

MIDI = {'Z':48,'X':50,'C':52,'V':53,'B':55,'N':57,'M':59,'A':60,'S':62,'D':64,
        'F':65,'G':67,'H':69,'J':71,'Q':72,'W':74,'E':76,'R':77,'T':79,'Y':81,'U':83}
SR = 22050


def events(path):
    j = json.load(open(path, encoding='utf-8'))
    bpm, tpq = j['bpm'], j['ticks']
    cur, out = 0.0, []
    for raw in j['notes'].split('|'):
        if not raw:
            continue
        if raw[0] == '*':
            bpm = float(raw[1:]); continue
        i = 1
        while i < len(raw) and (raw[i].isalpha() or raw[i] == '@'):
            i += 1
        st, keys, d = raw[0], raw[1:i], int(raw[i:])
        cur += d * 60000.0 / (bpm * tpq)
        if keys != '@':
            for k in keys:
                out.append((cur / 1000.0, st, k))
    return out


def render(path, dst, t0=0.0, dur=None):
    ev = events(path)
    end = max(t for t, _, _ in ev)
    dur = dur or (end - t0 + 1.5)
    n = int(dur * SR) + 1
    buf = np.zeros(n, dtype=np.float32)
    onsets, ups = {}, {}
    for t, typ, k in ev:
        if typ == 'D':
            onsets.setdefault(k, []).append(t)
        else:
            ups.setdefault(k, []).append(t)
    for k, ts in onsets.items():
        f = 440 * 2 ** ((MIDI[k] - 69) / 12)
        ul = sorted(ups.get(k, []))
        for i, t in enumerate(ts):
            st = t - t0
            if st < -0.5 or st > dur:
                continue
            e = next((u for u in ul if u > t), t + 0.6)
            ln = min(max(e - t, 0.08), 4.0) + 0.30
            m = int(ln * SR)
            if m <= 0:
                continue
            a = np.arange(m) / SR
            env = np.exp(-a / 0.42)
            k2 = min(int(0.004 * SR), m)
            env[:k2] *= np.linspace(0, 1, k2)
            w = (np.sin(2 * np.pi * f * a) + 0.33 * np.sin(4 * np.pi * f * a)
                 + 0.14 * np.sin(6 * np.pi * f * a)) * env
            s = int(st * SR)
            b = max(0, -s); s = max(0, s)
            e2 = min(n, s + m - b)
            if e2 > s:
                buf[s:e2] += w[b:b + e2 - s] * 0.5
    peak = float(np.abs(buf).max()) or 1.0
    pcm = (buf / peak * 0.88 * 32767).astype('<i2')
    with wave.open(dst, 'wb') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    print(f'{dst}  {dur:.1f}s  {len(onsets)} 个键位')


if __name__ == '__main__':
    a = sys.argv[1:]
    render(a[0], a[1], float(a[2]) if len(a) > 2 else 0.0,
           float(a[3]) if len(a) > 3 else None)
