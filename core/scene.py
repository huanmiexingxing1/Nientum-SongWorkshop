# -*- coding: utf-8 -*-
"""场景：官方原版场景目录、内置/用户场景预设、素材库、自动风格匹配、搭建工具与预览"""
import os, json, hashlib, shutil, random
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from .paths import MAT_DIR, TPL_DIR, PRESET_DIR, SCENES_DIR

CATEGORY_NAMES = {
    'backgrounds': '大背景', 'terrains': '跑道 / 地形', 'bottoms': '底部物件',
    'tops': '顶部物件', 'floaters': '飘浮物 / 粒子', 'fx': '光效',
}

# 自由演奏实际可用的官方主题（按原版曲目实测 + Addressables 目录里发布过的 FFTheme 舞台 prefab 核对）：
# 原版自由演奏只有下面 9 个主题枚举有对应 FFTheme 舞台 prefab（ForestArthur / ForestSleepingbeauty /
# JapaneseNight / CircusB / Mythology / Universe / Hell / Grayscale / Story_* 属于剧情或已废弃枚举，
# 自由演奏加载会 KeyNotFoundException 黑屏，因此不列入可选清单）。
OFFICIAL_SCENES = [
    # (theme enum, 分组, 中文名, 英文/内部名, 简介)
    (0, '钟楼与幻想', '钟楼', 'Clocktower', '巨大钟楼与齿轮钟面，古典幻想氛围'),
    (11, '钟楼与幻想', '马戏团 A', 'CircusA', '彩灯马戏团帐篷，热闹欢快'),
    (1, '森林', '森林・绿野', 'ForestOz', '明亮森林与幸运过山车原版场景'),
    (2, '森林', '森林・灰姑娘', 'ForestCinderella', '童话森林，暖光与藤蔓'),
    (5, '和风', '和风・白昼', 'JapaneseDay', '白昼神社与樱花，明亮和风'),
    (7, '中世纪', '中世纪・下水道', 'MedievalSewer', '石砖拱廊下水道，潮湿幽暗'),
    (8, '中世纪', '中世纪・火', 'MedievalFire', '烈焰城堡，暖红熔岩光'),
    (9, '中世纪', '中世纪・冰', 'MedievalIce', '冰封城堡，冷蓝霜雪'),
    (13, '工业', '工厂', 'Factory', '机械工厂与传送带，工业节奏'),
]
OFFICIAL_FALLBACK_THEME = 1  # 森林・绿野（最稳妥的默认官方主题）
OFFICIAL_THEME_TID = {
    0: 'official_clocktower', 11: 'official_circus', 1: 'official_forest_oz', 2: 'official_forest_cinderella',
    5: 'official_japanese', 7: 'official_medieval_sewer', 8: 'official_medieval_fire', 9: 'official_medieval_ice',
    13: 'official_factory',
}
OFFICIAL_THEME_SRC = {
    0: 'FFThemeClockTower', 11: 'FFThemeCircus', 1: 'FFThemeForestOz', 2: 'FFThemeForestCinderella',
    5: 'FFThemeJapanese', 7: 'FFThemeMedievalSewer', 8: 'FFThemeMedievalFire', 9: 'FFThemeMedievalIce',
    13: 'FFThemeFactory',
}


def official_theme_materials(theme):
    """返回某官方主题在素材库里的全套官方素材：默认大背景、官方地形、滚动横条（top/bottom/floaters）。"""
    tid = OFFICIAL_THEME_TID.get(int(theme))
    if not tid:
        return {'bg': None, 'terrain': None, 'layers': []}
    es = entries()
    bg = next((e for e in es if e.get('category') == 'backgrounds' and e.get('id') == tid + '_bg'), None)
    terr = next((e for e in es if e.get('category') == 'terrains' and e.get('id') == tid), None)
    src_name = OFFICIAL_THEME_SRC.get(int(theme), '')
    layers = [e for e in es if e.get('category') in ('tops', 'bottoms', 'floaters') and e.get('official') and e.get('src') == 'official:' + src_name]
    if not layers:
        # 兜底：按 id 前缀识别
        layers = [e for e in es if e.get('category') in ('tops', 'bottoms', 'floaters') and str(e.get('id', '')).startswith(tid + '_') and e.get('kind') == 'parade']
    return {'bg': bg or {'id': tid + '_bg'}, 'terrain': terr or {'id': tid}, 'layers': layers,
            'bg_id': bg['id'] if bg else tid + '_bg', 'terrain_id': terr['id'] if terr else tid}


def official_by_theme(theme):
    try:
        ti = int(theme)
    except Exception:
        ti = OFFICIAL_FALLBACK_THEME
    for t in OFFICIAL_SCENES:
        if t[0] == ti:
            return {'mode': 'official', 'theme': t[0], 'name': t[2], 'name_en': t[3], 'group': t[1], 'desc': t[4]}
    # 旧曲库/旧分享包/界面传入的不存在主题：安全回退到森林・绿野，绝不把无效枚举写进游戏
    for t in OFFICIAL_SCENES:
        if t[0] == OFFICIAL_FALLBACK_THEME:
            return {'mode': 'official', 'theme': t[0], 'name': t[2], 'name_en': t[3], 'group': t[1], 'desc': t[4], 'fallback_from': ti}
    return None


# ---------------- 素材库 ----------------
def load_manifest():
    p = os.path.join(MAT_DIR, 'manifest.json')
    if os.path.exists(p):
        try:
            with open(p, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            pass
    return {'version': 1, 'entries': []}


def save_manifest(m):
    with open(os.path.join(MAT_DIR, 'manifest.json'), 'w', encoding='utf-8') as f:
        json.dump(m, f, ensure_ascii=False, indent=1)


def entries(category=None):
    es = load_manifest().get('entries', [])
    if category:
        es = [e for e in es if e.get('category') == category]
    return es


def material(entry_id):
    for e in entries():
        if e.get('id') == entry_id:
            return e
    return None


def material_path(entry_id):
    e = material(entry_id)
    if not e:
        p = os.path.join(MAT_DIR, entry_id + '.png')
        return p if os.path.exists(p) else ''
    p = os.path.join(MAT_DIR, e['file'])
    return p if os.path.exists(p) else ''


def terrain_dir(tid):
    return os.path.join(MAT_DIR, 'terrains', tid)


def _write_raw(im, raw_path):
    import struct
    arr = np.asarray(im.convert('RGBA'), dtype=np.uint8)
    flip = np.flipud(arr)
    os.makedirs(os.path.dirname(raw_path), exist_ok=True)
    with open(raw_path, 'wb') as f:
        f.write(struct.pack('<ii', im.width, im.height))
        f.write(flip.tobytes())


def _make_seamless_image(im, size=(1680, 945)):
    im = im.convert('RGB').resize((1920, 1080), Image.LANCZOS)
    A = np.asarray(im, dtype=np.float32)
    B = 240; W = 1680; H = int(round(W * 9.0 / 16.0)); y0 = (1080 - H) // 2
    N = A[y0:y0 + H, :W, :].copy()
    for i in range(B):
        x = W - B + i
        t = i / float(B - 1); ts = t * t * (3 - 2 * t)
        j = int(round((B - 1) * (1 - t)))
        N[:, x, :] = (1 - ts) * N[:, x, :] + ts * A[y0:y0 + H, j, :]
    return Image.fromarray(np.clip(N + 0.5, 0, 255).astype(np.uint8)).resize(size, Image.LANCZOS)


def import_material(category, src_path, name=None):
    """玩家往素材库添加图片。backgrounds 自动处理无缝；物件/粒子同时写 .rgba。"""
    cat = category
    base = os.path.basename(src_path)
    stem = os.path.splitext(base)[0]
    disp = name or stem
    mid = 'custom_' + hashlib.md5((cat + '|' + base + '|' + str(os.path.getsize(src_path))).encode('utf-8')).hexdigest()[:8]
    im = Image.open(src_path)
    if cat == 'backgrounds':
        dst = os.path.join(MAT_DIR, 'backgrounds', mid + '.png')
        _make_seamless_image(im.convert('RGB')).save(dst)
        Image.open(dst).resize((420, 236), Image.LANCZOS).save(os.path.splitext(dst)[0] + '_thumb.jpg', quality=86)
        entry = {'id': mid, 'category': cat, 'name': disp, 'file': 'backgrounds/%s.png' % mid, 'tags': '自定义', 'kind': 'bg', 'desc': '玩家导入的大背景', 'w': 1680, 'h': 945, 'custom': True}
    elif cat == 'terrains':
        raise ValueError('跑道/地形素材请使用内置预设；自定义地形包可在 scenes 目录扩展')
    else:
        im = im.convert('RGBA')
        bbox = im.split()[-1].getbbox()
        if bbox:
            im = im.crop(bbox)
        maxw, maxh = (512, 512) if cat == 'tops' else ((512, 400) if cat == 'bottoms' else (256, 256))
        sc = min(maxw / float(im.width), maxh / float(im.height), 1.0)
        if sc < 1.0:
            im = im.resize((max(1, int(im.width * sc)), max(1, int(im.height * sc))), Image.LANCZOS)
        canvas = Image.new('RGBA', (maxw, maxh), (0, 0, 0, 0))
        x = (maxw - im.width) // 2
        if cat == 'bottoms':
            y = maxh - im.height
        elif cat == 'tops':
            y = 0
        else:
            y = (maxh - im.height) // 2
        canvas.alpha_composite(im, (x, y))
        dst = os.path.join(MAT_DIR, cat, mid + '.png')
        canvas.save(dst)
        _write_raw(canvas, os.path.join(MAT_DIR, cat, mid + '.rgba'))
        # 缩略图
        th = canvas.copy(); th.thumbnail((112, 112), Image.LANCZOS)
        bg = Image.new('RGBA', (112, 112), (34, 38, 50, 255)); bg.alpha_composite(th, ((112 - th.width) // 2, (112 - th.height) // 2))
        bg.convert('RGB').save(os.path.join(MAT_DIR, cat, mid + '_thumb.jpg'), quality=84)
        kind = {'bottoms': 'sway', 'tops': 'sway', 'floaters': 'drift', 'fx': 'sparkle'}.get(cat, 'drift')
        entry = {'id': mid, 'category': cat, 'name': disp, 'file': '%s/%s.png' % (cat, mid), 'tags': '自定义', 'kind': kind,
                 'desc': '玩家导入素材', 'w': canvas.width, 'h': canvas.height, 'custom': True}
    m = load_manifest()
    m['entries'] = [e for e in m.get('entries', []) if e.get('id') != mid] + [entry]
    save_manifest(m)
    return entry


# ---------------- 场景预设 ----------------
def list_presets():
    out = []
    for d, builtin in ((PRESET_DIR, True), (SCENES_DIR, False)):
        if not os.path.isdir(d):
            continue
        for fn in sorted(os.listdir(d)):
            if not fn.endswith('.json'):
                continue
            try:
                with open(os.path.join(d, fn), 'r', encoding='utf-8') as f:
                    o = json.load(f)
                o.setdefault('id', os.path.splitext(fn)[0])
                o['builtin'] = builtin
                out.append(o)
            except Exception:
                pass
    return out


def get_preset(pid):
    for p in list_presets():
        if p.get('id') == pid:
            return p
    return None


def new_scene_id(name):
    return 'user_' + hashlib.md5((name + str(random.random())).encode('utf-8')).hexdigest()[:8]


def save_user_scene(scene):
    scene = dict(scene)
    scene['builtin'] = False
    if not scene.get('id'):
        scene['id'] = new_scene_id(scene.get('name', 'scene'))
    p = os.path.join(SCENES_DIR, scene['id'] + '.json')
    with open(p, 'w', encoding='utf-8') as f:
        json.dump(scene, f, ensure_ascii=False, indent=1)
    return scene


def _font(size, bold=False):
    for p in ([r'C:\Windows\Fonts\msyhbd.ttc'] if bold else []) + [r'C:\Windows\Fonts\msyh.ttc', r'C:\Windows\Fonts\YuGothB.ttc']:
        if os.path.isfile(p):
            try: return ImageFont.truetype(p, size)
            except Exception: pass
    return ImageFont.load_default()


def render_preview(scene, out_jpg, size=(960, 540)):
    """根据场景 JSON 合成一张近似预览图（非游戏实机，仅搭建时看构图）。"""
    W, H = size
    bgp = material_path(scene.get('background', ''))
    if bgp:
        bg = Image.open(bgp).convert('RGB').resize((W, H), Image.LANCZOS).convert('RGBA')
    else:
        bg = Image.new('RGBA', (W, H), (24, 30, 48, 255))
    img = bg.copy()
    layers = scene.get('layers', [])
    rnd = random.Random(1234)

    def _blit(dst, tile, x, y):
        x0 = max(0, x); y0 = max(0, y); x1 = min(W, x + tile.width); y1 = min(H, y + tile.height)
        if x1 <= x0 or y1 <= y0:
            return
        dst.alpha_composite(tile.crop((x0 - x, y0 - y, x1 - x, y1 - y)), (x0, y0))

    order_layers = sorted(layers, key=lambda l: (0 if l.get('layer') != 'front' else 1, l.get('order', 10)))
    for l in order_layers:
        kind = l.get('kind'); sid = l.get('sprite'); p = material_path(sid)
        if not p:
            continue
        try:
            sp = Image.open(p).convert('RGBA')
        except Exception:
            continue
        cnt = min(int(l.get('count', 6)), 10)
        front = l.get('layer') == 'front'
        col = l.get('color', '#ffffff').lstrip('#')
        try:
            cr, cg, cb = int(col[0:2], 16), int(col[2:4], 16), int(col[4:6], 16)
        except Exception:
            cr = cg = cb = 255
        if kind == 'parade':
            # 官方滚动横条：按 stripH（世界单位，屏幕高 10.8 单位）换算像素，镜像无缝平铺
            strip_h = float(l.get('stripH', 2.8) or 2.8)
            ppu = H / 10.8
            sh = max(4, int(round(strip_h * ppu)))
            sw = max(4, int(round(sh * sp.width / float(max(1, sp.height)))))
            ss = sp.resize((sw, sh), Image.LANCZOS)
            a = float(l.get('alphaMin', 1.0) or 1.0)
            if a < 0.999:
                ss.putalpha(ss.split()[-1].point(lambda v: int(v * a)))
            mir = ss.transpose(Image.FLIP_LEFT_RIGHT)
            piv = l.get('pivot', 'bottom')
            yw = float(l.get('y', 4.9 if piv == 'top' else (-4.6 if piv == 'bottom' else 0.0)))
            top_w = yw if piv == 'top' else ((yw + strip_h) if piv == 'bottom' else (yw + strip_h * 0.5))
            ytop = int(round((5.4 - top_w) / 10.8 * H))
            if sw < W:
                x = -sw // 2; i = 0
                while x < W:
                    _blit(img, ss if (i % 2 == 0) else mir, x, ytop)
                    x += sw; i += 1
            else:
                _blit(img, ss, (W - sw) // 2, ytop)
            continue
        if kind == 'ray':
            rr = sp.resize((int(W * 0.24), int(H * 0.95)), Image.LANCZOS)
            rr = rr.filter(ImageFilter.GaussianBlur(6))
            a = 0.55
            rr.putalpha(rr.split()[-1].point(lambda v: int(v * a)))
            for i in range(min(cnt, 4)):
                x = int(W * (0.12 + i * 0.22)); img.alpha_composite(rr, (x, -30))
            continue
        if kind in ('sparkle', 'glow'):
            scale = (l.get('scaleMax', 0.2) + l.get('scaleMin', 0.1)) * 0.5
            sw = max(8, int(110 * scale * 4))
            ss = sp.resize((sw, sw), Image.LANCZOS)
            a = 0.6 if kind == 'sparkle' else 0.42
            ss.putalpha(ss.split()[-1].point(lambda v: int(v * a)))
            for i in range(cnt):
                x = int(rnd.random() * (W - sw)); y = int(rnd.random() * (H - sw))
                img.alpha_composite(ss, (x, y))
            continue
        if kind == 'sway':
            if l.get('pivot') == 'top':
                sh = int(H * 0.34 * ((l.get('scaleMin', 0.5) + l.get('scaleMax', 0.7)) * 0.5 * 2))
            else:
                sh = int(H * 0.38 * ((l.get('scaleMin', 0.5) + l.get('scaleMax', 0.7)) * 0.5 * 2))
            sw = max(8, int(sh * sp.width / float(max(1, sp.height))))
            ss = sp.resize((sw, sh), Image.LANCZOS)
            for i in range(min(cnt, 8)):
                x = int((i + 0.5) * W / min(cnt, 8) - sw / 2 + rnd.randint(-14, 14))
                y = -sh // 4 if l.get('pivot') == 'top' else H - sh + int(sh * 0.12)
                if front:
                    ss2 = ss.copy(); ss2.putalpha(ss2.split()[-1].point(lambda v: int(v * 0.45)))
                    img.alpha_composite(ss2, (x, y))
                else:
                    img.alpha_composite(ss, (x, y))
            continue
        # drift / rise 粒子
        maxd = 96 if kind == 'drift' else 60
        ss = sp.copy(); ss.thumbnail((maxd, maxd), Image.LANCZOS)
        for i in range(cnt * 2):
            x = int(rnd.random() * (W - ss.width)); y = int(rnd.random() * (H - ss.height))
            tmp = ss.copy(); tmp.putalpha(tmp.split()[-1].point(lambda v: int(v * 0.68)))
            img.alpha_composite(tmp, (x, y))
    img.convert('RGB').save(out_jpg, quality=88)
    return out_jpg


def default_layer(entry, count=None):
    """把素材库条目变成场景 layer 描述（builder 拖入即用）。"""
    cat = entry.get('category'); mid = entry['id']; kind = entry.get('kind', 'drift')
    if kind == 'parade' or entry.get('strip'):
        # 官方原版滚动横条：无缝镜像平铺 + 持续横向滚动
        if cat == 'tops':
            return {'kind': 'parade', 'sprite': mid, 'pivot': 'top', 'stripH': 2.6, 'y': 5.15, 'speed': 0.85,
                    'alphaMin': 0.96, 'alphaMax': 1.0, 'order': 14}
        if cat == 'floaters':
            return {'kind': 'parade', 'sprite': mid, 'pivot': 'center', 'stripH': 3.0, 'y': 0.25, 'speed': 0.75,
                    'alphaMin': 0.95, 'alphaMax': 1.0, 'order': 9}
        return {'kind': 'parade', 'sprite': mid, 'pivot': 'bottom', 'stripH': 2.8, 'y': -5.25, 'speed': 0.85,
                'alphaMin': 0.96, 'alphaMax': 1.0, 'order': 13}
    if cat == 'bottoms':
        return {'kind': 'sway', 'sprite': mid, 'pivot': 'bottom', 'count': count or 8, 'xMin': -9.2, 'xMax': 9.2,
                'y': -5.28, 'yJitter': 0.22, 'scaleMin': 0.48, 'scaleMax': 0.72, 'alphaMin': 0.86, 'alphaMax': 0.98,
                'speed': 0.82, 'swayA1': 3.0, 'swayA2': 1.3, 'swayW1': 0.78, 'swayW2': 1.5, 'order': 13}
    if cat == 'tops':
        return {'kind': 'sway', 'sprite': mid, 'pivot': 'top', 'count': count or 5, 'xMin': -8.6, 'xMax': 8.6,
                'y': 5.16, 'yJitter': 0.12, 'scaleMin': 0.52, 'scaleMax': 0.82, 'alphaMin': 0.82, 'alphaMax': 0.95,
                'speed': 0.95, 'swayA1': 2.2, 'swayA2': 0.9, 'swayW1': 0.7, 'swayW2': 1.4, 'order': 14}
    if cat == 'floaters':
        if kind == 'rise':
            return {'kind': 'rise', 'sprite': mid, 'count': count or 16, 'xMin': -9.0, 'xMax': 9.0, 'y': -4.8, 'yJitter': 0.15,
                    'scaleMin': 0.10, 'scaleMax': 0.24, 'alphaMin': 0.45, 'alphaMax': 0.85, 'riseSpeed': 0.28,
                    'swayAmp': 0.28, 'swayFreq': 0.9, 'order': 10}
        d = {'kind': 'drift', 'sprite': mid, 'count': count or 16, 'spreadY': True, 'xMin': -9.0, 'xMax': 9.0,
             'yMin': -4.0, 'yMax': 4.2, 'scaleMin': 0.14, 'scaleMax': 0.28, 'alphaMin': 0.45, 'alphaMax': 0.82,
             'vx': -0.36, 'vy': -0.05, 'rotSpeed': 22, 'order': 9}
        if mid == 'rain':
            d.update({'count': count or 36, 'vx': -1.0, 'vy': -5.0, 'rotSpeed': 0, 'scaleMin': 0.28, 'scaleMax': 0.52, 'alphaMin': 0.25, 'alphaMax': 0.55, 'color': '#cfe6ff'})
        elif mid == 'gear':
            d.update({'vx': -0.20, 'vy': 0.03, 'rotSpeed': 14, 'scaleMin': 0.18, 'scaleMax': 0.32})
        elif mid == 'star_gold':
            d.update({'vx': -0.16, 'vy': 0.06, 'rotSpeed': 14, 'scaleMin': 0.10, 'scaleMax': 0.24})
        elif mid == 'cicada_wing':
            d.update({'scaleMin': 0.16, 'scaleMax': 0.30, 'vx': -0.45, 'vy': 0.10, 'rotSpeed': 30, 'color': '#ffe9cc'})
        return d
    if cat == 'fx':
        if kind == 'ray':
            return {'kind': 'ray', 'sprite': mid, 'count': count or 3, 'xMin': -6.2, 'xMax': 3.0, 'y': 1.8, 'scaleMin': 1.3, 'scaleMax': 1.9,
                    'alphaMin': 0.16, 'alphaMax': 0.28, 'rot': 4, 'rotJitter': 8, 'color': '#fff0d8', 'order': 2}
        if kind == 'sparkle':
            return {'kind': 'sparkle', 'sprite': mid, 'count': count or 14, 'spreadY': True, 'xMin': -9.0, 'xMax': 9.0, 'yMin': -4.2, 'yMax': 4.5,
                    'scaleMin': 0.05, 'scaleMax': 0.14, 'alphaMin': 0.5, 'alphaMax': 0.9, 'order': 6}
        return {'kind': 'glow', 'sprite': mid, 'count': count or 14, 'spreadY': True, 'xMin': -9.0, 'xMax': 9.0, 'yMin': -4.2, 'yMax': 4.5,
                'scaleMin': 0.10, 'scaleMax': 0.30, 'alphaMin': 0.18, 'alphaMax': 0.40, 'riseSpeed': 0.05, 'order': 4}
    return None


def make_custom_scene(name, background_id, terrain_id, bgScroll, layers, tags='', desc='', scene_id=None):
    sc = {'id': scene_id or new_scene_id(name), 'name': name, 'desc': desc or '玩家自制场景', 'tags': tags or '自定义',
          'background': background_id, 'terrain': terrain_id, 'bgScroll': float(bgScroll), 'bgBreathing': True,
          'needFgLayer': True, 'layers': layers, 'builtin': False}
    return save_user_scene(sc)


# ---------------- 自动风格匹配 ----------------
AUTO_KEYWORDS = {
    'dusk_sibetsu': ['死別', '死别', '蝉', '夏', '黄昏', '暮色', '离别', '忧伤', '神社', '彼岸花', '分别', '枯', '回忆', '懷舊', '怀旧', 'summer', 'cicada', 'goodbye'],
    'classroom_kimi': ['君に会えた日', '教室', '晴空', '青春', '心动', '恋爱', '窗帘', '樱花', '日常', '安達', '岛村', '島村', 'adachi', 'shimamura', '陽射し', '阳光', '风', '空', '辉', '辉き'],
    'neon_rain': ['霓虹', '赛博', '雨', '都市', '科技', '电子', 'cyber', 'rain', 'city', '电音', '机械', '齿轮', 'night drive', 'rock', 'ロック', '疾走'],
    'starry_meadow': ['星', '银河', '夜', '梦', '宇宙', 'starry', 'star', 'night', '雪', 'snow', '月光', 'moon'],
    'sunset_coast': ['海', '海边', '夕阳', '晚霞', '海滨', 'coast', 'sunset', 'sea', '夏天', '夏日'],
    'ocean_flower': ['海底', '珊瑚', '水', '人鱼', '海草', 'ocean', 'underwater', '深海', '泡沫'],
}

AUTO_LABEL = {
    'dusk_sibetsu': '暮夏·蝉鸣·死别（暮色神社/枯向日葵/彼岸花/蝉翼）',
    'classroom_kimi': '晴空教室·君に会えた日（青绿窗帘/樱花/青蓝光尘）',
    'neon_rain': '霓虹雨夜（霓虹反光/雨丝/齿轮/垂链）',
    'starry_meadow': '星夜草原（银河/金色星星/白羽/冰蓝跑道）',
    'sunset_coast': '黄昏海滨（晚霞/橘粉花瓣/暖金柔光）',
    'ocean_flower': '海底花海（海草/气泡/水母/光柱）',
}


def auto_pick_scene(title, artist='', context='', features=None):
    """根据曲名/歌手/歌词风格文本 + 音频特征给出推荐场景合理解释。"""
    text = ('%s %s %s' % (title, artist, context or '')).lower()
    scores = {k: 0.0 for k in AUTO_KEYWORDS}
    hits = {k: [] for k in AUTO_KEYWORDS}
    for pid, words in AUTO_KEYWORDS.items():
        for w in words:
            if w.lower() in text:
                scores[pid] += 2.0 if len(w) >= 3 else 1.2
                if w not in hits[pid]:
                    hits[pid].append(w)
    f = features or {}
    bpm = float(f.get('bpm', 120) or 120)
    energy = float(f.get('energy', 0.5) or 0.5)
    bright = float(f.get('brightness', 0.5) or 0.5)
    minor = bool(f.get('minor', False))
    if not any(s > 0 for s in scores.values()):
        if bpm >= 128 and energy >= 0.55 and bright < 0.48:
            scores['neon_rain'] += 2.0; hits['neon_rain'].append('高能量/偏暗/快节奏')
        if bpm >= 120 and bright >= 0.55 and not minor:
            scores['classroom_kimi'] += 2.2; hits['classroom_kimi'].append('明亮大调/轻快')
        if minor and bpm < 118:
            scores['dusk_sibetsu'] += 1.8; hits['dusk_sibetsu'].append('小调/偏慢/怀旧'); scores['starry_meadow'] += 1.0
        if bpm < 108 or energy < 0.32:
            scores['starry_meadow'] += 1.2; hits['starry_meadow'].append('舒缓/宁静')
        if energy >= 0.45 and 0.45 <= bright <= 0.62:
            scores['sunset_coast'] += 1.0; hits['sunset_coast'].append('温暖/中速')
    if not any(s > 0 for s in scores.values()):
        scores['ocean_flower'] = 1.0; hits['ocean_flower'].append('默认通用')
    best = max(scores, key=lambda k: scores[k])
    reason = '；'.join('命中关键词：' + '、'.join(hits[best][:5])) if hits[best] else '音频特征匹配'
    return best, reason, AUTO_LABEL.get(best, best), hits[best]


def official_scene_groups():
    groups = {}
    for t, g, cn, en, desc in OFFICIAL_SCENES:
        groups.setdefault(g, []).append({'theme': t, 'name': cn, 'name_en': en, 'desc': desc})
    return groups