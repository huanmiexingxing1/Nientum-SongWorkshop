# -*- coding: utf-8 -*-
"""从正版游戏资源中提取 9 套自由演奏官方主题的素材并写入曲工坊素材库。
输出：大背景、官方地形(跑道)、顶部/底部滚动条(原版 Loop 图层烘焙成横条)、漂浮物件、VFX 粒子。
运行：便携版 python tools/extract_official_assets.py [--themes A,B] [--what bg,terrain,loops,objects]
"""
import os, sys, json, re, io, math, shutil, argparse, struct, traceback
from collections import OrderedDict
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from PIL import Image, ImageDraw, ImageFont
import numpy as np
import UnityPy
from UnityPy.export.Texture2DConverter import get_image_from_texture2d

# 可用环境变量 NSW_GAME_ROOT 指向自己的正版游戏 StreamingAssets 目录
GAME_ROOT = os.environ.get(
    'NSW_GAME_ROOT',
    r'C:\Program Files (x86)\Steam\steamapps\common\Liora\Nientum_Data\StreamingAssets\aa\StandaloneWindows64')
DATA = os.path.normpath(os.path.join(HERE, '..', 'data'))
MAT = os.path.join(DATA, 'materials')
STAGE = os.path.join(HERE, '_official_stage')
os.makedirs(STAGE, exist_ok=True)

THEMES = [
    dict(key='FFThemeClockTower',        tid='official_clocktower',        cn='钟楼',         group='0 钟楼'),
    dict(key='FFThemeCircus',            tid='official_circus',            cn='马戏团',       group='11 马戏团A'),
    dict(key='FFThemeForestOz',          tid='official_forest_oz',         cn='森林·绿野',    group='1 森林・绿野'),
    dict(key='FFThemeForestCinderella',  tid='official_forest_cinderella', cn='森林·灰姑娘',  group='2 森林・灰姑娘'),
    dict(key='FFThemeJapanese',          tid='official_japanese',          cn='和风·白昼',    group='5 和风・白昼'),
    dict(key='FFThemeMedievalSewer',     tid='official_medieval_sewer',    cn='中世纪·下水道', group='7 中世纪・下水道'),
    dict(key='FFThemeMedievalFire',      tid='official_medieval_fire',     cn='中世纪·火',    group='8 中世纪・火'),
    dict(key='FFThemeMedievalIce',       tid='official_medieval_ice',      cn='中世纪·冰',    group='9 中世纪・冰'),
    dict(key='FFThemeFactory',           tid='official_factory',           cn='工厂',         group='13 工厂'),
]

cab2bundle = {k.lower(): os.path.basename(v) for k, v in json.load(open(os.path.join(HERE, '_cab2bundle.json'), encoding='utf-8')).items()}
theme_bundles = {k: v.split(' @')[0] for k, v in json.load(open(os.path.join(HERE, '_theme_bundles.json'), encoding='utf-8')).items()}
# 补齐 cab2bundle 中缺失的少量 CAB：扫描所有 bundle 头部字符串
try:
    _allcabs = set(k.lower() for k in json.load(open(os.path.join(HERE, '_theme_cabs.json'), encoding='utf-8')).keys())
    _missing = _allcabs - set(cab2bundle.keys())
    if _missing:
        _rx = re.compile(rb'CAB-[0-9a-f]{32}', re.I)
        for fn in os.listdir(GAME_ROOT):
            if not fn.endswith('.bundle'): continue
            try:
                with open(os.path.join(GAME_ROOT, fn), 'rb') as f:
                    head = f.read(8192)
                for m in _rx.finditer(head):
                    c = m.group(0).decode('ascii').lower()
                    if c in _missing and c not in cab2bundle:
                        cab2bundle[c] = fn
            except Exception:
                pass
        json.dump(cab2bundle, open(os.path.join(HERE, '_cab2bundle_extra.json'), 'w'), ensure_ascii=False)
except Exception as _e:
    print('extra cab scan failed:', _e)


def write_raw_rgba(im, path):
    im = im.convert('RGBA')
    arr = np.asarray(im, dtype=np.uint8)
    flip = np.flipud(arr)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(struct.pack('<ii', im.width, im.height))
        f.write(flip.tobytes())


def save_thumb(im, path, max_size=(128, 128), canvas_size=(128, 128), bg=(240, 236, 228)):
    im2 = im.convert('RGBA').copy()
    im2.thumbnail(max_size, Image.LANCZOS)
    cv = Image.new('RGBA', canvas_size, bg + (255,))
    cv.alpha_composite(im2, ((canvas_size[0] - im2.width) // 2, (canvas_size[1] - im2.height) // 2))
    cv.convert('RGB').save(path, quality=88)


def save_bg_thumb(im, path, size=(420, 236)):
    im.convert('RGB').resize(size, Image.LANCZOS).save(path, quality=86)


extra_cab_cache_path = os.path.join(HERE, '_cab_extra_scan.json')
try:
    extra_cab_cache = json.load(open(extra_cab_cache_path, encoding='utf-8'))
except Exception:
    extra_cab_cache = {}


def find_cab_bundle(cab):
    """在全部 bundle 头部 2KB 中查找内部 CAB 标识（用于少量未在映射表中的共享图集/贴图包）。"""
    cab = cab.lower()
    if cab in extra_cab_cache:
        return extra_cab_cache[cab]
    needle = cab[4:].encode('ascii', 'ignore')
    found = None
    try:
        for fn in os.listdir(GAME_ROOT):
            if not fn.endswith('.bundle'): continue
            try:
                with open(os.path.join(GAME_ROOT, fn), 'rb') as f:
                    head = f.read(2048).lower()
                if needle in head:
                    found = fn; break
            except Exception:
                pass
    except Exception:
        pass
    extra_cab_cache[cab] = found
    try: json.dump(extra_cab_cache, open(extra_cab_cache_path, 'w'))
    except Exception: pass
    return found


class Ctx(object):
    __slots__ = ('bundle', 'sf', 'env')
    def __init__(self, bundle, sf, env):
        self.bundle = bundle; self.sf = sf; self.env = env


class Resolver(object):
    def __init__(self):
        self.pool = OrderedDict()   # bundle -> Ctx
        self.tex_cache = OrderedDict()   # (bundle,pid) -> raw unflipped RGBA Image
        self.spr_cache = OrderedDict()   # (bundle,pid,file_id) -> info
        self.max_pool = 14; self.max_tex = 10; self.max_spr = 4000

    def load_bundle(self, bundle):
        if bundle in self.pool:
            self.pool.move_to_end(bundle); return self.pool[bundle]
        p = os.path.join(GAME_ROOT, bundle)
        env = UnityPy.load(p)
        _ = list(env.objects)
        bf = list(env.files.values())[0]
        best = None
        for f in bf.files.values():
            if hasattr(f, 'externals') and hasattr(f, 'objects'):
                if best is None or len(f.objects) > len(best.objects):
                    best = f
        ctx = Ctx(bundle, best, env)
        self.pool[bundle] = ctx
        while len(self.pool) > self.max_pool:
            self.pool.popitem(last=False)
        return ctx

    def cab_of_external(self, sf, file_id):
        try:
            ext = sf.externals[file_id - 1].path
        except Exception:
            return None
        m = re.search(r'CAB-[0-9a-fA-F]{32}', ext)
        if not m: return None
        return m.group(0).lower()

    def resolve(self, sf, bundle, file_id, pid):
        if file_id == 0:
            obj = sf.objects.get(pid)
            if obj is None: return None
            return Ctx(bundle, sf, None), obj
        cab = self.cab_of_external(sf, file_id)
        if not cab: return None
        bn = cab2bundle.get(cab) or find_cab_bundle(cab)
        if not bn: return None
        # sprite 所在依赖 bundle 用 LRU 加载，加载后重新获取 sf（可能被提升）
        ctx = self.load_bundle(bn)
        # 重新调用 load_bundle 确保引用有效
        obj = ctx.sf.objects.get(pid)
        if obj is None: return None
        return ctx, obj

    def texture_raw(self, ctx, tex_reader):
        key = (ctx.bundle, tex_reader.path_id)
        if key in self.tex_cache:
            self.tex_cache.move_to_end(key); return self.tex_cache[key]
        tex = tex_reader.read()
        raw = get_image_from_texture2d(tex, False).convert('RGBA')
        self.tex_cache[key] = raw
        while len(self.tex_cache) > self.max_tex:
            self.tex_cache.popitem(last=False)
        return raw

    def sprite(self, sf, bundle, file_id, pid):
        key = (bundle, file_id, pid)
        if key in self.spr_cache:
            self.spr_cache.move_to_end(key); return self.spr_cache[key]
        r = self.resolve(sf, bundle, file_id, pid)
        if r is None:
            self.spr_cache[key] = None; return None
        ctx, obj = r
        if obj.type.name != 'Sprite':
            self.spr_cache[key] = None; return None
        d = obj.read()
        rd = d.m_RD
        rect = rd.textureRect
        settings = int(rd.settingsRaw)
        tex_owner = ctx
        tex_ptr = rd.texture
        # Sprite 打包在 SpriteAtlas 中时 m_RD 为空，需要从图集的 RenderDataMap 找到真实贴图与区域
        if tex_ptr.path_id == 0 or rect.width <= 0 or rect.height <= 0:
            try:
                ap = d.m_SpriteAtlas
                if ap is not None and ap.path_id != 0:
                    ar = self.resolve(ctx.sf, ctx.bundle, ap.file_id, ap.path_id)
                    if ar is not None:
                        actx, aobj = ar
                        atlas = aobj.read()
                        m = getattr(atlas, 'm_RenderDataMap', None) or []
                        items = list(m.items()) if isinstance(m, dict) else list(m)
                        key = d.m_RenderDataKey
                        found = None
                        for k, v in items:
                            if k == key: found = v; break
                        if found is None and items:
                            # 部分版本 RenderDataKey 比较失败，用纹理矩形匹配兜底不现实；保持 None
                            pass
                        if found is not None:
                            rect = found.textureRect; settings = int(found.settingsRaw); tex_ptr = found.texture; tex_owner = actx
            except Exception as e:
                pass
        w = int(round(rect.width)); h = int(round(rect.height))
        if w <= 0 or h <= 0: return None
        if tex_ptr.path_id == 0: return None
        tr = self.resolve(tex_owner.sf, tex_owner.bundle, tex_ptr.file_id, tex_ptr.path_id)
        if tr is None: return None
        tctx, tobj = tr
        raw = self.texture_raw(tctx, tobj)
        x = int(round(rect.x)); y = int(round(rect.y))
        crop = raw.crop((x, y, x + w, y + h))
        if settings & 1:
            rot = (settings >> 2) & 0xF
            if rot == 1: crop = crop.transpose(Image.FLIP_LEFT_RIGHT)
            elif rot == 2: crop = crop.transpose(Image.FLIP_TOP_BOTTOM)
            elif rot == 3: crop = crop.transpose(Image.ROTATE_180)
            elif rot == 4: crop = crop.transpose(Image.ROTATE_270)
        img = crop.transpose(Image.FLIP_TOP_BOTTOM).convert('RGBA')
        pvx, pvy = 0.5, 0.5
        try:
            pv = d.m_Pivot
            px = float(pv.x) / max(1.0, float(rect.width)); py = float(pv.y) / max(1.0, float(rect.height))
            if 0.001 < px < 0.999 and 0.001 < py < 0.999: pvx, pvy = px, py
        except Exception:
            pass
        info = dict(name=str(d.m_Name), img=img, w=w, h=h, ppu=float(d.m_PixelsToUnits or 100.0), pv=(pvx, pvy))
        self.spr_cache[key] = info
        while len(self.spr_cache) > self.max_spr:
            self.spr_cache.popitem(last=False)
        return info


def safe_id(s):
    s = re.sub(r'[^A-Za-z0-9]+', '_', s).strip('_').lower()
    return s[:28] or 'x'


def load_ctx(ctx_bundle):
    return RES.load_bundle(ctx_bundle)


# ---------- 预制体解析 ----------
class Prefab(object):
    def __init__(self, bundle, theme_key):
        ctx = RES.load_bundle(bundle)
        self.bundle = bundle; self.theme = theme_key
        self.ctx = ctx; sf = ctx.sf
        self.gobjs = {}; self.trs = {}; self.srs = {}; self.comp_type = {}
        self.parent = {}
        for pid, o in list(sf.objects.items()):
            tn = o.type.name
            try:
                if tn == 'GameObject': self.gobjs[pid] = o.read()
                elif tn == 'Transform': self.trs[pid] = o.read()
                elif tn == 'SpriteRenderer': self.srs[pid] = o.read()
            except Exception:
                pass
        self.tr_by_go = {}
        for tid, t in self.trs.items():
            gid = t.m_GameObject.path_id
            self.tr_by_go[gid] = tid
            for c in t.m_Children:
                self.parent[c.path_id] = tid
        # 组件 reader 类型缓存
        self.sf = sf

    def go_name(self, tid):
        t = self.trs.get(tid)
        if not t: return '?'
        g = self.gobjs.get(t.m_GameObject.path_id)
        return g.m_Name if g else '?'

    def go_of_tr(self, tid):
        t = self.trs[tid]; return self.gobjs.get(t.m_GameObject.path_id)

    def roots(self):
        return [tid for tid in self.trs if tid not in self.parent]

    def walk(self):
        """返回列表 (tid, path_tuple, go, pos(x,y), scale(sx,sy), active_chain)"""
        out = []
        def rec(tid, path, basex, basey, bsx, bsy, active):
            t = self.trs[tid]; g = self.gobjs.get(t.m_GameObject.path_id)
            if g is None: return
            nm = g.m_Name
            if len(path) == 0:
                px, py, sx, sy = 0.0, 0.0, 1.0, 1.0
                pth = (nm,); act = bool(g.m_IsActive)
            else:
                lp = t.m_LocalPosition; ls = t.m_LocalScale
                px = basex + bsx * lp.x; py = basey + bsy * lp.y
                sx = bsx * ls.x; sy = bsy * ls.y
                pth = path + (nm,); act = active and bool(g.m_IsActive)
            out.append((tid, pth, g, px, py, sx, sy, act))
            for c in t.m_Children:
                rec(c.path_id, pth, px, py, sx, sy, act)
        for r in self.roots():
            rec(r, (), 0.0, 0.0, 1.0, 1.0, True)
        return out

    def sr_of_go(self, g):
        for c in g.m_Component:
            pid = c.component.path_id
            if pid in self.srs:
                return pid, self.srs[pid]
        return None, None


RES = Resolver()
MANIFEST = None
THEME_BY_KEY = {t['key']: t for t in THEMES}


def load_manifest():
    global MANIFEST
    mp = os.path.join(MAT, 'manifest.json')
    if MANIFEST is None:
        MANIFEST = json.load(open(mp, encoding='utf-8'))
    return MANIFEST


def put_entry(e):
    m = load_manifest()
    m['entries'] = [x for x in m['entries'] if x.get('id') != e['id']]
    m['entries'].append(e)
    return e


def save_manifest():
    m = load_manifest()
    mp = os.path.join(MAT, 'manifest.json')
    json.dump(m, open(mp, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


def export_bg(theme, info, img, variant_label, is_default):
    tid = theme['tid']; cn = theme['cn']
    mid = (tid + '_bg') if is_default else (tid + '_bg_' + safe_id(variant_label))
    if is_default:
        name = '%s·大背景' % cn
        desc = '正版主题「%s」原版大背景（自由演奏同款）' % cn
    else:
        name = '%s·大背景（%s）' % (cn, variant_label)
        desc = '正版主题「%s」原版背景变体：%s' % (cn, variant_label)
    im = img.convert('RGB')
    if im.width > 1600:
        im = im.resize((1600, int(round(1600.0 * im.height / im.width))), Image.LANCZOS)
    p = os.path.join(MAT, 'backgrounds', mid + '.png'); os.makedirs(os.path.dirname(p), exist_ok=True)
    im.save(p)
    save_bg_thumb(im, os.path.join(MAT, 'backgrounds', mid + '_thumb.jpg'))
    e = dict(id=mid, category='backgrounds', name=name, file='backgrounds/%s.png' % mid,
             tags='官方,%s,大背景,原版,场景' % cn.replace('·', ','), kind='bg', desc=desc,
             w=im.width, h=im.height, src='official:' + theme['key'], official=True)
    return put_entry(e)


def export_terrain(theme, bg_dir, preview_bg=None):
    """导出该主题官方 SpriteShape 地形 tileset"""
    tid = theme['tid']; cn = theme['cn']
    out = os.path.join(MAT, 'terrains', tid)
    if os.path.isdir(out): shutil.rmtree(out)
    os.makedirs(out)
    meta_log = []
    info = theme.get('_ss_info')
    fill_img = info['fill']; top_imgs = info['tops']; side_imgs = info['sides']; corner_imgs = info['corners']
    write_raw_rgba(fill_img, os.path.join(out, 'fill.rgba'))
    for i, im in enumerate(top_imgs):
        write_raw_rgba(im, os.path.join(out, 'top_%d.rgba' % i))
    for k, im in side_imgs.items():
        write_raw_rgba(im, os.path.join(out, k + '.rgba'))
    for k, im in corner_imgs.items():
        write_raw_rgba(im, os.path.join(out, k + '.rgba'))
        try: im.save(os.path.join(out, 'corner_%s.png' % k))
        except Exception: pass
    open(os.path.join(out, 'native.flag'), 'w').write('official')
    # 预览：背景（原版大背景）+ 跑道
    W, H = 420, 180
    if preview_bg is not None:
        pv = preview_bg.convert('RGB').resize((W, H), Image.LANCZOS).convert('RGBA')
    else:
        pv = Image.new('RGBA', (W, H), (40, 46, 66, 255))
    fill = fill_img.convert('RGBA')
    tile = fill.resize((64, 64), Image.LANCZOS)
    for yy in range(92, H, tile.height):
        for xx in range(0, W, tile.width):
            pv.alpha_composite(tile, (xx, yy))
    if top_imgs:
        top = top_imgs[0].convert('RGBA')
        scale = 1.0
        tw, th = max(1, int(round(top.width * scale))), max(1, int(round(top.height * scale)))
        ts = top.resize((tw, th), Image.LANCZOS)
        # 画一条从左到右的跑道（中段踩在缺口上，展示厚度）
        x = -10
        while x < W:
            pv.alpha_composite(ts, (x, 88))
            x += tw
    pv.convert('RGB').save(os.path.join(out, 'preview.jpg'), quality=90)
    # 地形素材库清单条目
    e = dict(id=tid, category='terrains', name='%s·官方跑道' % cn, file='terrains/%s/preview.jpg' % tid,
             tags='官方,%s,跑道,地形,原版,正版' % cn.replace('·', ','), kind='terrain',
             desc='正版主题「%s」原版 SpriteShape 跑道贴图（顶部草沿/填充/斜坡/底边/四角）' % cn,
             w=420, h=180, src='official:' + theme['key'], official=True)
    put_entry(e)
    return e


def extract_ss_info(pref):
    sf = pref.sf; bundle = pref.bundle
    walks = pref.walk()
    ss_go = None; ss_comp_pid = None
    for tid, path, g, px, py, sx, sy, act in walks:
        if path[-1].endswith('SpriteShape') and len(path) == 2:
            ss_go = g
            for c in g.m_Component:
                o = sf.objects.get(c.component.path_id)
                if o is None: continue
                if o.type.name == 'MonoBehaviour':
                    try:
                        d = o.read()
                        if hasattr(d, 'm_SpriteShape'):
                            ss_comp_pid = o.path_id; break
                    except Exception: pass
            if ss_comp_pid: break
    if not ss_comp_pid:
        return None
    o = sf.objects[ss_comp_pid]; d = o.read()
    pp = d.m_SpriteShape
    r = RES.resolve(sf, bundle, pp.file_id, pp.path_id)
    if r is None: return None
    actx, aobj = r
    asset = aobj.read()
    # fillTexture
    def tex_img(pptr):
        rr = RES.resolve(actx.sf, actx.bundle, pptr.file_id, pptr.path_id)
        if rr is None: return None
        tctx, tobj = rr
        raw = RES.texture_raw(tctx, tobj)
        return raw.transpose(Image.FLIP_TOP_BOTTOM).convert('RGBA')

    fill = tex_img(asset.m_FillTexture)
    angles = []
    for ar in getattr(asset, 'm_Angles', []):
        try:
            start = float(ar.m_Start if hasattr(ar, 'm_Start') else ar.start)
            end = float(ar.m_End if hasattr(ar, 'm_End') else ar.end)
            spl = ar.m_Sprites if hasattr(ar, 'm_Sprites') else ar.sprites
        except Exception as e:
            print('  angle attr err', e); continue
        sps = []
        for sp in spl:
            info = RES.sprite(actx.sf, actx.bundle, sp.file_id, sp.path_id)
            if info is not None: sps.append(info)
        angles.append((start, end, sps))
    corners = []
    for cs in getattr(asset, 'm_CornerSprites', []):
        try: ct = str(cs.m_CornerType if hasattr(cs, 'm_CornerType') else cs.cornerType)
        except Exception: ct = '?'
        spl = cs.m_Sprites if hasattr(cs, 'm_Sprites') else cs.sprites
        sps = []
        for sp in spl:
            info = RES.sprite(actx.sf, actx.bundle, sp.file_id, sp.path_id)
            if info is not None: sps.append(info)
        corners.append((ct, sps))
    tops = []; sides = {}; cimgs = {}
    for start, end, sps in angles:
        mid = (start + end) * 0.5
        if not sps: continue
        def is_top(nm):
            l = nm.lower()
            return l == 'top' or l.endswith('top') or l.endswith('topleft') or l.endswith('topright')
        cand_top = [s for s in sps if is_top(s['name']) and not s['name'].lower().endswith('topleft') and not s['name'].lower().endswith('topright')]
        if cand_top and abs(mid) <= 46.01:
            for s in cand_top: tops.append(s['img'])
            continue
        if abs(mid) <= 46.01:
            for s in sps:
                if is_top(s['name']): tops.append(s['img'])
            if tops: continue
        # 侧边/底边：按角度范围归类
        if 46.01 < mid <= 135.0: key = 'right'
        elif -135.0 <= mid < -46.01: key = 'left'
        elif abs(mid) > 135.0: key = 'bottom'
        else: key = 'right' if mid > 0 else 'left'
        if key not in sides:
            # 优先名字以对应侧边结尾的
            pick = None
            for s in sps:
                nm_l = s['name'].lower()
                if nm_l.endswith('right') and key == 'right': pick = s; break
                if nm_l.endswith('left') and key == 'left': pick = s; break
                if nm_l.endswith('bottom') and key == 'bottom': pick = s; break
            if pick is None: pick = sps[0]
            sides[key] = pick['img']
    for ct, sps in corners:
        if not sps: continue
        pick = None
        for s in sps:
            nm_l = s['name'].lower()
            for suffix, key in (('topleft', 'topleft'), ('topright', 'topright'), ('bottomleft', 'bottomleft'),
                                ('bottomright', 'bottomright'), ('left', 'left'), ('right', 'right'), ('top', 'top'), ('bottom', 'bottom')):
                if nm_l.endswith(suffix) and key not in sides and key not in cimgs:
                    pick = (key, s); break
            if pick: break
        if pick is None:
            key = safe_id(ct).replace('outer_', '').replace('inner_', 'in_')
            if key in ('topleft', 'topright', 'bottomleft', 'bottomright'):
                pick = (key, sps[0])
        if pick:
            k, s = pick
            if k in ('topleft', 'topright', 'bottomleft', 'bottomright'): cimgs[k] = s['img']
            elif k in ('left', 'right', 'bottom') and k not in sides: sides[k] = s['img']
    # 兜底：把左上/右上角也做成 topleft/topright
    if 'topleft' not in cimgs or 'topright' not in cimgs:
        # 根据 cornerType 枚举数字：常见 0 OuterTopLeft,1 OuterTopRight,2 OuterBottomRight,3 OuterBottomLeft
        ctmap = {'0': 'topleft', '1': 'topright', '2': 'bottomright', '3': 'bottomleft'}
        for idx, (ct, sps) in enumerate(corners):
            k = ctmap.get(ct)
            if k and k not in cimgs and sps: cimgs[k] = sps[0]['img']
    log = []
    log.append('asset=%s fill=%s' % (getattr(asset, 'm_Name', '?'), (fill.size if fill else None)))
    for start, end, sps in angles: log.append('angle %.1f..%.1f -> %s' % (start, end, [s['name'] for s in sps]))
    for ct, sps in corners: log.append('corner %s -> %s' % (ct, [s['name'] for s in sps]))
    open(os.path.join(STAGE, pref.theme, 'terrain_meta.txt'), 'w', encoding='utf-8').write('\n'.join(log))
    return dict(fill=fill, tops=tops, sides=sides, corners=cimgs, log=log)


def bake_loop(theme, node_name, items, ppm=100.0, max_w=3600, max_h=1600):
    """items: list of (info, px, py, sx, sy, flip, alpha, color) in root-local units; 返回 RGBA 横条"""
    if not items: return None
    rects = []
    for info, px, py, sx, sy, flip, nalpha, (cr, cg, cb, ca) in items:
        im = info['img']
        if im.width < 2 or im.height < 2: continue
        dw = max(1.0, abs(sx) * im.width / max(1.0, info['ppu']) * ppm)
        dh = max(1.0, abs(sy) * im.height / max(1.0, info['ppu']) * ppm)
        if dw > 12000 or dh > 12000: continue
        pvx, pvy = info['pv']
        left = px * ppm - pvx * dw
        bottom = py * ppm - pvy * dh
        rects.append((left, bottom, left + dw, bottom + dh, info, dw, dh, flip, nalpha, (cr, cg, cb, ca)))
    if not rects: return None
    minx = min(r[0] for r in rects); maxx = max(r[2] for r in rects)
    miny = min(r[1] for r in rects); maxy = max(r[3] for r in rects)
    W = int(math.ceil(maxx - minx)) + 4; H = int(math.ceil(maxy - miny)) + 4
    if W < 24 or H < 12: return None
    # 过大时先按比例缩放，避免创建超大画布
    sfac = 1.0
    if W > 6000: sfac = 6000.0 / W
    if H * sfac > 2400: sfac = min(sfac, 2400.0 / H)
    if sfac < 1.0:
        W = int(W * sfac); H = int(H * sfac)
    canvas = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    # 按原排序顺序绘制（prefab 深度优先顺序）
    for (l, b, r, t, info, dw, dh, flip, nalpha, (cr, cg, cb, ca)) in rects:
        tw = max(1, int(round(dw * sfac))); th = max(1, int(round(dh * sfac)))
        im = info['img']
        if tw > 2600 or th > 1600:
            # 单精灵过大时按比例裁小
            k = min(2600.0 / tw, 1600.0 / th)
            tw = max(1, int(tw * k)); th = max(1, int(th * k))
        im2 = im.resize((tw, th), Image.BILINEAR)
        if flip: im2 = im2.transpose(Image.FLIP_LEFT_RIGHT)
        # 颜色/透明度
        alpha_mul = max(0.0, min(1.0, nalpha))
        if alpha_mul < 0.999:
            a = im2.split()[-1].point(lambda v: int(v * alpha_mul))
            im2.putalpha(a)
        x = int(round((l - minx) * sfac)) + 2
        ytop = int(round((maxy - t) * sfac)) + 2
        tmp = Image.new('RGBA', canvas.size, (0, 0, 0, 0))
        tmp.paste(im2, (x, ytop))
        canvas = Image.alpha_composite(canvas, tmp)
    # 去掉全透明边
    bbox = canvas.getbbox()
    if not bbox: return None
    canvas = canvas.crop(bbox)
    # 最终限制尺寸
    if canvas.width > max_w or canvas.height > max_h:
        k = min(max_w / float(canvas.width), max_h / float(canvas.height))
        canvas = canvas.resize((max(1, int(canvas.width * k)), max(1, int(canvas.height * k))), Image.LANCZOS)
    return canvas


def run_theme(theme, what):
    key = theme['key']; tid = theme['tid']; cn = theme['cn']
    sdir = os.path.join(STAGE, key); os.makedirs(sdir, exist_ok=True)
    print('\n===== %s (%s) =====' % (key, cn))
    pref = Prefab(theme_bundles[key], key)
    walks = pref.walk()
    sf = pref.sf; bundle = pref.bundle
    print('  GOs=%d TRs=%d SRs=%d' % (len(pref.gobjs), len(pref.trs), len(pref.srs)))
    # 顶层子树分类
    root_name = walks[0][1][0]
    groups = {}
    for rec in walks:
        path = rec[1]
        if len(path) >= 2:
            groups.setdefault(path[1], []).append(rec)

    # ---- 1) SpriteShape 地形 ----
    bg_group_name = None
    for gname in groups:
        if 'background' in gname.lower(): bg_group_name = gname; break
    chosen_bg_img = None
    if 'terrain' in what:
        info = extract_ss_info(pref)
        if info and info['fill'] is not None:
            theme['_ss_info'] = info
            print('  terrain ok: fill=%s tops=%d sides=%s corners=%s' % (info['fill'].size, len(info['tops']), list(info['sides']), list(info['corners'])))
        else:
            print('  !! terrain extract failed')

    # ---- 2) 大背景 ----
    bg_entries = []
    if bg_group_name:
        recs = groups[bg_group_name]
        bg_cands = []
        bad_words = ('shadow', 'debug', 'strongdarkness', 'fog', 'filter', 'backgroundblack', 'backgrounddark')
        for tid_, path, g, px, py, sx, sy, act in recs:
            if len(path) < 3 or not act: continue
            lowp = '/'.join(path[2:]).lower()
            if 'strongdarkness' in lowp or 'bgobjfog' in lowp or 'fogcamera' in lowp or 'aurora' in lowp or 'tween' in lowp: continue
            if any(('loop' in p.lower() or p.lower() in ('scrollroot', 'scrolling', 'rotating')) for p in path[2:]): continue
            sr_pid, sr = pref.sr_of_go(g)
            if sr is None: continue
            sp = sr.m_Sprite
            if sp.path_id == 0: continue
            info = RES.sprite(sf, bundle, sp.file_id, sp.path_id)
            if info is None: continue
            iw, ih = info['img'].size
            asp = float(iw) / max(1.0, float(ih))
            if iw < 1600 or ih < 900 or asp < 1.5 or asp > 1.95: continue
            spn_l = info['name'].lower()
            if any(b in spn_l for b in bad_words) or any(b in path[-1].lower() for b in ('shotlength', 'bgblazy')): continue
            label = path[-2] + '/' + path[-1] if len(path) >= 3 else path[-1]
            bg_cands.append((label, path[-1], info))
        # 去重（按贴图名）
        seen = set(); uniq = []
        for label, nm, info in bg_cands:
            if info['name'] in seen: continue
            seen.add(info['name']); uniq.append((label, nm, info))
        print('  bg candidates:', [(lb, nm, info['name'], info['img'].size) for lb, nm, info in uniq])
        if 'bg' in what and uniq:
            # 清理该主题旧背景条目，避免错误候选（如剧情专用圆形背景/雾层）残留
            mb = load_manifest()
            for e in list(mb['entries']):
                if e.get('src') == 'official:' + key and e.get('category') == 'backgrounds':
                    try:
                        op = os.path.join(MAT, e.get('file', ''))
                        if os.path.exists(op): os.remove(op)
                        ot = os.path.splitext(op)[0] + '_thumb.jpg'
                        if os.path.exists(ot): os.remove(ot)
                    except Exception: pass
            mb['entries'] = [e for e in mb['entries'] if not (e.get('src') == 'official:' + key and e.get('category') == 'backgrounds')]
            def rank(item):
                lb, nm, info = item
                low = (lb + '/' + nm + '/' + info['name']).lower()
                if 'regular' in low or 'watercolor' in low or 'bright' in low or 'bggreensewer' in low or 'bgsky' in low: return 0
                if 'spritecommon' in low: return 0.5
                if 'quite' in low or 'quiet' in low: return 1
                if 'climax' in low: return 2
                if 'act' in low: return 3
                return 1.5
            uniq.sort(key=rank)
            chosen_bg_img = uniq[0][2]['img']
            for idx, (label, nm, info) in enumerate(uniq[:5]):
                vlabel = label if '/' in label else nm
                if idx > 0 and ('quite' in vlabel.lower() and 'bg' not in vlabel.lower()): vlabel = nm
                e = export_bg(theme, info, info['img'], vlabel, idx == 0)
                bg_entries.append(e['id'])
                print('   exported bg', e['id'], vlabel, info['img'].size)
    # 写地形（需要背景图做预览）
    if 'terrain' in what and theme.get('_ss_info'):
        e = export_terrain(theme, bg_group_name, chosen_bg_img)
        print('   exported terrain', e['id'])

    # ---- 3) 原版滚动/循环装饰横条 ----
    if 'loops' in what and bg_group_name:
        def row_key_for(path):
            low = [p.lower() for p in path]
            for i in range(2, len(path)):
                seg = path[i]; sl = low[i]
                if 'loop' not in sl: continue
                if sl.startswith('loop'):
                    return (i, seg, path[:i], True)
                # 包含 Loop 的容器节点（XBackgroundLoop / FactoryBackgroundLoopRegular / LampsLoop ...）：整组烘焙后取一屏
                if i + 1 < len(path):
                    if key == 'FFThemeFactory' and 'regular' not in sl: return None
                    return (i + 1, path[i + 1], path[:i + 1], False)
                return None
            if 'scrollroot' in low:
                ii = low.index('scrollroot')
                if ii + 1 < len(path):
                    rn = path[ii + 1]
                    if 'quite' in rn.lower() or 'climax' in rn.lower(): return None
                    return (ii + 1, rn, path[:ii + 1], False)
            if 'scrolling' in low:
                ii = low.index('scrolling')
                if ii + 1 < len(path):
                    return (ii + 1, path[ii + 1], path[:ii + 1], False)
            # 马戏团：Background/Regular 下是一整套场景装饰（树/拱门/栅栏），烘焙成一屏滚动条
            if key == 'FFThemeCircus' and len(path) > 3 and path[2] == 'Background' and path[3] == 'Regular':
                return (3, 'RegularDecor', path[:3], False)
            return None
        loop_nodes = OrderedDict()
        for rec in groups[bg_group_name]:
            rk = row_key_for(rec[1])
            if rk is None: continue
            ridx, rname, prefix, is_periodic = rk
            gkey = (rname, prefix[-1] if prefix else '', ridx, is_periodic)
            loop_nodes.setdefault(gkey, []).append(rec)
        print('  loop rows:', [((k[1] + '/' + k[0]) if k[1] else k[0], len(v)) for k, v in loop_nodes.items()])
        # 清理该主题旧 loop 条目，避免重复/错误分类残留
        m0 = load_manifest()
        for e in list(m0['entries']):
            if e.get('id', '').startswith(tid + '_loop_'):
                try:
                    oldp = os.path.join(MAT, e.get('file', ''))
                    if os.path.exists(oldp): os.remove(oldp)
                    oldth = os.path.splitext(oldp)[0] + '_thumb.jpg'
                    if os.path.exists(oldth): os.remove(oldth)
                except Exception: pass
        m0['entries'] = [e for e in m0['entries'] if not e.get('id', '').startswith(tid + '_loop_')]
        li = 0
        for gkey, recs in loop_nodes.items():
            rname, pfxname, ridx, is_periodic = gkey
            rnlow = rname.lower()
            if rnlow.startswith('_') or any(x in rnlow for x in ('hadeshands', 'actionnpc')): continue
            # 以行节点自身为原点
            base = None
            for rec in recs:
                if len(rec[1]) == ridx + 1:
                    base = (rec[4], rec[5], rec[6], rec[7]); break
            if base is None: base = (0.0, 0.0, 1.0, 1.0)
            bx, by, bsx, bsy = base
            # 周期行：只取第一块重复单元；非周期视差行：取最左一屏（后面切片）
            keep_chunks = None
            if is_periodic:
                child_pos = {}
                for rec in recs:
                    if len(rec[1]) == ridx + 2:
                        child_pos[rec[1][ridx + 1]] = rec[4] - bx
                if len(child_pos) >= 2:
                    xs = sorted(child_pos.values())
                    diffs = [round(xs[i + 1] - xs[i], 2) for i in range(len(xs) - 1) if xs[i + 1] - xs[i] > 0.5]
                    if diffs:
                        period = min(diffs)
                        if 3.0 <= period <= 60.0:
                            xmin = xs[0]
                            keep_chunks = set(nm for nm, x in child_pos.items() if x < xmin + period * 0.5)
            items = []
            missing = 0; total_sr = 0
            for tid_, path, g, px, py, sx, sy, act in recs:
                if len(path) <= ridx: continue
                if keep_chunks is not None and path[ridx + 1] not in keep_chunks: continue
                sr_pid, sr = pref.sr_of_go(g)
                if sr is None: continue
                sp = sr.m_Sprite
                if sp.path_id == 0: continue
                total_sr += 1
                info = RES.sprite(sf, bundle, sp.file_id, sp.path_id)
                if info is None: missing += 1; continue
                # 跳过整张 16:9 背景板本身（它已作为大背景素材导出）
                if info['img'].width >= 1500 and info['img'].height >= 800:
                    continue
                lx = px - bx; ly = py - by
                col = sr.m_Color
                flip = bool(sr.m_FlipX) ^ (sx < 0) ^ (sy < 0)
                ca = float(col.a)
                if ca < 0.05: ca = 1.0   # 原版用动画控制淡入淡出的层，预置 alpha 为 0，烘焙时按不透明处理
                items.append((info, lx, ly, sx, sy, flip, ca, (col.r, col.g, col.b, ca)))
            if not items:
                print('   no items', pfxname + '/' + rname, 'total_sr', total_sr, 'missing', missing, 'keep', (len(keep_chunks) if keep_chunks else None)); continue
            if total_sr and missing > max(2, int(total_sr * 0.35)):
                print('   skip row (missing)', (pfxname + '/' + rname), missing, '/', total_sr); continue
            if not is_periodic:
                minlx = min(it[1] for it in items)
                sliced = [it for it in items if minlx - 6.0 <= it[1] <= minlx + 20.5]
                if sliced: items = sliced
            strip = bake_loop(theme, rname, items, max_w=3600, max_h=1400)
            if strip is None:
                print('   bake none', pfxname + '/' + rname, 'items', len(items), 'sizes', [(it[3], it[4]) for it in items[:4]]); continue
            ymean = sum(it[2] for it in items) / float(len(items)) + by
            # 归类：云/上部/藤蔓/灯 → tops；灌木/近景/墓地/铁轨/木地板 → bottoms；落叶/其他 → floaters
            hint = (rname + ' ' + pfxname.replace('Background', '').replace('background', '')).lower()
            if 'cloud' in hint or 'regularup' in hint or 'vine' in hint or 'lamp' in hint:
                cat = 'tops'
            elif any(w in hint for w in ('bush', 'grave', 'ruin', 'pillar', 'tree', 'track', 'ground', 'map', 'structure', 'bamboo', 'screen', 'near')):
                cat = 'bottoms'
            elif 'leaf' in hint or 'leaves' in hint:
                cat = 'floaters'
            elif 'far' in hint or 'sky' in hint or 'upper' in hint:
                cat = 'tops'
            else:
                cat = 'tops' if ymean > 0.8 else ('bottoms' if ymean < -0.8 else 'floaters')
            pivot = 'top' if cat == 'tops' else ('bottom' if cat == 'bottoms' else 'auto')
            pfx_short = pfxname.replace('BackgroundLoop', '').replace('Loop', '').replace('Background', '').replace('background', '').strip('_')
            tkey = key.replace('FFTheme', '').lower()
            if pfx_short.lower() in ('common', 'scrollroot', 'scrolling', '', tkey) or pfx_short.lower().endswith('background'):
                pfx_short = ''
            disp_row = rname.replace('Loop', '').strip() or ('装饰条%d' % li)
            base_id = ('%s_%s_%s' % (pfx_short, disp_row, 'strip')).strip('_')
            mid = '%s_loop_%s' % (tid, safe_id(base_id))
            if any(e['id'] == mid for e in load_manifest()['entries']):
                mid = mid + '_%d' % li
            p = os.path.join(MAT, cat, mid + '.png'); os.makedirs(os.path.dirname(p), exist_ok=True)
            strip.save(p)
            save_thumb(strip, os.path.join(MAT, cat, mid + '_thumb.jpg'), max_size=(116, 116), canvas_size=(128, 128))
            disp = (('%s ' % pfx_short) if pfx_short else '') + disp_row
            e = dict(id=mid, category=cat, name='%s·%s条' % (cn, disp), file='%s/%s.png' % (cat, mid),
                     tags='官方,%s,原版,滚动,横条' % cn.replace('·', ','), kind='parade', pivot=pivot,
                     desc='正版主题「%s」原版循环/滚动图层 %s 烘焙成的横条，可横向滚动' % (cn, pfxname + '/' + rname),
                     w=strip.width, h=strip.height, src='official:' + key, official=True,
                     ymean=round(ymean, 2), strip=True)
            put_entry(e)
            print('   loop', cat, mid, strip.size, 'ymean=%.2f' % ymean, 'items=%d missing=%d total=%d' % (len(items), missing, total_sr))
            li += 1

    # ---- 4) 预设物件 & VFX 唯一贴图 ----
    for gname, recs in groups.items():
        low = gname.lower()
        if 'background' in low or gname.endswith('SpriteShape'): continue
        cat = None; kind = None
        if 'vfx' in low or 'effect' in low or 'particle' in low:
            cat = 'fx'; kind = 'sparkle'
        elif 'actionnpc' in low or 'npc' in low:
            continue
        else:
            cat = 'floaters'; kind = 'drift'
        if cat == 'fx' and 'fx' not in what: continue
        if cat == 'floaters' and 'objects' not in what: continue
        # 收集唯一 sprite PPtr
        pptr_seen = OrderedDict()
        for tid_, path, g, px, py, sx, sy, act in recs:
            sr_pid, sr = pref.sr_of_go(g)
            if sr is None: continue
            sp = sr.m_Sprite
            if sp.path_id == 0: continue
            k = (RES.cab_of_external(sf, sp.file_id) if sp.file_id else bundle, sp.path_id)
            # 对本地对象直接使用 sf 的 bundle
            if sp.file_id == 0: k = (bundle, sp.path_id)
            if k not in pptr_seen: pptr_seen[k] = (sp.file_id, sp.path_id)
        # 限制每个分组解析数量
        uniq = OrderedDict()
        for k, (fid, pid) in list(pptr_seen.items())[:80]:
            info = RES.sprite(sf, bundle, fid, pid)
            if info is None: continue
            im = info['img']
            if im.width < 6 or im.height < 6: continue
            if im.width >= 1400 or im.height >= 900: continue
            if info['name'] in uniq: continue
            uniq[info['name']] = info
        # 过滤纯色/不可见
        keep = []
        for nm, info in uniq.items():
            arr = np.asarray(info['img'])
            if arr[..., 3].max() < 8: continue
            keep.append(info)
        keep.sort(key=lambda s: -(s['w'] * s['h']))
        keep = keep[:16]
        print('  %s [%s] unique=%d exported=%d' % (gname, cat, len(uniq), len(keep)))
        for i, info in enumerate(keep):
            mid = '%s_%s_%s' % (tid, 'fx' if cat == 'fx' else 'obj', safe_id(info['name']))[:52]
            if any(e['id'] == mid for e in load_manifest()['entries']): continue
            im = info['img']
            p = os.path.join(MAT, cat, mid + '.png'); os.makedirs(os.path.dirname(p), exist_ok=True)
            im.save(p)
            save_thumb(im, os.path.join(MAT, cat, mid + '_thumb.jpg'))
            disp = info['name'].replace('PZImg', '')
            e = dict(id=mid, category=cat, name='%s·%s' % (cn, disp), file='%s/%s.png' % (cat, mid),
                     tags='官方,%s,原版,%s' % (cn.replace('·', ','), '特效' if cat == 'fx' else '漂浮物件'),
                     kind=kind, desc='正版主题「%s」%s 原版贴图 %s' % (cn, gname, info['name']),
                     w=im.width, h=im.height, src='official:' + key, official=True, group=gname)
            put_entry(e)
    save_manifest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--themes', default='')
    ap.add_argument('--what', default='bg,terrain,loops,objects,fx')
    args = ap.parse_args()
    what = set(args.what.split(','))
    keys = [k for k in args.themes.split(',') if k] if args.themes else [t['key'] for t in THEMES]
    # 先做 ForestOz / Japanese / ForestCinderella 等指定顺序
    for t in THEMES:
        if t['key'] in keys:
            try:
                run_theme(t, what)
            except Exception:
                print('!! theme failed', t['key']); traceback.print_exc()
    save_manifest()
    print('\nmanifest entries =', len(load_manifest()['entries']))


if __name__ == '__main__':
    main()