# -*- coding: utf-8 -*-
"""把 5 连拍角色动作序列图（纯品红底）抠成 曲工坊 结束动画预设帧。
输出到 data/templates/end_anim_presets/<id>/ ：run_0..3.png/.rgba、jump.png/.rgba、preview.jpg、info.json
"""
import os, sys, json, struct, shutil
import numpy as np
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PRESETS = os.path.join(ROOT, 'data', 'templates', 'end_anim_presets')
BASE = os.path.join(ROOT, 'data', 'templates', 'end_anim')


def write_raw(im, path):
    arr = np.asarray(im.convert('RGBA'), dtype=np.uint8)
    flip = np.flipud(arr)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(struct.pack('<ii', im.width, im.height))
        f.write(flip.tobytes())


def key_magenta(im):
    rgb = np.asarray(im.convert('RGB'), dtype=np.float32)
    R, G, B = rgb[:, :, 0], rgb[:, :, 1], rgb[:, :, 2]
    # 品红底：R、B 都高，G 低；alpha = 1 - (min(R,B)-G) 映射
    m = np.minimum(R, B) - G
    a = np.clip((150.0 - m) / 110.0, 0.0, 1.0)
    # 去溢色 / 反混合
    A = a[:, :, None]
    out = np.zeros_like(rgb)
    safe = np.maximum(A, 1e-3)
    bg = np.array([255.0, 16.0, 212.0], dtype=np.float32)[None, None, :]
    F = (rgb - (1.0 - A) * bg) / safe
    # 对低 alpha 混入一点真实的 G 防止边缘偏紫：R/B 限幅到 G+alpha*range
    F[:, :, 0] = np.minimum(F[:, :, 0], G + 80.0 + (1.0 - a) * 180.0)
    F[:, :, 2] = np.minimum(F[:, :, 2], G + 80.0 + (1.0 - a) * 180.0)
    out = np.clip(F, 0, 255)
    out[a < 0.06] = 0
    rgba = np.dstack([out, a * 255.0]).astype(np.uint8)
    return Image.fromarray(rgba, 'RGBA')


def build_preset(pid, sheet_path, name, desc):
    im = Image.open(sheet_path).convert('RGB')
    W, H = im.size
    keyed = key_magenta(im)
    n = 5
    cells = []
    for i in range(n):
        x0 = int(round(W * i / float(n))); x1 = int(round(W * (i + 1) / float(n)))
        cell = keyed.crop((x0, 0, x1, H))
        arr = np.asarray(cell)
        ys, xs = np.where(arr[:, :, 3] > 24)
        if len(xs) == 0:
            raise RuntimeError('empty frame %d' % i)
        bbox = (max(0, xs.min() - 2), max(0, ys.min() - 2), min(cell.width, xs.max() + 3), min(cell.height, ys.max() + 3))
        cells.append(cell.crop(bbox))
    mh = max(c.height for c in cells); mw = max(c.width for c in cells)
    s = min(582.0 / mh, 548.0 / mw)
    out_dir = os.path.join(PRESETS, pid)
    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    names = ['run_0', 'run_1', 'run_2', 'run_3', 'jump']
    small = []
    for c, nm in zip(cells, names):
        nw = max(1, int(round(c.width * s))); nh = max(1, int(round(c.height * s)))
        c2 = c.resize((nw, nh), Image.LANCZOS)
        canvas = Image.new('RGBA', (640, 640), (0, 0, 0, 0))
        canvas.alpha_composite(c2, ((640 - nw) // 2, 622 - nh))
        write_raw(canvas, os.path.join(out_dir, nm + '.rgba'))
        canvas.resize((320, 320), Image.LANCZOS).save(os.path.join(out_dir, nm + '.png'))
        small.append(canvas.resize((320, 320), Image.LANCZOS))
    # 预览条
    prev = Image.new('RGB', (1600, 400), (28, 34, 48))
    for i, s_im in enumerate(small):
        prev.paste(s_im, (i * 320, 40), s_im)
    prev.save(os.path.join(out_dir, 'preview.jpg'), quality=90)
    with open(os.path.join(out_dir, 'info.json'), 'w', encoding='utf-8') as f:
        json.dump({'id': pid, 'name': name, 'desc': desc}, f, ensure_ascii=False, indent=1)
    print('built', pid, 'cells=', [(c.width, c.height) for c in cells], 'preview=', os.path.join(out_dir, 'preview.jpg'))


def main():
    os.makedirs(PRESETS, exist_ok=True)
    # 岛村（原模板）
    shim = os.path.join(PRESETS, 'shimamura')
    if os.path.isdir(shim):
        shutil.rmtree(shim)
    os.makedirs(shim, exist_ok=True)
    for fn in os.listdir(BASE):
        if fn.endswith(('.rgba', '.png', '.jpg')):
            shutil.copy2(os.path.join(BASE, fn), os.path.join(shim, fn))
    with open(os.path.join(shim, 'info.json'), 'w', encoding='utf-8') as f:
        json.dump({'id': 'shimamura', 'name': '岛村 · 校服', 'desc': '《君に会えた日》/安达与岛村 原版风格奔跑帧'}, f, ensure_ascii=False, indent=1)
    tmp = os.path.join(os.environ.get('TEMP', '.'), 'endanim')
    gumi = os.path.join(tmp, 'gumi_sheet.png')
    neutral = os.path.join(tmp, 'neutral_sheet.png')
    if os.path.exists(gumi):
        build_preset('gumi', gumi, 'GUMI · 绿发歌姬', '《死別》主角：绿发双马尾和风歌姬，黑红短裙')
    if os.path.exists(neutral):
        build_preset('neutral', neutral, '中性旅人', '通用原创小旅人：深蓝短斗篷、黑白短发，不绑定任何作品')


if __name__ == '__main__':
    main()