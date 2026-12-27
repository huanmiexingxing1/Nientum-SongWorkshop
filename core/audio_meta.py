# -*- coding: utf-8 -*-
"""音频元数据、内嵌封面、搜索/生成封面、裁剪转 WAV、波形"""
import os, json, subprocess, shutil, hashlib, math, wave, re
from urllib.parse import quote
from urllib.request import Request, urlopen
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from .paths import FFMPEG, FFPROBE

AUDIO_EXTS = ('.mp3', '.wav', '.flac', '.m4a', '.ogg', '.aac', '.wma', '.opus')


def _run(cmd, timeout=120):
    try:
        return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    except Exception as e:
        class R:
            returncode = -1
            stdout = b''
            stderr = str(e).encode('utf-8', 'ignore')
        return R()


def fmt_time(sec):
    sec = max(0, int(round(sec or 0)))
    return '%d:%02d' % (sec // 60, sec % 60)


def parse_filename(path):
    base = os.path.splitext(os.path.basename(path))[0]
    parts = re.split(r'\s+[-–—－]\s+', base, maxsplit=1)
    if len(parts) == 2:
        artist, title = parts[0].strip(), parts[1].strip()
    else:
        title, artist = base.strip(), ''
    artist = re.sub(r'\s*[/／,，]\s*', ' / ', artist)
    try:
        artist = re.sub(r'\s*[/／,，]\s*', ' / ', artist)
    except Exception:
        pass
    return title, artist


def probe(path):
    info = {'title': '', 'artist': '', 'album': '', 'date': '', 'duration': 0.0, 'has_picture': False}
    r = _run([FFPROBE, '-v', 'error', '-show_entries',
              'format=duration:format_tags=title,artist,album,date,genre',
              '-show_entries', 'stream=codec_type,codec_name,width,height',
              '-of', 'json', path], timeout=30)
    try:
        j = json.loads(r.stdout.decode('utf-8', 'ignore'))
        fmt = j.get('format', {})
        tags = fmt.get('tags', {}) or {}
        for k, v in tags.items():
            lk = k.lower()
            if lk == 'title': info['title'] = str(v).strip()
            elif lk == 'artist': info['artist'] = str(v).strip()
            elif lk == 'album': info['album'] = str(v).strip()
            elif lk == 'date': info['date'] = str(v).strip()
            elif lk == 'genre': info['genre'] = str(v).strip()
        try: info['duration'] = float(fmt.get('duration', 0) or 0)
        except Exception: pass
        for st in j.get('streams', []) or []:
            if st.get('codec_type') == 'video':
                info['has_picture'] = True
    except Exception:
        pass
    ft, fa = parse_filename(path)
    if not info['title']: info['title'] = ft
    if not info['artist']: info['artist'] = fa
    info['artist'] = re.sub(r'\s*[/／,，]\s*', ' / ', info['artist'] or '')
    return info


def extract_embedded_cover(path, dst_jpg):
    os.makedirs(os.path.dirname(dst_jpg), exist_ok=True)
    r = _run([FFMPEG, '-y', '-v', 'error', '-i', path, '-map', '0:v:0', '-frames:v', '1', '-q:v', '2', dst_jpg], timeout=60)
    return r.returncode == 0 and os.path.isfile(dst_jpg) and os.path.getsize(dst_jpg) > 1000


def search_cover_itunes(title, artist, dst_jpg, timeout=7):
    """联网从 iTunes Search API 找专辑封面；失败返回 False。"""
    try:
        term = (artist.split('/')[0].strip() + ' ' + title).strip()
        url = 'https://itunes.apple.com/search?term=' + quote(term) + '&entity=song&limit=8&country=jp'
        req = Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        raw = urlopen(req, timeout=timeout).read()
        j = json.loads(raw.decode('utf-8', 'ignore'))
        results = j.get('results', []) or []
        best = None
        for it in results:
            art = it.get('artworkUrl100') or it.get('artworkUrl60') or ''
            if not art:
                continue
            tn = (it.get('trackName') or '').lower()
            an = (it.get('artistName') or '').lower()
            score = 0
            if title.lower() in tn or tn in title.lower(): score += 4
            if artist and (artist.split('/')[0].strip().lower() in an): score += 2
            if it.get('collectionName'): score += 1
            if best is None or score > best[0]:
                best = (score, art)
        if best:
            art_url = re.sub(r'/\d+x\d+bb\.(jpg|png)$', '/600x600bb.\\1', best[1])
            data = urlopen(Request(art_url, headers={'User-Agent': 'Mozilla/5.0'}), timeout=timeout).read()
            if len(data) > 3000:
                with open(dst_jpg, 'wb') as f:
                    f.write(data)
                return True
    except Exception:
        pass
    return False


def _font(size, bold=True):
    for p in ([r'C:\Windows\Fonts\msyhbd.ttc', r'C:\Windows\Fonts\msyh.ttc'] if bold else [r'C:\Windows\Fonts\msyh.ttc']) + \
             [r'C:\Windows\Fonts\YuGothB.ttc', r'C:\Windows\Fonts\meiryo.ttc', r'C:\Windows\Fonts\arialbd.ttf']:
        if os.path.isfile(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()


def generate_random_cover(title, artist, dst_jpg):
    """没有内嵌封面且搜索失败：生成一张与曲名风格统一的随机艺术封面（不重复）。"""
    seed = int(hashlib.md5((title + '|' + artist).encode('utf-8')).hexdigest()[:8], 16)
    palettes = [
        ((26, 48, 92), (86, 156, 214), (238, 246, 255)),
        ((52, 28, 78), (186, 96, 170), (255, 232, 246)),
        ((18, 62, 66), (108, 196, 178), (240, 255, 248)),
        ((84, 40, 38), (232, 144, 98), (255, 240, 220)),
        ((24, 30, 48), (110, 126, 210), (228, 236, 255)),
        ((66, 44, 28), (214, 168, 92), (255, 246, 226)),
    ]
    c0, c1, ink = palettes[seed % len(palettes)]
    W = H = 640
    img = Image.new('RGB', (W, H), c0)
    px = img.load()
    for y in range(H):
        for x in range(W):
            t = y / float(H)
            px[x, y] = (int(c0[0] * (1 - t) + c1[0] * t), int(c0[1] * (1 - t) + c1[1] * t), int(c0[2] * (1 - t) + c1[2] * t))
    # 光晕
    glow = Image.new('RGB', (W, H), (0, 0, 0))
    gd = ImageDraw.Draw(glow)
    for i in range(7):
        r = int(90 + (seed >> (i * 3)) % 180)
        cx = 120 + (seed * (i + 3) * 37) % 420
        cy = 100 + (seed * (i + 5) * 53) % 420
        gd.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(ink[0] // 3, ink[1] // 3, ink[2] // 3))
    glow = glow.filter(ImageFilter.GaussianBlur(55))
    img = Image.blend(img, Image.blend(img, glow, 0.0), 0.0)
    img = Image.composite(img, img, Image.new('L', (W, H), 255))
    from PIL import ImageChops
    img = ImageChops.add(img, glow.filter(ImageFilter.GaussianBlur(25)), scale=1.0, offset=-40)
    d = ImageDraw.Draw(img, 'RGBA')
    # 唱片圆环 + 音符装饰
    cx, cy = 445, 235
    for rr, al in [(150, 55), (116, 85), (82, 190)]:
        d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], outline=(ink[0], ink[1], ink[2], al), width=4 if rr > 100 else 10)
    d.ellipse([cx - 14, cy - 14, cx + 14, cy + 14], fill=(ink[0], ink[1], ink[2], 255))
    # 斜线波纹
    for k in range(4):
        yy = 380 + k * 22
        d.arc([60, yy - 30, 580, yy + 60], 200, 340, fill=(ink[0], ink[1], ink[2], 70), width=3)
    # 文字
    f1 = _font(46, True)
    f2 = _font(26, False)
    d.text((48, 446), title[:18], font=f1, fill=ink)
    d.text((50, 510), artist[:30], font=f2, fill=(ink[0], ink[1], ink[2], 220))
    d.text((50, 590), 'NIENTUM WORKSHOP', font=_font(16, False), fill=(ink[0], ink[1], ink[2], 160))
    img.save(dst_jpg, quality=93)
    return True


def make_square(src_jpg, dst_jpg, size=640):
    im = Image.open(src_jpg).convert('RGB')
    w, h = im.size
    s = min(w, h)
    im = im.crop(((w - s) // 2, (h - s) // 2, (w + s) // 2, (h + s) // 2)).resize((size, size), Image.LANCZOS)
    im.save(dst_jpg, quality=94)


def prepare_cover(meta, src_audio, dst_jpg, dst_thumb):
    """内嵌封面 → 网络搜索 → 随机生成；返回来源标识 embedded/search/generated"""
    tmp = dst_jpg + '.tmp.jpg'
    source = 'generated'
    if extract_embedded_cover(src_audio, tmp):
        source = 'embedded'
    elif search_cover_itunes(meta.get('title', ''), meta.get('artist', ''), tmp):
        source = 'search'
    else:
        if os.path.exists(tmp):
            try: os.remove(tmp)
            except Exception: pass
        generate_random_cover(meta.get('title', 'Untitled'), meta.get('artist', 'Unknown'), dst_jpg)
        make_square(dst_jpg, dst_thumb, 320)
        make_square(dst_jpg, dst_jpg, 640)
        return 'generated'
    make_square(tmp, dst_jpg, 640)
    make_square(tmp, dst_thumb, 320)
    try: os.remove(tmp)
    except Exception: pass
    return source


def probe_duration(path):
    r = _run([FFPROBE, '-v', 'error', '-show_entries', 'format=duration', '-of', 'default=nw=1:nk=1', path], timeout=60)
    try:
        return float(r.stdout.decode('utf-8', 'ignore').strip().splitlines()[0])
    except Exception:
        return 0.0


def convert_audio(src, dst_wav, start=None, end=None):
    """转 44.1kHz 双声道 16bit WAV；start/end 为秒（从 0 起算原曲时间），None=全曲。"""
    os.makedirs(os.path.dirname(dst_wav), exist_ok=True)
    cmd = [FFMPEG, '-y', '-v', 'error', '-i', src]
    if start is not None or end is not None:
        s = max(0.0, float(start or 0.0))
        cmd += ['-ss', '%.3f' % s]
        if end is not None:
            dur = max(0.1, float(end) - s)
            cmd += ['-t', '%.3f' % dur]
    cmd += ['-vn', '-ac', '2', '-ar', '44100', '-sample_fmt', 's16', dst_wav]
    r = _run(cmd, timeout=240)
    if r.returncode != 0 or not os.path.isfile(dst_wav) or os.path.getsize(dst_wav) < 1000:
        raise RuntimeError('ffmpeg 音频转换失败: ' + r.stderr.decode('utf-8', 'ignore')[-300:])
    return probe_duration(dst_wav)


def read_wav_peaks(wav_path, n=800):
    """RMS 包络（0..1），给波形图用。"""
    try:
        import numpy as np
        with wave.open(wav_path, 'rb') as wf:
            ch = wf.getnchannels(); sw = wf.getsampwidth(); sr = wf.getframerate(); nf = wf.getnframes()
            raw = wf.readframes(nf)
        if sw != 2:
            return [0.0] * n, 0.0
        a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if ch > 1:
            a = a.reshape(-1, ch).mean(axis=1)
        dur = len(a) / float(sr or 44100)
        if len(a) == 0:
            return [0.0] * n, dur
        step = max(1, len(a) // n)
        peaks = []
        for i in range(n):
            seg = a[i * step:(i + 1) * step]
            peaks.append(float(np.sqrt((seg * seg).mean())) if len(seg) else 0.0)
        mx = max(peaks) or 1.0
        return [min(1.0, p / mx) for p in peaks], dur
    except Exception:
        return [0.0] * n, 0.0


def sniff_audio(path):
    return os.path.splitext(path)[1].lower() in AUDIO_EXTS