# -*- coding: utf-8 -*-
"""路径、环境与设置"""
import os, sys, json, shutil, platform, subprocess

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_BUNDLED_DATA = os.path.join(APP_ROOT, 'data')


def _is_writable_dir(d):
    try:
        os.makedirs(d, exist_ok=True)
        t = os.path.join(d, '.nsw_write_test')
        with open(t, 'w', encoding='utf-8') as f:
            f.write('ok')
        os.remove(t)
        return True
    except Exception:
        return False


def _pick_data_dir():
    """便携优先：软件目录下 data 可写则直接用；若软件放在只读位置（如 Program Files），
    自动回退到 %LOCALAPPDATA%\\Nientum曲工坊\\data，并把随包素材复制过去。"""
    env = os.environ.get('NSW_DATA_DIR', '')
    if env:
        return os.path.abspath(env)
    cand = _BUNDLED_DATA
    if _is_writable_dir(cand):
        return cand
    local = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~')
    alt = os.path.join(local, 'Nientum曲工坊', 'data')
    try:
        os.makedirs(alt, exist_ok=True)
        for sub in ('materials', 'templates', 'orig_bundle'):
            src = os.path.join(_BUNDLED_DATA, sub)
            dst = os.path.join(alt, sub)
            if os.path.isdir(src) and not os.path.isdir(dst):
                shutil.copytree(src, dst)
    except Exception:
        pass
    return alt


DATA = _pick_data_dir()
LIB_DIR = os.path.join(DATA, 'library')
SONGS_DIR = os.path.join(LIB_DIR, 'songs')
SCENES_DIR = os.path.join(LIB_DIR, 'scenes')
MAT_DIR = os.path.join(DATA, 'materials')
TPL_DIR = os.path.join(DATA, 'templates')
PRESET_DIR = os.path.join(TPL_DIR, 'scenes')
RUNTIME_DIR = os.path.join(DATA, 'runtime')
EXPORT_DIR = os.path.join(DATA, 'exports')
ORIG_BUNDLE_DIR = os.path.join(DATA, 'orig_bundle')
SETTINGS_PATH = os.path.join(DATA, 'settings.json')
ENGINE_DIR = os.path.join(APP_ROOT, 'engine')
if ENGINE_DIR not in sys.path:
    sys.path.insert(0, ENGINE_DIR)

for _d in (DATA, LIB_DIR, SONGS_DIR, SCENES_DIR, MAT_DIR, TPL_DIR, RUNTIME_DIR, EXPORT_DIR, ORIG_BUNDLE_DIR):
    try:
        os.makedirs(_d, exist_ok=True)
    except Exception:
        pass


def find_tool(name):
    env = os.environ.get('NSW_' + name.upper(), '')
    exe = name + '.exe' if platform.system() == 'Windows' else name
    cands = [env, os.path.join(APP_ROOT, 'tools', 'ffmpeg', exe),
             os.path.join(APP_ROOT, 'tools', exe),
             r'C:\ffmpeg\bin' + '\\' + exe]
    w = shutil.which(name)
    if w:
        cands.append(w)
    for p in cands:
        if p and os.path.isfile(p):
            return p
    return exe


FFMPEG = find_tool('ffmpeg')
FFPROBE = find_tool('ffprobe')
os.environ.setdefault('NSW_FFMPEG', FFMPEG)

DEFAULT_SETTINGS = {
    'game_dir': '',
    'active': [],          # 装入游戏当前两槽的歌曲 id，按槽位 1,2 顺序
    'last_import_dir': '',
    'editor_subdiv': 4,
}


def load_settings():
    s = dict(DEFAULT_SETTINGS)
    try:
        if os.path.exists(SETTINGS_PATH):
            with open(SETTINGS_PATH, 'r', encoding='utf-8') as f:
                s.update(json.load(f))
    except Exception:
        pass
    return s


def save_settings(s):
    os.makedirs(DATA, exist_ok=True)
    with open(SETTINGS_PATH, 'w', encoding='utf-8') as f:
        json.dump(s, f, ensure_ascii=False, indent=1)


def is_game_dir(p):
    return bool(p) and os.path.isfile(os.path.join(p, 'Nientum.exe'))


def detect_game_dir():
    s = load_settings()
    if is_game_dir(s.get('game_dir')):
        return s['game_dir']
    env = os.environ.get('NSW_GAME_DIR', '')
    if is_game_dir(env):
        return env
    cands = []
    # Steam 注册表 + libraryfolders.vdf
    try:
        import winreg
        for hive, key in [(winreg.HKEY_CURRENT_USER, r'Software\Valve\Steam'),
                          (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\WOW6432Node\Valve\Steam')]:
            try:
                with winreg.OpenKey(hive, key) as k:
                    val, _ = winreg.QueryValueEx(k, 'SteamPath' if hive == winreg.HKEY_CURRENT_USER else 'InstallPath')
                    val = val.replace('/', '\\')
                    cands.append(os.path.join(val, 'steamapps', 'common', 'Liora'))
                    vdf = os.path.join(val, 'steamapps', 'libraryfolders.vdf')
                    if os.path.isfile(vdf):
                        txt = open(vdf, 'r', encoding='utf-8', errors='ignore').read()
                        import re
                        for m in re.finditer(r'"path"\s*"([^"]+)"', txt):
                            cands.append(os.path.join(m.group(1).replace('\\\\', '\\'), 'steamapps', 'common', 'Liora'))
            except Exception:
                pass
    except Exception:
        pass
    for letter in 'CDEFGHIJKLMNOPQRSTUVWXYZ':
        cands.append(letter + r':\steamapps\common\Liora')
        cands.append(letter + r':\SteamLibrary\steamapps\common\Liora')
        cands.append(letter + r':\Games\Liora')
    for c in cands:
        if is_game_dir(c):
            s['game_dir'] = c
            save_settings(s)
            return c
    return ''


def _find_steam_exe():
    cands = []
    try:
        import winreg
        for hive, key, name in [(winreg.HKEY_CURRENT_USER, r'Software\Valve\Steam', 'SteamPath'),
                                (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\WOW6432Node\Valve\Steam', 'InstallPath'),
                                (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Valve\Steam', 'InstallPath')]:
            try:
                with winreg.OpenKey(hive, key) as k:
                    val, _ = winreg.QueryValueEx(k, name)
                    cands.append(os.path.join(val.replace('/', '\\'), 'steam.exe'))
            except Exception:
                pass
    except Exception:
        pass
    gd = load_settings().get('game_dir', '')
    if gd:
        p = os.path.abspath(gd)
        for _ in range(4):
            p = os.path.dirname(p)
            cands.append(os.path.join(p, 'steam.exe'))
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return ''


def launch_game(game_dir=''):
    """通过 Steam 启动正版 Nientum（直接运行 Nientum.exe 会因 SteamAPI 初始化失败黑屏）。
    返回 (ok, 启动方式说明)。"""
    steam = _find_steam_exe()
    if steam:
        try:
            subprocess.Popen([steam, '-applaunch', '2725250'], close_fds=True)
            return True, steam
        except Exception:
            pass
    try:
        os.startfile('steam://rungameid/2725250')
        return True, 'steam://rungameid/2725250'
    except Exception:
        pass
    if game_dir:
        exe = os.path.join(game_dir, 'Nientum.exe')
        if os.path.isfile(exe):
            try:
                os.startfile(exe)
                return True, exe
            except Exception:
                pass
    return False, ''


def payload_dir():
    for p in (os.path.join(APP_ROOT, 'payload', 'game_mod'), os.path.join(DATA, 'payload', 'game_mod')):
        if os.path.isdir(p):
            return p
    return ''


def mod_dll_path():
    for p in (os.path.join(APP_ROOT, 'payload', 'FreePlayProbe.dll'),
              os.path.join(DATA, 'payload', 'FreePlayProbe.dll'),
              os.path.join(APP_ROOT, 'payload', 'game_mod', 'BepInEx', 'plugins', 'FreePlayProbe.dll')):
        if os.path.isfile(p):
            return p
    return ''