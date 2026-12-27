# -*- coding: utf-8 -*-
"""每首歌的结束动画主角（奔跑帧）解析与自定义。

- 预设：data/templates/end_anim_presets/<id>/（run_0..3.rgba + jump.rgba）
- 自动匹配：安达与岛村 → shimamura（岛村·校服）；《死別》/GUMI → gumi（绿发歌姬）；其他 → neutral（中性旅人）
- 自定义：歌曲目录下 end_anim/ 或玩家选择的透明底图片自动抠底成单帧奔跑素材
"""
import os, json, shutil, struct, collections
import numpy as np
from PIL import Image
from .paths import TPL_DIR

PRESET_ROOT = os.path.join(TPL_DIR, 'end_anim_presets')
FRAME_NAMES = ('run_0', 'run_1', 'run_2', 'run_3', 'jump')
DEFAULT_ORDER = ('shimamura', 'gumi', 'neutral')


def _info(pid, folder):
    name = pid; desc = ''
    ip = os.path.join(folder, 'info.json')
    if os.path.exists(ip):
        try:
            with open(ip, 'r', encoding='utf-8') as f:
                d = json.load(f)
            name = d.get('name', pid); desc = d.get('desc', '')
        except Exception:
            pass
    return {'id': pid, 'name': name, 'desc': desc, 'dir': folder}


def has_frames(folder):
    return bool(folder) and all(os.path.exists(os.path.join(folder, n + '.rgba')) for n in ('run_0', 'jump'))


def list_presets():
    out = []
    seen = set()
    for pid in DEFAULT_ORDER:
        folder = os.path.join(PRESET_ROOT, pid)
        if os.path.isdir(folder):
            out.append(_info(pid, folder)); seen.add(pid)
    if os.path.isdir(PRESET_ROOT):
        for pid in sorted(os.listdir(PRESET_ROOT)):
            if pid in seen: continue
            folder = os.path.join(PRESET_ROOT, pid)
            if os.path.isdir(folder):
                out.append(_info(pid, folder))
    # 兜底：旧的 end_anim 模板
    if not out:
        old = os.path.join(TPL_DIR, 'end_anim')
        if has_frames(old):
            out.append({'id': 'shimamura', 'name': '岛村 · 校服', 'desc': '原版奔跑模板', 'dir': old})
    return out


def preset_dir(pid):
    folder = os.path.join(PRESET_ROOT, pid)
    if has_frames(folder):
        return folder
    if pid == 'shimamura':
        old = os.path.join(TPL_DIR, 'end_anim')
        if has_frames(old):
            return old
    return ''


def auto_pick(meta):
    """按歌名/歌手/场景关键词自动选主角预设。"""
    m = meta or {}
    txt = ' '.join(str(m.get(k, '') or '') for k in ('title', 'artist', 'album', 'filename')).lower()
    # 日文/繁体统一简单包含
    if any(k in txt for k in ('君に会えた日', '安达', '安達', '岛村', '島村', 'adachi', 'shimamura', '安島')):
        return 'shimamura'
    if any(k in txt for k in ('死別', '死别', 'gumi', 'グミ', 'シャノン', 'shannon', 'megpoid')):
        return 'gumi'
    # 日系和风/暗色系也优先 GUMI 和风歌姬
    sc = (m.get('scene') or {})
    pre = str(sc.get('preset') or sc.get('name') or '').lower()
    if any(k in pre for k in ('dusk_sibetsu', '和风', '神社', '灯笼')):
        return 'gumi'
    return 'neutral'


def custom_dir(song_dir):
    return os.path.join(song_dir, 'end_anim')


def resolve_preset(meta, song_dir=None):
    """返回 (pid, folder, is_auto)。pid: shimamura/gumi/neutral/custom"""
    m = meta or {}
    sel = m.get('end_character') or 'auto'
    if sel == 'custom' and song_dir and has_frames(custom_dir(song_dir)):
        return 'custom', custom_dir(song_dir), False
    if sel not in ('auto', 'custom', ''):
        d = preset_dir(sel)
        if d:
            return sel, d, False
    pid = auto_pick(m)
    d = preset_dir(pid)
    if d:
        return pid, d, True
    # 最终兜底
    for pid in DEFAULT_ORDER:
        d = preset_dir(pid)
        if d:
            return pid, d, True
    return '', '', True


def display_name(meta, song_dir=None):
    pid, folder, is_auto = resolve_preset(meta, song_dir)
    if pid == 'custom':
        return '自定义（玩家上传）'
    info = _info(pid, folder) if folder else {'name': '无'}
    return info['name'] + ('（自动匹配）' if is_auto else '')


def _write_raw(im, raw_path):
    arr = np.asarray(im.convert('RGBA'), dtype=np.uint8)
    flip = np.flipud(arr)
    os.makedirs(os.path.dirname(raw_path), exist_ok=True)
    with open(raw_path, 'wb') as f:
        f.write(struct.pack('<ii', im.width, im.height))
        f.write(flip.tobytes())


def _remove_solid_bg(im, tol=36):
    """对不透明图片：从四边泛洪抠掉纯色背景（适合白底/纯色底立绘）。"""
    rgba = np.asarray(im.convert('RGBA')).copy()
    if rgba[:, :, 3].min() < 245:
        return Image.fromarray(rgba, 'RGBA')  # 本身已带透明通道
    rgb = rgba[:, :, :3].astype(np.int16)
    h, w = rgb.shape[:2]
    corners = np.array([rgb[0, 0], rgb[0, w - 1], rgb[h - 1, 0], rgb[h - 1, w - 1], rgb[0, w // 2], rgb[h - 1, w // 2]], dtype=np.int16)
    # 取出现最多的角落色作为背景色（最多3个样本相近）
    bg = np.median(corners, axis=0)
    dist = np.abs(rgb - bg[None, None, :]).sum(axis=2)
    near = dist <= tol * 3
    seen = np.zeros((h, w), dtype=bool)
    dq = collections.deque()
    for x in range(w):
        for y in (0, h - 1):
            if near[y, x] and not seen[y, x]:
                seen[y, x] = True; dq.append((y, x))
    for y in range(h):
        for x in (0, w - 1):
            if near[y, x] and not seen[y, x]:
                seen[y, x] = True; dq.append((y, x))
    while dq:
        y, x = dq.popleft()
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            ny, nx = y + dy, x + dx
            if 0 <= ny < h and 0 <= nx < w and near[ny, nx] and not seen[ny, nx]:
                seen[ny, nx] = True; dq.append((ny, nx))
    rgba[seen, 3] = 0
    return Image.fromarray(rgba, 'RGBA')


def install_custom_from_image(song_dir, img_path):
    """把玩家选择的一张人物图片转成 640×640 透明底奔跑帧（单帧复用，跑动由游戏内位移+起伏呈现）。"""
    if not img_path or not os.path.exists(img_path):
        raise RuntimeError('图片不存在')
    im = Image.open(img_path)
    im = _remove_solid_bg(im)
    arr = np.asarray(im)
    ys, xs = np.where(arr[:, :, 3] > 24)
    if len(xs) == 0:
        raise RuntimeError('图片里没有可识别的主体（透明图请确认角色不是全透明）')
    # 去掉可能残留在边缘的孤立像素：限制在主体主连通区附近由 bbox 处理
    box = (max(0, xs.min() - 2), max(0, ys.min() - 2), min(im.width, xs.max() + 3), min(im.height, ys.max() + 3))
    crop = im.crop(box)
    s = min(582.0 / crop.height, 548.0 / crop.width)
    nw = max(1, int(round(crop.width * s))); nh = max(1, int(round(crop.height * s)))
    crop = crop.resize((nw, nh), Image.LANCZOS)
    canvas = Image.new('RGBA', (640, 640), (0, 0, 0, 0))
    canvas.alpha_composite(crop, ((640 - nw) // 2, 622 - nh))
    ed = custom_dir(song_dir)
    if os.path.isdir(ed):
        shutil.rmtree(ed)
    os.makedirs(ed, exist_ok=True)
    for nm in FRAME_NAMES:
        _write_raw(canvas, os.path.join(ed, nm + '.rgba'))
        canvas.resize((320, 320), Image.LANCZOS).save(os.path.join(ed, nm + '.png'))
    canvas.resize((320, 320), Image.LANCZOS).convert('RGB').save(os.path.join(ed, 'preview.jpg'), quality=90)
    with open(os.path.join(ed, 'info.json'), 'w', encoding='utf-8') as f:
        json.dump({'id': 'custom', 'name': '自定义', 'desc': '玩家上传的主角形象（单帧奔跑）'}, f, ensure_ascii=False, indent=1)
    return ed


def clear_custom(song_dir):
    ed = custom_dir(song_dir)
    if os.path.isdir(ed):
        shutil.rmtree(ed)