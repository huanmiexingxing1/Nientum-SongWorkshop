# -*- coding: utf-8 -*-
"""把曲库中的当前歌曲（最多 2 个安全槽位）部署进 Nientum：bundle/catalog + 封面/背景/场景 raw + 清单 + 配置"""
import os, sys, json, shutil, struct, time, re, hashlib
from PIL import Image, ImageDraw
from .paths import (DATA, RUNTIME_DIR, ORIG_BUNDLE_DIR, TPL_DIR, payload_dir, is_game_dir, load_settings, save_settings)
from . import library, scene as scene_mod, end_anim
import build_slots as BS

DEFAULT_CFG = '''## Settings file was created by plugin FreePlay Probe v0.2.0
## Plugin GUID: com.songworkshop.freeplayprobe

[Probe]

## 向曲库追加一首克隆曲
# Setting type: Boolean
# Default value: true
InjectClone = true

## 克隆曲标题
# Setting type: String
# Default value: SongWorkshop Test
CloneTitle = Ten no Yowasa Piano

## 克隆曲 TrackItemKey
# Setting type: String
# Default value: songworkshop_test
CloneKey = track.songshop0001

## true=不触发官方 PlayBGM
# Setting type: Boolean
# Default value: false
SkipOfficialBGM = false

## 自定义歌曲音频文件路径
# Setting type: String
# Default value: 
CustomAudio = 

## 调试用：false=不挂 Harmony 补丁
# Setting type: Boolean
# Default value: true
EnablePatches = true

## true=只挂演示必需补丁
# Setting type: Boolean
# Default value: true
MinimalPatches = true

## false=滚到克隆曲后停在选曲界面
# Setting type: Boolean
# Default value: true
AutoStart = false

## 多曲清单 JSON（由工坊部署脚本生成）
# Setting type: String
# Default value: 
ManifestPath = 

## AutoStart 时要开演的曲目 key；空=清单第一首
# Setting type: String
# Default value: 
AutoStartKey = 

## true=自动滚到第1首自制曲
# Setting type: Boolean
# Default value: true
AutoScroll = false

## AutoScroll 时滚到的 Track ID
# Setting type: Int32
# Default value: 990001
ScrollToId = 990001

## 调试/自动测试用：true=舞台里把 IngameScene.NotDie 置 true
# Setting type: Boolean
# Default value: false
NoDie = false

## 调试/自动测试用：>=0 时自动开演前切换难度 0=Normal 1=Hard；-1=不切换
# Setting type: Int32
# Default value: -1
StartDifficulty = -1
'''


def _copy_tree(src, dst):
    if not os.path.isdir(src):
        return
    for root, dirs, files in os.walk(src):
        rel = os.path.relpath(root, src)
        target = dst if rel == '.' else os.path.join(dst, rel)
        os.makedirs(target, exist_ok=True)
        for fn in files:
            sp = os.path.join(root, fn)
            dp = os.path.join(target, fn)
            # 不覆盖用户已有的配置（cfg 单独生成）
            if fn.lower() == 'logoutput.log' or fn.lower() == 'errorlog.log':
                continue
            try:
                if (not os.path.exists(dp)) or os.path.getsize(sp) != os.path.getsize(dp) or fn == 'FreePlayProbe.dll':
                    shutil.copy2(sp, dp)
            except Exception:
                pass


def set_cfg(lines, name, val):
    hit = False; out = []
    for ln in lines:
        if re.match(r'^\s*' + re.escape(name) + r'\s*=', ln):
            out.append('%s = %s' % (name, val)); hit = True
        else:
            out.append(ln)
    if not hit:
        out.append('%s = %s' % (name, val))
    return out


def ensure_game_configured(game_dir, progress=None):
    """首次/修复：把 BepInEx + dotnet + 模组 DLL 安装到游戏目录，写入正式 cfg。"""
    log = progress or (lambda *a: None)
    if not is_game_dir(game_dir):
        raise RuntimeError('未找到 Nientum.exe，请选择正确的游戏目录: ' + str(game_dir))
    pay = payload_dir()
    if not pay:
        raise RuntimeError('便携版缺少 payload/game_mod 运行环境，无法自动配置')
    for item in ('BepInEx', 'dotnet'):
        src = os.path.join(pay, item); dst = os.path.join(game_dir, item)
        if not os.path.isdir(dst):
            log('安装 %s 运行环境…' % item)
            _copy_tree(src, dst)
        elif item == 'BepInEx':
            # 始终更新插件 DLL 与必要运行库
            _copy_tree(os.path.join(src, 'plugins'), os.path.join(dst, 'plugins'))
            for sub in ('core', 'interop', 'unity-libs', 'patchers'):
                if not os.path.isdir(os.path.join(dst, sub)) and os.path.isdir(os.path.join(src, sub)):
                    _copy_tree(os.path.join(src, sub), os.path.join(dst, sub))
    for f in ('winhttp.dll', 'doorstop_config.ini', '.doorstop_version'):
        sp = os.path.join(pay, f); dp = os.path.join(game_dir, f)
        if os.path.isfile(sp) and (not os.path.exists(dp)):
            shutil.copy2(sp, dp)
    # 确保插件 DLL 是最新版
    dll_src = os.path.join(pay, 'BepInEx', 'plugins', 'FreePlayProbe.dll')
    dll_dst = os.path.join(game_dir, 'BepInEx', 'plugins', 'FreePlayProbe.dll')
    if os.path.isfile(dll_src):
        os.makedirs(os.path.dirname(dll_dst), exist_ok=True)
        try:
            if (not os.path.exists(dll_dst)) or os.path.getsize(dll_src) != os.path.getsize(dll_dst) or True:
                if not os.path.exists(dll_dst) or abs(os.path.getmtime(dll_src) - os.path.getmtime(dll_dst)) > 1:
                    shutil.copy2(dll_src, dll_dst)
        except Exception:
            pass
    # 写入 cfg（保留现有其他设置，强制正式运行参数）
    cfg_path = os.path.join(game_dir, 'BepInEx', 'config', 'com.songworkshop.freeplayprobe.cfg')
    os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
    lines = DEFAULT_CFG.splitlines()
    lines = set_cfg(lines, 'ManifestPath', os.path.join(RUNTIME_DIR, 'manifest_runtime.json'))
    open(cfg_path, 'w', encoding='utf-8').write('\n'.join(lines) + '\n')
    log('游戏环境配置完成：' + game_dir)


def _write_raw(img, dst):
    """PIL RGBA → 探针 .rgba（int32 w,h + 自底向上 RGBA32）"""
    img = img.convert('RGBA')
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    import numpy as np
    arr = np.asarray(img, dtype=np.uint8)
    with open(dst, 'wb') as f:
        f.write(struct.pack('<ii', img.width, img.height))
        f.write(np.flipud(arr).tobytes())


def make_cover_raw(src, dst, max_side=1024, circle=True):
    img = Image.open(src).convert('RGBA')
    w, h = img.size
    if circle:
        size = min(max_side, 1024)
        s = min(w, h)
        img = img.crop(((w - s) // 2, (h - s) // 2, (w + s) // 2, (h + s) // 2)).resize((size, size), Image.LANCZOS)
        S = 4; N = size * S; art = img.resize((N, N), Image.LANCZOS); R = N // 2
        ring_w = max(2, int(round(size * 0.019))) * S
        ring = (246, 241, 230, 255)
        out = Image.new('RGBA', (N, N), (0, 0, 0, 0))
        ImageDraw.Draw(out).ellipse([0, 0, N - 1, N - 1], fill=ring)
        inner = R - ring_w
        mask = Image.new('L', (N, N), 0)
        ImageDraw.Draw(mask).ellipse([R - inner, R - inner, R + inner, R + inner], fill=255)
        out.paste(art, (0, 0), mask)
        img = out.resize((size, size), Image.LANCZOS)
    else:
        if max(w, h) > max_side:
            k = max_side / float(max(w, h))
            img = img.resize((max(1, int(w * k)), max(1, int(h * k))), Image.LANCZOS)
    _write_raw(img, dst)


def _material_raw(mid, dst_dir, cache):
    """保证素材 mid 有 raw 文件并复制到场景 fx 目录；返回是否成功。"""
    if mid in cache:
        return cache[mid]
    p = os.path.join(DATA, 'materials')
    e = scene_mod.material(mid)
    raw_src = ''
    if e:
        png = os.path.join(p, e['file'])
        cand = os.path.splitext(png)[0] + '.rgba'
        if os.path.exists(cand):
            raw_src = cand
        elif os.path.exists(png):
            im = Image.open(png).convert('RGBA')
            os.makedirs(dst_dir, exist_ok=True)
            raw_src = os.path.join(dst_dir, mid + '.rgba')
            _write_raw(im, raw_src)
    else:
        cand = os.path.join(p, 'fx', mid + '.rgba')
        if os.path.exists(cand):
            raw_src = cand
    if raw_src and os.path.exists(raw_src):
        dst = os.path.join(dst_dir, mid + '.rgba')
        os.makedirs(dst_dir, exist_ok=True)
        if os.path.abspath(raw_src) != os.path.abspath(dst):
            shutil.copy2(raw_src, dst)
        cache[mid] = True
        return True
    cache[mid] = False
    return False


def build_runtime_song(slot, meta, log):
    """把曲库一首歌转成运行时 raw / 场景文件，返回 runtime manifest 项。"""
    sid = meta['id']; sdir = library.song_dir(sid)
    slot_dir = os.path.join(RUNTIME_DIR, 'slot%d' % slot)
    if os.path.isdir(slot_dir):
        shutil.rmtree(slot_dir)
    os.makedirs(slot_dir, exist_ok=True)
    # 封面
    cover_src = os.path.join(sdir, 'cover.jpg')
    thumb_src = os.path.join(sdir, 'thumb.jpg')
    if not os.path.exists(thumb_src):
        thumb_src = cover_src
    cover_raw = os.path.join(slot_dir, 'cover.rgba')
    thumb_raw = os.path.join(slot_dir, 'thumb.rgba')
    if os.path.exists(cover_src):
        make_cover_raw(cover_src, cover_raw, 1024, True)
        make_cover_raw(thumb_src, thumb_raw, 512, False)
    # 场景
    scene = meta.get('scene') or {}
    bg_raw = ''; scene_json = ''; terrain_dir = ''
    if scene.get('mode') == 'official':
        # 官方原版场景：以 "official:<theme>" 标记写进 manifest 的 scene 字段（不写 scene.json）
        # 主题必须在自由演奏可用的 9 个官方主题内；旧曲库/分享包里的无效主题自动回退并同步重写谱面主题
        o = scene_mod.official_by_theme(scene.get('theme', 1))
        fixed_theme = int(o['theme']) if o else 1
        if o and o.get('fallback_from') is not None:
            try:
                from . import pipeline as _PL
                _PL._apply_chart_theme(sdir, fixed_theme)
                meta['scene'] = {'mode': 'official', 'theme': fixed_theme, 'name': o['name'],
                                 'name_en': o['name_en'], 'group': o['group']}
                library.save_meta(meta)
                print('[deploy] 官方主题 %s 不可用，已回退为 official:%d %s' % (o.get('fallback_from'), fixed_theme, o['name']))
            except Exception as e:
                print('[deploy] 回退官方主题失败: %s' % e)
        scene_json = 'official:%d' % fixed_theme
    else:
        sc = scene.get('config')
        if not sc:
            pid = scene.get('preset') or 'ocean_flower'
            sc = scene_mod.get_preset(pid)
        if sc:
            bg_id = sc.get('background', '')
            bgp = scene_mod.material_path(bg_id)
            if bgp:
                im = Image.open(bgp).convert('RGBA').resize((1680, 945), Image.LANCZOS)
                bg_raw = os.path.join(slot_dir, 'bg.rgba')
                _write_raw(im, bg_raw)
            # 场景层级 raw
            fx_dir = os.path.join(slot_dir, 'fx')
            os.makedirs(fx_dir, exist_ok=True)
            cache = {}
            used_layers = []
            for l in sc.get('layers', []):
                sid_spr = l.get('sprite')
                if not sid_spr:
                    continue
                if not _material_raw(sid_spr, fx_dir, cache):
                    log('⚠ 场景素材缺失，已跳过: ' + str(sid_spr))
                    continue
                used_layers.append(l)
            sc_copy = dict(sc); sc_copy['layers'] = used_layers
            scene_json = os.path.join(slot_dir, 'scene.json')
            with open(scene_json, 'w', encoding='utf-8') as f:
                json.dump(sc_copy, f, ensure_ascii=False, indent=1)
            # 地形
            tid = sc.get('terrain') or 'official_default'
            tdir = scene_mod.terrain_dir(tid)
            if tid != 'official_default' and os.path.isdir(tdir):
                terrain_dir = os.path.join(slot_dir, 'terrain')
                os.makedirs(terrain_dir, exist_ok=True)
                for fn in os.listdir(tdir):
                    if fn.endswith('.rgba'):
                        shutil.copy2(os.path.join(tdir, fn), os.path.join(terrain_dir, fn))
    # 结束动画帧：优先本曲自定义主角 → 玩家选定/自动匹配预设（不再每首都是岛村）
    end_dir = ''
    if meta.get('end_anim', True):
        ed = os.path.join(slot_dir, 'end')
        os.makedirs(ed, exist_ok=True)
        pid, src_end, _auto = end_anim.resolve_preset(meta, sdir)
        if not src_end or not end_anim.has_frames(src_end):
            src_end = os.path.join(TPL_DIR, 'end_anim')
        for fn in ('run_0.rgba', 'run_1.rgba', 'run_2.rgba', 'run_3.rgba', 'jump.rgba'):
            sp = os.path.join(src_end, fn)
            if os.path.exists(sp):
                shutil.copy2(sp, os.path.join(ed, fn))
            elif fn != 'jump.rgba' and os.path.exists(os.path.join(ed, 'run_0.rgba')):
                shutil.copy2(os.path.join(ed, 'run_0.rgba'), os.path.join(ed, fn))
        if os.path.exists(os.path.join(ed, 'run_0.rgba')):
            end_dir = ed
        log('结束动画主角：%s（%s）' % (end_anim.display_name(meta, sdir), pid))
    audio = os.path.join(sdir, 'audio.wav')
    if not os.path.exists(audio):
        raise RuntimeError('歌曲音频缺失: ' + audio)
    return {
        'slot': slot, 'key': BS.SLOT_NEW[slot], 'orig': dict(BS.SLOTS)[slot],
        'title': meta.get('title', 'Untitled'), 'artist': meta.get('artist', 'Unknown'),
        'diff0': int(meta.get('diff0', 5)), 'diff1': int(meta.get('diff1', 10)),
        'audio': audio, 'coverRaw': cover_raw if os.path.exists(cover_raw) else '',
        'coverThumbRaw': thumb_raw if os.path.exists(thumb_raw) else '',
        'bgRaw': bg_raw, 'scene': scene_json, 'duration': float(meta.get('duration', 0) or 0),
        'endAnim': 1 if end_dir else 0, 'endDir': end_dir,
    }


def _max_slots_setting():
    """读取槽位设置并重建 build_slots 槽位表（默认 2 安全隐藏槽；3~8 槽借用玩家勾选的官方曲目轨）。"""
    s = load_settings()
    try:
        n = int(s.get('max_slots', 2))
    except Exception:
        n = 2
    n = max(2, min(BS.MAX_EXPAND_SLOTS, n))
    extras = s.get('slot_borrow') or []
    try:
        BS.configure_slots(extras, n)
        return BS.MAX_SLOTS
    except Exception:
        try:
            BS.configure_slots([], 2, strict=False)
        except Exception:
            pass
        return BS.MAX_SLOTS


def deploy_active(active_ids=None, game_dir=None, progress=None, autostart=False, autostart_key='', start_diff=-1):
    """部署当前曲库激活列表（默认 2 首，可在槽位扩建中开启到 3 首）到游戏；返回 runtime 列表。"""
    log = progress or (lambda *a: None)
    t0 = time.time()
    if game_dir is None:
        game_dir = load_settings().get('game_dir', '')
    if not is_game_dir(game_dir):
        raise RuntimeError('未设置有效游戏目录')
    maxs = _max_slots_setting()
    if active_ids is not None:
        active_ids = list(active_ids)[:maxs]
        library.set_active(active_ids)
    else:
        active_ids = load_settings().get('active', [])[:maxs]
    ensure_game_configured(game_dir, log)
    songs = []
    for sid in active_ids:
        m = library.load_meta(sid)
        if m:
            songs.append(m)
    charts = {}; runtime = []
    for idx, m in enumerate(songs[:maxs]):
        slot = idx + 1
        log('准备槽位 %d：%s — %s' % (slot, m.get('title', ''), m.get('artist', '')))
        entry = build_runtime_song(slot, m, log)
        runtime.append(entry)
        cdir = library.song_dir(m['id'])
        charts[slot] = {0: open(os.path.join(cdir, 'chart_normal.bytes'), 'rb').read(),
                        1: open(os.path.join(cdir, 'chart_hard.bytes'), 'rb').read()}
    # bundle + catalog
    os.makedirs(RUNTIME_DIR, exist_ok=True)
    bundle_tmp = os.path.join(RUNTIME_DIR, 'bundle_slots.bundle')
    BS.build_bundle(charts, bundle_tmp)
    cat_dir = os.path.join(RUNTIME_DIR, '_cat_out')
    if os.path.isdir(cat_dir):
        shutil.rmtree(cat_dir)
    BS.write_catalogs(cat_dir)
    # 写入游戏 AA（先备份原始文件一次）
    aa = os.path.join(game_dir, 'Nientum_Data', 'StreamingAssets', 'aa')
    dst_bundle = os.path.join(aa, 'StandaloneWindows64', '332dd945e38773261e7e93ed462e0f49.bundle')
    dst_cat0 = os.path.join(aa, 'catalog.bin')
    dst_cat1 = os.path.join(aa, 'StandaloneWindows64', 'catalog_10143.bin')
    bak = os.path.join(DATA, 'backup_original')
    os.makedirs(bak, exist_ok=True)
    for srcb, dstb, nm in [(dst_bundle, None, '332dd945.bundle.orig'), (dst_cat0, None, 'catalog.bin.orig'), (dst_cat1, None, 'catalog_10143.bin.orig')]:
        bp = os.path.join(bak, nm)
        if os.path.exists(srcb) and not os.path.exists(bp):
            try:
                shutil.copy2(srcb, bp)
            except Exception:
                pass
    if not os.path.exists(os.path.join(bak, 'catalog.bin.orig')):
        # 保底：用自带原始资源当备份
        for fn in ('catalog.bin.orig', 'catalog_10143.bin.orig', '332dd945.bundle.orig'):
            sp = os.path.join(ORIG_BUNDLE_DIR, fn)
            if os.path.exists(sp):
                shutil.copy2(sp, os.path.join(bak, fn))
    shutil.copy2(bundle_tmp, dst_bundle)
    shutil.copy2(os.path.join(cat_dir, 'catalog.bin'), dst_cat0)
    shutil.copy2(os.path.join(cat_dir, 'catalog_10143.bin'), dst_cat1)
    # manifest
    manifest_path = os.path.join(RUNTIME_DIR, 'manifest_runtime.json')
    with open(manifest_path, 'w', encoding='utf-8') as f:
        json.dump({'songs': runtime}, f, ensure_ascii=False, indent=1)
    # cfg：确保正式参数；可选测试参数
    cfg_path = os.path.join(game_dir, 'BepInEx', 'config', 'com.songworkshop.freeplayprobe.cfg')
    lines = open(cfg_path, 'r', encoding='utf-8').read().splitlines()
    lines = set_cfg(lines, 'InjectClone', 'true')
    lines = set_cfg(lines, 'EnablePatches', 'true')
    lines = set_cfg(lines, 'MinimalPatches', 'true')
    lines = set_cfg(lines, 'CustomAudio', '')
    lines = set_cfg(lines, 'AutoStart', 'true' if autostart else 'false')
    lines = set_cfg(lines, 'ManifestPath', manifest_path)
    lines = set_cfg(lines, 'AutoStartKey', autostart_key or '')
    lines = set_cfg(lines, 'AutoScroll', 'false' if autostart else 'true')
    lines = set_cfg(lines, 'ScrollToId', '990001')
    lines = set_cfg(lines, 'StartDifficulty', str(int(start_diff)))
    open(cfg_path, 'w', encoding='utf-8').write('\n'.join(lines) + '\n')
    log('部署完成：%d 首，用时 %.1fs' % (len(runtime), time.time() - t0))
    return runtime


def set_test_overrides(game_dir, **kw):
    """调试/实机测试用：修改 cfg AutoStart/AutoStartKey/AutoScroll/NoDie/StartDifficulty。"""
    cfg_path = os.path.join(game_dir, 'BepInEx', 'config', 'com.songworkshop.freeplayprobe.cfg')
    lines = open(cfg_path, 'r', encoding='utf-8').read().splitlines()
    for k, v in kw.items():
        if v is None:
            continue
        if isinstance(v, bool):
            v = 'true' if v else 'false'
        lines = set_cfg(lines, k, v)
    open(cfg_path, 'w', encoding='utf-8').write('\n'.join(lines) + '\n')


def restore_game(game_dir):
    """恢复官方原始 catalog/bundle（撤销工坊部署）。"""
    bak = os.path.join(DATA, 'backup_original')
    aa = os.path.join(game_dir, 'Nientum_Data', 'StreamingAssets', 'aa')
    pairs = [(os.path.join(bak, 'catalog.bin.orig'), os.path.join(aa, 'catalog.bin')),
             (os.path.join(bak, 'catalog_10143.bin.orig'), os.path.join(aa, 'StandaloneWindows64', 'catalog_10143.bin')),
             (os.path.join(bak, '332dd945.bundle.orig'), os.path.join(aa, 'StandaloneWindows64', '332dd945e38773261e7e93ed462e0f49.bundle'))]
    for s, d in pairs:
        if os.path.exists(s):
            shutil.copy2(s, d)
    return True
