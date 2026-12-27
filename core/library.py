# -*- coding: utf-8 -*-
"""曲库数据管理"""
import os, json, time, uuid, shutil
from .paths import SONGS_DIR, load_settings, save_settings


def new_song_id(title='song'):
    return time.strftime('%Y%m%d_%H%M%S_') + uuid.uuid4().hex[:6]


def song_dir(sid):
    return os.path.join(SONGS_DIR, sid)


def meta_path(sid):
    return os.path.join(song_dir(sid), 'meta.json')


def load_meta(sid):
    p = meta_path(sid)
    if not os.path.exists(p):
        return None
    try:
        with open(p, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return None


def save_meta(meta):
    sid = meta['id']
    os.makedirs(song_dir(sid), exist_ok=True)
    with open(meta_path(sid), 'w', encoding='utf-8') as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)
    return meta


def list_songs():
    out = []
    if not os.path.isdir(SONGS_DIR):
        return out
    for name in os.listdir(SONGS_DIR):
        m = load_meta(name)
        if m:
            out.append(m)
    out.sort(key=lambda m: m.get('created', 0), reverse=True)
    return out


def delete_song(sid):
    p = song_dir(sid)
    if os.path.isdir(p):
        shutil.rmtree(p)
    s = load_settings()
    if sid in s.get('active', []):
        s['active'] = [x for x in s['active'] if x != sid]
        save_settings(s)


def set_active(ids):
    s = load_settings()
    s['active'] = list(ids)[:2]
    save_settings(s)
    return s['active']


def get_active():
    s = load_settings()
    out = []
    for sid in s.get('active', []):
        m = load_meta(sid)
        if m:
            out.append(m)
    return out


def rel_inside(sid, *parts):
    return os.path.join(song_dir(sid), *parts)