# -*- coding: utf-8 -*-
"""分享包 .nswpack：把一首/多首自制曲（音频、双难度谱面、封面、场景、素材）打包，别人导入即可游玩"""
import os, json, zipfile, time, shutil, tempfile, hashlib
from .paths import EXPORT_DIR, SONGS_DIR, MAT_DIR, load_settings, save_settings
from . import library, scene as scene_mod

PACK_EXT = '.nswpack'


def _collect_materials(metas):
    ids = set()
    for m in metas:
        sc = (m.get('scene') or {})
        cfg = sc.get('config')
        if not cfg and sc.get('preset'):
            cfg = scene_mod.get_preset(sc.get('preset'))
        if not cfg:
            continue
        bg = cfg.get('background')
        if bg: ids.add(bg)
        terr = cfg.get('terrain')
        if terr: ids.add(terr)
        for l in cfg.get('layers', []):
            if l.get('sprite'): ids.add(l['sprite'])
    out = []
    for mid in sorted(ids):
        e = scene_mod.material(mid)
        if not e:
            continue
        # 只带自定义素材 + 必要小贴图；内置素材目标软件已有，但带上也无妨（体积小）
        p = os.path.join(MAT_DIR, e['file'])
        if os.path.exists(p):
            out.append((e, p, os.path.splitext(p)[0] + '.rgba'))
    return out


def export_pack(song_ids, out_path=None, progress=None):
    log = progress or (lambda *a: None)
    metas = []
    for sid in song_ids:
        m = library.load_meta(sid)
        if m:
            metas.append(m)
    if not metas:
        raise RuntimeError('没有可导出的歌曲')
    if out_path is None:
        safe = ''.join(ch if ch not in '\\/:*?"<>|' else '_' for ch in (metas[0].get('title') or 'song'))
        out_path = os.path.join(EXPORT_DIR, '%s%s' % (safe, PACK_EXT))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    mats = _collect_materials(metas)
    pak_meta = {'format': 'nswpack', 'version': 1, 'app': 'Nientum曲工坊', 'exported_at': time.strftime('%Y-%m-%d %H:%M:%S'),
                'songs': [{'id': m['id'], 'title': m.get('title'), 'artist': m.get('artist')} for m in metas],
                'materials': [e for e, _, _ in mats]}
    # 分享者若开启了自定义扩建槽位（3~8 槽），把槽位设置随包带过去，接收方导入后可一起玩超过 2 首
    _s = load_settings()
    try:
        _sn = max(2, min(8, int(_s.get('max_slots', 2) or 2)))
    except Exception:
        _sn = 2
    _sb = [x for x in (_s.get('slot_borrow') or []) if x]
    slot_setup = {'max_slots': 2, 'slot_borrow': []}
    if _sn > 2 and len(_sb) == _sn - 2:
        slot_setup = {'max_slots': _sn, 'slot_borrow': _sb}
    pak_meta['slot_setup'] = slot_setup
    with zipfile.ZipFile(out_path, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        z.writestr('pack.json', json.dumps(pak_meta, ensure_ascii=False, indent=1))
        for m in metas:
            sid = m['id']; sd = library.song_dir(sid)
            log('打包歌曲：%s — %s' % (m.get('title'), m.get('artist')))
            for root, dirs, files in os.walk(sd):
                for fn in files:
                    fp = os.path.join(root, fn)
                    rel = os.path.relpath(fp, sd).replace('\\', '/')
                    if rel == 'meta.json':
                        mm = dict(m)
                        # 记录分享包来源，不含本机绝对路径（保留文件名相对约定）
                        z.writestr('songs/%s/meta.json' % sid, json.dumps(mm, ensure_ascii=False, indent=1))
                    elif fn.lower().endswith(('.mp3', '.flac', '.m4a', '.ogg')) and os.path.exists(os.path.join(sd, 'audio.wav')):
                        continue  # 已转成 audio.wav，原始无损源不必重复带
                    else:
                        z.write(fp, 'songs/%s/%s' % (sid, rel))
        for e, png, raw in mats:
            if e.get('category') == 'terrains':
                # 跑道素材是整套目录（fill/top/side/corner 多张贴图），整目录收进分享包
                tdir = os.path.dirname(png)
                if os.path.isdir(tdir):
                    for tr, _td, tfs in os.walk(tdir):
                        for tf in tfs:
                            rel = os.path.relpath(os.path.join(tr, tf), tdir).replace('\\', '/')
                            z.write(os.path.join(tr, tf), 'materials/terrains/%s/%s' % (e['id'], rel))
                continue
            z.write(png, 'materials/%s/%s.png' % (e['category'], e['id']))
            if os.path.exists(raw):
                z.write(raw, 'materials/%s/%s.rgba' % (e['category'], e['id']))
            th = os.path.splitext(png)[0] + '_thumb.jpg'
            if os.path.exists(th):
                z.write(th, 'materials/%s/%s_thumb.jpg' % (e['category'], e['id']))
    log('分享包已生成：%s（%.1f MB）' % (out_path, os.path.getsize(out_path) / 1048576.0))
    return out_path


def import_pack(pack_path, progress=None):
    log = progress or (lambda *a: None)
    imported = []
    with tempfile.TemporaryDirectory() as td:
        with zipfile.ZipFile(pack_path, 'r') as z:
            names = z.namelist()
            if 'pack.json' not in names:
                raise RuntimeError('不是有效的曲工坊分享包（缺少 pack.json）')
            pak = json.loads(z.read('pack.json').decode('utf-8'))
            if pak.get('format') != 'nswpack':
                raise RuntimeError('分享包格式不受支持')
            z.extractall(td)
        # 导入素材
        m_added = 0
        mpath = os.path.join(td, 'materials')
        man = scene_mod.load_manifest()
        have = set(e.get('id') for e in man.get('entries', []))
        new_entries = []
        if os.path.isdir(mpath):
            for e in pak.get('materials', []):
                cat = e.get('category'); mid = e.get('id')
                if not cat or not mid:
                    continue
                if cat == 'terrains':
                    sdir_t = os.path.join(mpath, 'terrains', mid)
                    if not os.path.isdir(sdir_t):
                        continue
                    ddir_t = os.path.join(MAT_DIR, 'terrains', mid)
                    os.makedirs(ddir_t, exist_ok=True)
                    for tr, _td, tfs in os.walk(sdir_t):
                        rel = os.path.relpath(tr, sdir_t)
                        ot = ddir_t if rel == '.' else os.path.join(ddir_t, rel)
                        os.makedirs(ot, exist_ok=True)
                        for tf in tfs:
                            shutil.copy2(os.path.join(tr, tf), os.path.join(ot, tf))
                    if mid not in have:
                        new_entries.append(e); have.add(mid); m_added += 1
                    continue
                src_png = os.path.join(mpath, cat, mid + '.png')
                if not os.path.exists(src_png):
                    continue
                dst_dir = os.path.join(MAT_DIR, cat); os.makedirs(dst_dir, exist_ok=True)
                shutil.copy2(src_png, os.path.join(dst_dir, mid + '.png'))
                src_raw = os.path.join(mpath, cat, mid + '.rgba')
                if os.path.exists(src_raw):
                    shutil.copy2(src_raw, os.path.join(dst_dir, mid + '.rgba'))
                src_th = os.path.join(mpath, cat, mid + '_thumb.jpg')
                if os.path.exists(src_th):
                    shutil.copy2(src_th, os.path.join(dst_dir, mid + '_thumb.jpg'))
                if mid not in have:
                    new_entries.append(e); have.add(mid); m_added += 1
        if new_entries:
            man['entries'] = man.get('entries', []) + new_entries
            scene_mod.save_manifest(man)
        # 导入歌曲
        sroot = os.path.join(td, 'songs')
        for sid in sorted(os.listdir(sroot)) if os.path.isdir(sroot) else []:
            src_dir = os.path.join(sroot, sid)
            mp = os.path.join(src_dir, 'meta.json')
            if not os.path.exists(mp):
                continue
            m = json.loads(open(mp, 'r', encoding='utf-8').read())
            new_id = sid
            if os.path.exists(library.song_dir(new_id)):
                new_id = library.new_song_id(m.get('title', 'song'))
            dst = library.song_dir(new_id)
            os.makedirs(dst, exist_ok=True)
            for root, dirs, files in os.walk(src_dir):
                rel = os.path.relpath(root, src_dir)
                tgt = dst if rel == '.' else os.path.join(dst, rel)
                os.makedirs(tgt, exist_ok=True)
                for fn in files:
                    if fn == 'meta.json':
                        continue
                    shutil.copy2(os.path.join(root, fn), os.path.join(tgt, fn))
            m['id'] = new_id
            m['imported_at'] = time.time()
            m['from_pack'] = os.path.basename(pack_path)
            if not m.get('created'):
                m['created'] = time.time()
            library.save_meta(m)
            imported.append(m)
            log('导入歌曲：%s — %s' % (m.get('title'), m.get('artist')))
        # 分享包携带的扩建槽位设置：仅在需要同时装 >2 首时应用（要求借用曲目数与槽位数匹配）
        if imported and len(imported) > 2:
            ss = pak.get('slot_setup') or {}
            try:
                sn = max(2, min(8, int(ss.get('max_slots', 2) or 2)))
            except Exception:
                sn = 2
            sb = [x for x in (ss.get('slot_borrow') or []) if x]
            if sn > 2 and len(sb) == sn - 2:
                s2 = load_settings(); s2['max_slots'] = sn; s2['slot_borrow'] = sb
                save_settings(s2)
                log('已应用分享包扩建槽位设置：%d 个槽位（借用 %d 首官方曲目，可随时在「🧩 槽位」恢复 2 槽）' % (sn, len(sb)))
            else:
                log('提示：分享包含 %d 首歌曲但未携带有效扩建槽位设置；本机按 2 槽处理，可分次装入或在「🧩 槽位」手动扩建。' % len(imported))
        log('分享包导入完成：%d 首歌曲，%d 个新素材' % (len(imported), m_added))
    return imported