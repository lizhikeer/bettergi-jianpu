#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""从 B 站专栏/动态（opus）或米游社文章抓取谱面原图与正文文本。

支持链接：
  B站：https://www.bilibili.com/opus/<id>  或  https://www.bilibili.com/read/cv<数字>  或纯数字 opus id / cv 号
  米游社：https://www.miyoushe.com/ys/article/<post_id>  或纯数字 post_id

特性：
  - B站优先直接抓 opus 网页里的 window.__INITIAL_STATE__（新版 opus 页内嵌完整段落与高清图 URL），
    避开 api.bilibili.com 常见的 -352 风控；失败再回退动态 API 与 read/cv 页面。
  - 米游社走 bbs-api.miyoushe.com/post/wapi/getPostFull，提取正文 HTML 里的文字/链接/图片与 image_list。
  - 自动下载图片，保存 原文.txt 与 raw.json；打印每张图片尺寸方便区分封面/横幅与正式简谱。

用法：
  python fetch_source.py "https://www.bilibili.com/opus/883093813513420919" --out ./sources/诀别书
  python fetch_source.py "https://www.miyoushe.com/ys/article/20505335" --out ./sources/鸟之诗 [--cookie "SESSDATA=..."]
"""
import argparse
import html
import json
import os
import re
import sys
import urllib.request

if sys.platform == 'win32':
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36')


def http_get(url, referer=None, cookie=None, timeout=30):
    headers = {'User-Agent': UA}
    if referer:
        headers['Referer'] = referer
    if cookie:
        headers['Cookie'] = cookie
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def extract_js_object(text, start_idx):
    """从 text[start_idx] 处的 '{' 开始做括号配对（考虑字符串转义）。"""
    depth = 0
    in_str = False
    esc = False
    for i in range(start_idx, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == '\\':
                esc = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == '{':
                depth += 1
            elif ch == '}':
                depth -= 1
                if depth == 0:
                    return text[start_idx:i + 1]
    raise ValueError('未找到配对的 JSON 结束括号')


def node_text(nodes):
    out = []
    for n in nodes or []:
        w = n.get('word') or {}
        s = w.get('words') or w.get('orig_text') or ''
        out.append(s)
    return ''.join(out)


def parse_bili_initial_state(html_text):
    key = 'window.__INITIAL_STATE__='
    if key not in html_text:
        return None
    i = html_text.index(key) + len(key)
    i = html_text.index('{', i)
    raw = extract_js_object(html_text, i)
    st = json.loads(raw)
    return st.get('detail')


def fetch_bili(target, out_dir, cookie=None):
    m = re.search(r'bilibili\.com/(?:opus/|read/cv)(\d+)', target)
    tid = m.group(1) if m else target.strip()
    detail = None

    # 1) 新版 opus HTML 内嵌 state
    try:
        page = http_get(f'https://www.bilibili.com/opus/{tid}',
                        referer='https://www.bilibili.com/', cookie=cookie).decode('utf-8', 'ignore')
        detail = parse_bili_initial_state(page)
    except Exception as e:
        print('opus HTML 获取异常:', e)

    # 2) 旧版专栏 read/cv 页面（cv 号直接用，或 opus 对应 cv）
    if not detail:
        try:
            page = http_get(f'https://www.bilibili.com/read/cv{tid}',
                            referer='https://www.bilibili.com/', cookie=cookie).decode('utf-8', 'ignore')
            detail = parse_bili_initial_state(page)
        except Exception as e:
            print('read/cv HTML 获取异常:', e)

    text_lines, pics, covers, title, author = [], [], [], '', ''

    if detail:
        basic = detail.get('basic') or {}
        title = basic.get('title') or ''
        for mod in detail.get('modules') or []:
            ma = mod.get('module_author') or {}
            if not author:
                author = (ma.get('author') or {}).get('name') or ma.get('name') or ''
            mt = mod.get('module_title') or {}
            if mt.get('text'):
                text_lines.append(mt['text'])
            top = (mod.get('module_top') or {}).get('display') or {}
            if top.get('album'):
                for im in top['album'].get('pics') or []:
                    covers.append(im.get('url'))
            mc = mod.get('module_content')
            if mc:
                for p in mc.get('paragraphs') or []:
                    if p.get('text'):
                        s = node_text(p['text'].get('nodes'))
                        text_lines.append(s)
                    if p.get('pic'):
                        for im in p['pic'].get('pics') or []:
                            u = (im.get('url') or '').replace('http://', 'https://')
                            if u:
                                pics.append((u, im.get('width'), im.get('height')))
    else:
        # 3) 动态详情 API（可能 -352，需要 --cookie 带 SESSDATA）
        try:
            raw = http_get(
                f'https://api.bilibili.com/x/polymer/web-dynamic/v1/opus/detail?id={tid}',
                referer='https://www.bilibili.com/', cookie=cookie)
            d = json.loads(raw.decode('utf-8'))
            if d.get('code') != 0:
                print(f'动态 API 返回 code={d.get("code")}（-352 为风控，建议加 --cookie "SESSDATA=..."）')
            else:
                item = d['data']['item']
                mods = item.get('modules') or {}
                if isinstance(mods, list):
                    major = next((m.get('module_dynamic', {}).get('major') for m in mods
                                  if m.get('module_dynamic')), None)
                    author = next((m.get('module_author', {}).get('name') for m in mods
                                   if m.get('module_author')), '')
                else:
                    major = (mods.get('module_dynamic') or {}).get('major')
                if major and major.get('opus'):
                    op = major['opus']
                    title = op.get('title') or ''
                    for p in op.get('paragraphs') or []:
                        if p.get('text'):
                            text_lines.append(node_text(p['text'].get('nodes')))
                        if p.get('pic'):
                            for im in p['pic'].get('pics') or []:
                                pics.append(((im.get('url') or '').replace('http://', 'https://'),
                                             im.get('width'), im.get('height')))
        except Exception as e:
            print('动态 API 异常:', e)

        # 4) 专栏 read API
        if not pics and not text_lines:
            try:
                raw = http_get(f'https://api.bilibili.com/x/article/view?id={tid}',
                               referer='https://www.bilibili.com/', cookie=cookie)
                d = json.loads(raw.decode('utf-8'))
                data = d.get('data') or {}
                title = data.get('title') or title
                content = data.get('content') or ''
                # content 是 HTML，提取文字与 img src
                txt = re.sub(r'<img[^>]+src="([^"]+)"[^>]*>', r'\n[IMG \1]\n', content)
                txt = html.unescape(re.sub(r'<[^>]+>', '', txt))
                text_lines = txt.split('\n')
                for u in re.findall(r'<img[^>]+src="([^"]+)"', content):
                    pics.append((u.replace('http://', 'https://'), None, None))
            except Exception as e:
                print('专栏 view API 异常:', e)

    if not pics and not any(l.strip() for l in text_lines):
        raise SystemExit('未能从 B 站抓到内容；可尝试加 --cookie "SESSDATA=你的cookie"，或手动另存图片/复制文本。')

    os.makedirs(out_dir, exist_ok=True)
    # 保存正文
    with open(os.path.join(out_dir, '原文.txt'), 'w', encoding='utf-8') as f:
        f.write(f'标题：{title}\n作者：{author}\n来源：https://www.bilibili.com/opus/{tid}\n\n')
        f.write('\n'.join(text_lines))
        if covers:
            f.write('\n\n封面/顶部相册图：\n' + '\n'.join(covers))

    save_pics(pics, out_dir, referer='https://www.bilibili.com/')
    print(f'标题：{title} ｜ 作者：{author} ｜ 正文段落数：{len(text_lines)} ｜ 正文图片：{len(pics)} 张')


def save_pics(pics, out_dir, referer=None):
    import hashlib
    seen_urls, seen_md5 = set(), set()
    idx = 0
    for u, w, h in pics:
        if u in seen_urls:
            continue
        seen_urls.add(u)
        try:
            data = http_get(u, referer=referer)
        except Exception as e:
            print(f'  下载失败 {u}: {e}')
            continue
        md5 = hashlib.md5(data).hexdigest()
        if md5 in seen_md5:
            print(f'  跳过重复内容图片（不同 CDN 地址同一图）: {u}')
            continue
        seen_md5.add(md5)
        idx += 1
        ext = os.path.splitext(u.split('?')[0])[1].lower()
        if ext not in ('.png', '.jpg', '.jpeg', '.webp'):
            ext = '.png'
        fn = f'下载图_{idx:02d}{ext}'
        try:
            fp = os.path.join(out_dir, fn)
            open(fp, 'wb').write(data)
            # 用 PIL 读真实尺寸
            try:
                from PIL import Image
                with Image.open(fp) as im2:
                    print(f'  {fn}: {im2.size[0]}x{im2.size[1]}  ({len(data) // 1024} KB)')
            except Exception:
                print(f'  {fn}: {len(data)} bytes')
        except Exception as e:
            print(f'  下载失败 {u}: {e}')


def fetch_mys(target, out_dir, cookie=None):
    m = re.search(r'/article/(\d+)', target)
    pid = m.group(1) if m else target.strip()
    raw = http_get(f'https://bbs-api.miyoushe.com/post/wapi/getPostFull?post_id={pid}',
                   referer='https://www.miyoushe.com/', cookie=cookie)
    d = json.loads(raw.decode('utf-8'))
    if d.get('retcode') != 0:
        raise SystemExit(f'米游社 API 返回错误: {d}')

    data = d['data']['post']
    post = data['post']
    title = post.get('subject') or ''
    user = (data.get('user') or {}).get('nickname') or ''
    content = post.get('content') or ''
    hrefs = re.findall(r'href="([^"]+)"', content)
    txt = re.sub(r'<img[^>]+src="([^"]+)"[^>]*>', r'\n[IMG \1]\n', content)
    txt = html.unescape(re.sub(r'<[^>]+>', '', txt))

    # 按正文中图片出现顺序排列图片列表（image_list 顺序一般一致，但正文顺序最准）
    content_urls = re.findall(r'<img[^>]+src="([^"]+)"', content)
    imgs_map = {im['url']: im for im in (data.get('image_list') or [])}
    ordered_urls = []
    for u in content_urls:
        if u not in ordered_urls:
            ordered_urls.append(u)
    for im in (data.get('image_list') or []):
        if im['url'] not in ordered_urls:
            ordered_urls.append(im['url'])

    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, '原文.txt'), 'w', encoding='utf-8') as f:
        f.write(f'标题：{title}\n作者：{user}\n来源：https://www.miyoushe.com/ys/article/{pid}\n\n')
        f.write(txt)
        if hrefs:
            f.write('\n\n相关链接（可能含 MIDI 下载）：\n' + '\n'.join(hrefs))
        for vod in (data.get('vod_list') or []):
            f.write(f"\n\n附演奏视频：时长 {vod.get('duration', 0) / 1000:.2f}s\n")
            for r in vod.get('resolutions') or []:
                f.write(f"  {r.get('label')}: {r.get('url')}\n")
    open(os.path.join(out_dir, 'raw.json'), 'w', encoding='utf-8').write(
        json.dumps(d, ensure_ascii=False, indent=2))

    print(f'标题：{title} ｜ 作者：{user} ｜ 图片 {len(ordered_urls)} 张')
    pics = []
    for u in ordered_urls:
        meta = imgs_map.get(u) or {}
        pics.append((u, meta.get('width'), meta.get('height')))
    save_pics(pics, out_dir, referer='https://www.miyoushe.com/')


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('target', help='B站 opus/read 链接或 id；米游社 article 链接或 post_id')
    ap.add_argument('--out', required=True, help='输出目录（存放 原文.txt 与下载的图片）')
    ap.add_argument('--cookie', default=None, help='可选 Cookie（如 SESSDATA=...，用于绕开 -352 风控）')
    args = ap.parse_args()

    t = args.target
    if 'miyoushe.com' in t or 'mihoyo.com' in t:
        fetch_mys(t, args.out, args.cookie)
    elif 'bilibili.com' in t or t.strip().isdigit():
        # 纯数字默认为 B 站；如果是米游社纯数字请传完整 URL
        fetch_bili(t, args.out, args.cookie)
    else:
        raise SystemExit('无法识别的链接；支持 bilibili.com/opus/...、bilibili.com/read/cv...、miyoushe.com/.../article/...')
