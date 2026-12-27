# -*- coding: utf-8 -*-
"""歌曲制作流水线：源文件分析 → 裁剪 → 封面 → 双难度谱面 → 场景 → 写入曲库"""
import os, json, shutil, time
from PIL import Image
from . import audio_meta as AM, chart as CH, scene as SM, library as LIB
from .paths import SONGS_DIR


def preview_source(src_path, tmp_dir):
    """读取标签/时长/内嵌封面（无则联网搜索/生成）；返回信息 dict，供向导展示。"""
    os.makedirs(tmp_dir, exist_ok=True)
    info = AM.probe(src_path)
    cover_tmp = os.path.join(tmp_dir, 'cover.jpg')
    thumb_tmp = os.path.join(tmp_dir, 'thumb.jpg')
    csrc = AM.prepare_cover(info, src_path, cover_tmp, thumb_tmp)
    info['cover_source'] = csrc
    info['cover_tmp'] = cover_tmp
    info['thumb_tmp'] = thumb_tmp
    info['src'] = src_path
    return info


def fetch_style_hint(title, artist):
    """联网补充风格 Genre（iTunes），用于自动场景判断。"""
    try:
        from urllib.parse import quote
        from urllib.request import Request, urlopen
        term = (str(artist).split('/')[0].strip() + ' ' + str(title)).strip()
        url = 'https://itunes.apple.com/search?term=' + quote(term) + '&entity=song&limit=3&country=jp'
        j = json.loads(urlopen(Request(url, headers={'User-Agent': 'Mozilla/5.0'}), timeout=6).read().decode('utf-8', 'ignore'))
        for r in j.get('results', []) or []:
            g = (r.get('primaryGenreName') or '') + ' ' + (r.get('collectionName') or '')
            if g.strip():
                return g.strip()
    except Exception:
        pass
    return ''


def analyze_style(meta, audio_wav, extra_text=''):
    """查找/结合歌曲风格（标签+联网 Genre+音频特征）→ 推荐场景。"""
    feats = CH.analyze_features(audio_wav)
    hint = fetch_style_hint(meta.get('title', ''), meta.get('artist', ''))
    ctx = ' '.join([meta.get('album', ''), meta.get('genre', ''), hint, extra_text])
    pid, reason, label, hits = SM.auto_pick_scene(meta.get('title', ''), meta.get('artist', ''), ctx, feats)
    return {'preset': pid, 'reason': reason, 'label': label, 'features': feats, 'style_hint': hint}


def _scene_meta(scene_spec):
    if not scene_spec:
        return {'mode': 'custom', 'preset': 'ocean_flower', 'name': '海底花海'}
    mode = scene_spec.get('mode')
    if mode == 'official':
        o = SM.official_by_theme(scene_spec.get('theme', 1))
        return {'mode': 'official', 'theme': o['theme'], 'name': o['name'], 'name_en': o['name_en'], 'group': o['group']}
    if mode == 'custom' and scene_spec.get('config'):
        cfg = scene_spec['config']
        sc = SM.save_user_scene(cfg) if not scene_spec.get('scene_id') else cfg
        return {'mode': 'custom', 'scene_id': sc.get('id'), 'name': sc.get('name', '自定义场景'), 'config': sc}
    pid = scene_spec.get('preset', 'ocean_flower')
    pr = SM.get_preset(pid) or SM.get_preset('ocean_flower')
    return {'mode': 'custom', 'preset': pr.get('id'), 'name': pr.get('name', pid), 'config': pr}


def _apply_chart_theme(sdir, theme):
    for diff in ('normal', 'hard'):
        p = os.path.join(sdir, 'chart_%s.bytes' % diff)
        if not os.path.exists(p):
            continue
        try:
            doc = CH.ChartDoc(p)
            changed = False
            for it in doc.skeleton:
                if str(it.get('__class__', '')).endswith('CRAFormatDataFFChangeTheme'):
                    it['eFFTheme'] = {'__class__': 'FormatLiora.EFFTheme', 'value__': int(theme)}
                    changed = True
            if changed:
                doc.save(p)
        except Exception:
            pass


def create_song(src_path, info, start=None, end=None, scene_spec=None, end_anim=True, progress=None, style_text='',
                target_normal=5, target_hard=11):
    """按向导选择生成一首完整曲目并入库。start/end 为原曲秒数（None=全曲）。
    target_normal / target_hard：玩家选择的 Normal(3~8) / Hard(9~15) 目标等级；跑道与谱面同步生成。"""
    log = progress or (lambda *a: None)
    t0 = time.time()
    sid = LIB.new_song_id(info.get('title', 'song'))
    sdir = LIB.song_dir(sid)
    os.makedirs(sdir, exist_ok=True)
    meta = {
        'id': sid, 'title': info.get('title') or 'Untitled', 'artist': info.get('artist') or 'Unknown',
        'album': info.get('album', ''), 'genre': info.get('genre', ''), 'created': time.time(),
        'source_name': os.path.basename(src_path), 'cover_source': info.get('cover_source', 'generated'),
        'orig_duration': round(float(info.get('duration') or 0), 3),
        'crop': None if (start is None and end is None) else {'start': round(float(start or 0), 3), 'end': round(float(end if end is not None else info.get('duration', 0)), 3)},
        'end_anim': bool(end_anim), 'style_text': style_text or '',
    }
    # 封面
    cover_dst = os.path.join(sdir, 'cover.jpg'); thumb_dst = os.path.join(sdir, 'thumb.jpg')
    if info.get('cover_tmp') and os.path.exists(info.get('cover_tmp')):
        shutil.copy2(info['cover_tmp'], cover_dst)
        if info.get('thumb_tmp') and os.path.exists(info['thumb_tmp']):
            shutil.copy2(info['thumb_tmp'], thumb_dst)
        else:
            AM.make_square(cover_dst, thumb_dst, 320)
    else:
        AM.prepare_cover(meta, src_path, cover_dst, thumb_dst)
    # 保留一份原曲（分享/重做）
    try:
        ext = os.path.splitext(src_path)[1].lower() or '.mp3'
        shutil.copy2(src_path, os.path.join(sdir, 'original' + ext))
    except Exception:
        pass
    log('转码与裁剪音频…')
    wav_path = os.path.join(sdir, 'audio.wav')
    dur = AM.convert_audio(src_path, wav_path, start=start, end=end)
    meta['duration'] = round(dur, 3)
    # 场景
    smeta = _scene_meta(scene_spec)
    meta['scene'] = smeta
    theme = int(smeta['theme']) if smeta.get('mode') == 'official' else 1
    # 谱面：Normal + Hard（按玩家目标等级分别生成，跑道同步生成）
    res = CH.generate_pair(wav_path, sdir, meta['title'], theme=theme, progress=log,
                           target_normal=target_normal, target_hard=target_hard)
    meta['target_levels'] = {'normal': int(target_normal), 'hard': int(target_hard)}
    meta['bpm'] = res['features'].get('bpm', 120.0)
    meta['features'] = res['features']
    meta['diff0'] = int(res['normal'].get('level', 6))
    meta['diff1'] = int(res['hard'].get('level', 12))
    meta['stats'] = {}
    for diff in ('normal', 'hard'):
        st = dict(res[diff]); st.pop('path', None)
        st.pop('refine', None)
        meta['stats'][diff] = st
    log('生成编辑器波形/卡点数据…')
    try:
        CH.build_wave_cache(wav_path, os.path.join(sdir, 'wave.json'))
    except Exception as e:
        log('波形缓存生成失败: ' + str(e))
    # 场景预览图
    try:
        if smeta.get('mode') == 'official':
            prev_im = _official_preview(smeta)
            prev_im.save(os.path.join(sdir, 'scene_preview.jpg'), quality=88)
            meta['scene_preview'] = 'scene_preview.jpg'
        else:
            prev = SM.render_preview(smeta.get('config') or SM.get_preset(smeta.get('preset')), os.path.join(sdir, 'scene_preview.jpg'))
            meta['scene_preview'] = os.path.basename(prev)
    except Exception as e:
        log('场景预览生成失败（不影响游戏内）: ' + str(e))
    LIB.save_meta(meta)
    log('入库完成：%s — %s（%.1fs，Normal Lv.%d / Hard Lv.%d）' % (meta['title'], meta['artist'], time.time() - t0, meta['diff0'], meta['diff1']))
    return meta


def _official_preview(smeta):
    from PIL import ImageDraw
    from .scene import _font
    W, H = 960, 540
    pal = {0: ((48, 52, 82), (156, 148, 182)), 1: ((36, 86, 62), (150, 206, 140)), 2: ((100, 72, 104), (232, 176, 204)),
           3: ((42, 62, 92), (180, 200, 224)), 4: ((112, 72, 96), (244, 194, 214)), 5: ((78, 106, 120), (248, 224, 204)),
           6: ((26, 30, 64), (224, 156, 110)), 7: ((40, 62, 54), (110, 150, 130)), 8: ((90, 30, 22), (246, 140, 72)),
           9: ((32, 68, 100), (180, 228, 250)), 10: ((100, 92, 132), (244, 228, 196)), 11: ((140, 42, 54), (255, 214, 120)),
           12: ((52, 28, 70), (240, 170, 200)), 13: ((58, 52, 48), (214, 154, 72)), 14: ((18, 22, 56), (150, 160, 255)),
           15: ((62, 16, 16), (255, 116, 60)), 16: ((44, 44, 44), (220, 220, 220)), 17: ((40, 48, 84), (200, 190, 230)),
           18: ((26, 54, 72), (190, 230, 240))}
    c0, c1 = pal.get(int(smeta.get('theme', 1)), ((36, 66, 58), (150, 196, 164)))
    im = Image.new('RGB', (W, H), c0)
    px = im.load()
    for y in range(H):
        t = y / float(H)
        for x in range(W):
            px[x, y] = (int(c0[0] * (1 - t) + c1[0] * t), int(c0[1] * (1 - t) + c1[1] * t), int(c0[2] * (1 - t) + c1[2] * t))
    d = ImageDraw.Draw(im, 'RGBA')
    for i in range(9):
        d.ellipse([80 + i * 94, 300 - (i % 3) * 32, 220 + i * 94, 460 - (i % 3) * 32], fill=(c1[0], c1[1], c1[2], 70))
    d.rectangle([0, 400, W, 500], fill=(c0[0] // 2, c0[1] // 2, c0[2] // 2, 180))
    d.text((48, 54), '官方原版场景', font=_font(34, True), fill=(255, 255, 255))
    d.text((48, 108), smeta.get('name', ''), font=_font(48, True), fill=(255, 255, 255))
    d.text((48, 176), '%s · Theme %d' % (smeta.get('name_en', ''), int(smeta.get('theme', 1))), font=_font(24), fill=(255, 255, 255))
    return im


def set_song_scene(sid, scene_spec, progress=None):
    log = progress or (lambda *a: None)
    meta = LIB.load_meta(sid)
    if not meta:
        raise RuntimeError('song not found')
    sdir = LIB.song_dir(sid)
    smeta = _scene_meta(scene_spec)
    meta['scene'] = smeta
    if smeta.get('mode') == 'official':
        _apply_chart_theme(sdir, smeta.get('theme', 1))
    try:
        if smeta.get('mode') == 'official':
            prev = _official_preview(smeta)
            prev.save(os.path.join(sdir, 'scene_preview.jpg'), quality=88)
        else:
            SM.render_preview(smeta.get('config') or SM.get_preset(smeta.get('preset')), os.path.join(sdir, 'scene_preview.jpg'))
        meta['scene_preview'] = 'scene_preview.jpg'
    except Exception as e:
        log('场景预览失败: ' + str(e))
    LIB.save_meta(meta)
    log('场景已更新：' + smeta.get('name', ''))
    return meta


def refresh_song_stats(sid):
    meta = LIB.load_meta(sid)
    if not meta:
        return None
    sdir = LIB.song_dir(sid)
    for diff in ('normal', 'hard'):
        p = os.path.join(sdir, 'chart_%s.bytes' % diff)
        if os.path.exists(p):
            ins = CH.inspect_chart(p)
            ins['bpm'] = ins.get('bpm') or meta.get('bpm', 120)
            ins['duration'] = ins.get('duration') or meta.get('duration', 0)
            ins['level'] = CH.calc_level(ins, diff)
            meta.setdefault('stats', {})[diff] = ins
            if diff == 'normal': meta['diff0'] = ins['level']
            else: meta['diff1'] = ins['level']
            if ins.get('bpm'): meta['bpm'] = ins.get('bpm')
    LIB.save_meta(meta)
    return meta