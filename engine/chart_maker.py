# -*- coding: utf-8 -*-
"""音乐 → 游戏谱面（《Nientum - Op.ZERO》.bytes）自动生成核心。

流程：ffmpeg 解码 → STFT 频谱通量 onset 检测 → 自相关估 BPM → 局部相位吸附到 16 分节拍网格 →
按段落能量挑选起音（高潮密、安静稀）→ 仿官方编排出「阶梯连点 / 16 分快速交替 / 强拍双押 / 长按」→
地面有缺口(None)的位置强制配「跳跃轨(track7)单点」或「覆盖缺口的跳跃长按(NoteOrb)」→
套官方骨架(舞台/BPM/主题/演出) → 写 NRBF .bytes。

用法（Python 3.13，需 numpy）：
  python chart_maker.py 音频.mp3 out.bytes [曲名] [难度 easy|normal|hard]
"""
import os, sys, math, subprocess, copy, json, shutil

HERE = os.path.dirname(os.path.abspath(__file__))
APP_ROOT = os.path.dirname(HERE)


def _find_ffmpeg():
    env = os.environ.get('NSW_FFMPEG', '')
    cands = [env, os.path.join(APP_ROOT, 'tools', 'ffmpeg', 'ffmpeg.exe'),
             r'C:\ffmpeg\bin\ffmpeg.exe']
    which = shutil.which('ffmpeg')
    if which:
        cands.append(which)
    for p in cands:
        if p and os.path.isfile(p):
            return p
    return 'ffmpeg'


FFMPEG = _find_ffmpeg()
SRC_CHART = os.path.join(HERE, 'src', 'FreePlay_track.luckycoaster_0.bytes')
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import numpy as np

SR = 22050
NFFT = 1024
HOP = 512

# 轨道约定（实测游戏内）：track 7 = 上轨粉色音符 / 跳跃轨（长按=持续腾空）；track 8 = 下轨青色音符 / 地面轨。
TRACK_JUMP = 7
TRACK_GROUND = 8

LEVEL_RANGES = {'normal': (3, 8), 'hard': (9, 15)}
DEFAULT_TARGET = {'normal': 5, 'hard': 11}


def _bpm_norm(bpm):
    return float(min(1.0, max(0.0, (float(bpm) - 90.0) / 100.0)))


def compute_level(notes, bpm, duration, difficulty):
    """按「每分钟音符密度 + BPM 权重」把谱面映射到限定等级区间：Normal 3~8 / Hard 9~15，两个难度区间不重叠。"""
    dur = max(1.0, float(duration or 0.0))
    npm = float(notes) * 60.0 / dur
    bt = _bpm_norm(bpm)
    if difficulty == 'hard':
        d = min(1.0, max(0.0, (npm - 80.0) / 360.0))
        lv = 9.0 + 5.2 * d + 0.8 * bt
        return int(max(9, min(15, int(round(lv)))))
    d = min(1.0, max(0.0, (npm - 30.0) / 210.0))
    lv = 3.0 + 4.6 * d + 0.4 * bt
    return int(max(3, min(8, int(round(lv)))))


def target_notes_for_level(target, bpm, duration, difficulty):
    """由目标等级反推期望音符头数（与 compute_level 同一套公式）。"""
    lo, hi = LEVEL_RANGES.get(difficulty, (3, 8))
    try:
        t = int(target)
    except Exception:
        t = DEFAULT_TARGET.get(difficulty, 5)
    t = max(lo, min(hi, t))
    bt = _bpm_norm(bpm)
    dur = max(1.0, float(duration or 0.0))
    if difficulty == 'hard':
        d = min(1.0, max(0.03, (t - 9.0 - 0.8 * bt) / 5.2))
        npm = 80.0 + d * 360.0
    else:
        d = min(1.0, max(0.04, (t - 3.0 - 0.4 * bt) / 4.6))
        npm = 30.0 + d * 210.0
    return int(max(24, round(npm * dur / 60.0)))


def road_events(road, end_t=None):
    """由 gaps/slopes 归一化生成原生 ground(0=实心,2=缺口) 与 angle(0平,1上1,2上2,5下1,6下2) 事件表。"""
    gaps = []
    for g in (road.get('gaps') or []):
        if isinstance(g, (list, tuple)):
            g0 = float(g[0]) if len(g) > 0 else 0.0; g1 = float(g[1]) if len(g) > 1 else g0
        else:
            g0 = float(g.get('t0', 0.0)); g1 = float(g.get('t1', g0))
        g0 = max(1.0, g0)
        if end_t:
            g1 = min(float(end_t) - 0.5, g1)
        if g1 - g0 >= 0.16:
            gaps.append((round(g0, 3), round(g1, 3)))
    gaps.sort()
    # 去重叠：后一个缺口若与前一个重叠，截断/丢弃
    merged = []
    for g0, g1 in gaps:
        if merged and g0 < merged[-1][1] + 0.55:
            if g1 > merged[-1][1] + 0.25:
                merged[-1] = (merged[-1][0], g1)
            continue
        merged.append((g0, g1))
    gaps = merged
    slopes = []
    for s in (road.get('slopes') or []):
        if isinstance(s, (list, tuple)):
            s0 = float(s[0]) if len(s) > 0 else 0.0; s1 = float(s[1]) if len(s) > 1 else s0
            d = 1 if (len(s) < 3 or int(s[2]) >= 0) else -1
            lv = 2 if (len(s) > 3 and int(s[3]) >= 2) else 1
        else:
            s0 = float(s.get('t0', 0.0)); s1 = float(s.get('t1', s0))
            d = 1 if int(s.get('dir', 1)) >= 0 else -1
            lv = 2 if int(s.get('level', 1)) >= 2 else 1
        s0 = max(1.0, s0)
        if end_t:
            s1 = min(float(end_t) - 1.0, s1)
        if s1 - s0 < 0.8:
            continue
        # 坡度窗口与缺口互斥：截掉与缺口重叠的部分
        segs = [(s0, s1)]
        for g0, g1 in gaps:
            nxt = []
            for a, b in segs:
                if g1 <= a + 1e-6 or g0 >= b - 1e-6:
                    nxt.append((a, b)); continue
                if g0 - a >= 0.9:
                    nxt.append((a, g0 - 0.05))
                if b - g1 >= 0.9:
                    nxt.append((g1 + 0.05, b))
            segs = nxt
        for a, b in segs:
            if b - a >= 0.8:
                slopes.append({'t0': round(a, 3), 't1': round(b, 3), 'dir': d, 'level': lv})
    slopes.sort(key=lambda x: x['t0'])
    # 防重叠
    sl2 = []
    for s in slopes:
        if sl2 and s['t0'] < sl2[-1]['t1'] + 0.25:
            if s['t1'] > sl2[-1]['t1'] + 0.5:
                sl2[-1] = dict(sl2[-1], t1=s['t1'])
            continue
        sl2.append(s)
    slopes = sl2
    ge = [{'t': 0.0, 'v': 0}]
    for g0, g1 in gaps:
        ge.append({'t': round(g0, 3), 'v': 2}); ge.append({'t': round(g1, 3), 'v': 0})
    ge.sort(key=lambda e: (e['t'], e['v']))
    # 合并同一时刻事件（缺口结束时回到 0 优先，防止 0 长度空档）
    ge2 = []
    for e in ge:
        if ge2 and abs(e['t'] - ge2[-1]['t']) < 1e-4:
            ge2[-1] = e
        else:
            ge2.append(e)
    ae = [{'t': 0.0, 'v': 0}]
    for s in slopes:
        av = (1 if s['level'] == 1 else 2) if s['dir'] > 0 else (5 if s['level'] == 1 else 6)
        ae.append({'t': s['t0'], 'v': av}); ae.append({'t': s['t1'], 'v': 0})
    ae.sort(key=lambda e: (e['t'], e['v']))
    ae2 = []
    for e in ae:
        if ae2 and abs(e['t'] - ae2[-1]['t']) < 1e-4:
            ae2[-1] = e
        else:
            ae2.append(e)
    return {'ground_events': ge2, 'angle_events': ae2, 'gaps': [list(g) for g in gaps], 'slopes': slopes}


def make_road(end_t, bpm, duration, difficulty, sections=None, seed=20261227):
    """自动跑道编排：每 32 拍一个乐句块，交替安排「上/下坡冲刺」「实心衔接」「缺口悬崖」类型，
    缺口长度与坡度等级按难度区分（Normal 温和、Hard 更陡更多变）。返回 road dict。"""
    rng = np.random.RandomState(int(seed) & 0x7fffffff)
    beat = 60.0 / max(60.0, float(bpm))
    dur = float(duration)
    hard = difficulty == 'hard'
    phrase = 32.0 * beat
    gaps = []
    slopes = []
    if dur >= 22.0:
        blocks = []
        t0 = 4.5 + 2.0 * beat
        while t0 + phrase * 0.55 <= dur - 3.6:
            blocks.append(t0)
            t0 += phrase
        # 块类型：保证至少 1 个缺口块 + 1 个坡道块（若块数足够），其余按节奏交替
        kinds = []
        n = len(blocks)
        for i in range(n):
            if i == 0:
                kinds.append('slope_up')
            elif i % 3 == 2:
                kinds.append('gap')
            elif i % 3 == 1:
                kinds.append('slope_down' if (i >= 4 and rng.rand() < 0.55) else 'slope_up')
            else:
                kinds.append('gap' if (i % 2 == 0 and rng.rand() < 0.5) else 'flat')
        if n >= 2 and 'gap' not in kinds:
            kinds[-1] = 'gap'
        if n >= 3 and not any(k.startswith('slope') for k in kinds):
            kinds[1] = 'slope_up'
        for bi, (bt0, kind) in enumerate(zip(blocks, kinds)):
            if kind.startswith('slope'):
                up = kind == 'slope_up'
                # 坡道放在本块前 2 拍后，持续 10~16 拍；Normal 只用 8~12 拍且坡度 1 为主
                s_len_beats = int(rng.choice([12, 16] if hard else [8, 10, 12]))
                s0 = bt0 + 2.0 * beat
                s1 = min(s0 + s_len_beats * beat, bt0 + phrase - 2.0 * beat, dur - 2.5)
                if s1 - s0 >= 2.5:
                    level = 2 if (hard and (s_len_beats >= 12 and rng.rand() < 0.55 or (not up and rng.rand() < 0.35))) else 1
                    slopes.append({'t0': round(s0, 3), 't1': round(s1, 3), 'dir': 1 if up else -1, 'level': level})
            elif kind == 'gap':
                # 缺口只能放在本块里，且块内留至少 4 拍实心落地区
                mode = rng.choice(['single', 'double', 'long', 'long'] if hard else ['single', 'long', 'long'])
                base_t = bt0 + 4.0 * beat
                max_end = bt0 + phrase - 4.0 * beat
                w_short = float(np.clip(beat * 0.66, 0.30, 0.40))
                w_long = float(np.clip(beat * (2.0 if hard else 1.8), 0.82, 1.18 if hard else 1.02))
                clear = max(1.05, 2.0 * beat)
                if mode == 'single':
                    t = base_t
                    if t + w_short < min(max_end, dur - 3.6):
                        gaps.append({'t0': round(t, 3), 't1': round(t + w_short, 3)})
                elif mode == 'double':
                    t = base_t
                    if t + 2 * w_short + clear < min(max_end, dur - 3.6):
                        gaps.append({'t0': round(t, 3), 't1': round(t + w_short, 3)})
                        t2 = t + w_short + clear
                        w2 = w_short * 1.15
                        gaps.append({'t0': round(t2, 3), 't1': round(t2 + w2, 3)})
                else:
                    t = base_t + (0.5 if hard else 0.0) * beat
                    if t + w_long < min(max_end, dur - 3.6):
                        gaps.append({'t0': round(t, 3), 't1': round(t + w_long, 3)})
    road = {'version': 2, 'gaps': gaps, 'slopes': slopes, 'source': 'auto', 'difficulty': difficulty}
    ev = road_events(road, end_t)
    road['ground_events'] = ev['ground_events']; road['angle_events'] = ev['angle_events']
    road['gaps'] = ev['gaps']; road['slopes'] = ev['slopes']
    return road


def save_road(road, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(road, f, ensure_ascii=False, indent=1)


def load_road(path):
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return None


DIFFS = {
    # div：节拍网格细分（beat/div）；min_gap 最小音符间隔(s)；keep_frac 保留起音比例；
    # chord_*：双押概率（chord_base + chord_energy*段落能量 + 强音加成，上限 chord_max）；
    # hold_*：长按参数（概率、最短空档、最大时长、最短时长）；runs_*：同轨连点(阶梯)长度权重（低/中/高能量段）
    'easy':   {'div': 2, 'min_gap': 0.34, 'keep_frac': 0.36, 'chord_base': 0.0, 'chord_energy': 0.03, 'chord_max': 0.06,
               'chord_space': 1.4, 'hold_prob': 0.30, 'hold_min_gap': 0.66, 'hold_min': 0.44, 'hold_max': 1.10,
               'burst_gap': 0.0,
               'runs_low': (0.62, 0.30, 0.08, 0.0, 0.0), 'runs_mid': (0.52, 0.34, 0.12, 0.02, 0.0),
               'runs_high': (0.42, 0.34, 0.18, 0.06, 0.0), 'label': 'Easy'},
    'normal': {'div': 4, 'min_gap': 0.165, 'keep_frac': 0.72, 'chord_base': 0.02, 'chord_energy': 0.11, 'chord_max': 0.16,
               'chord_space': 0.9, 'hold_prob': 0.42, 'hold_min_gap': 0.55, 'hold_min': 0.44, 'hold_max': 1.32,
               'burst_gap': 0.125,
               'runs_low': (0.55, 0.30, 0.11, 0.03, 0.01), 'runs_mid': (0.39, 0.32, 0.18, 0.07, 0.04),
               'runs_high': (0.24, 0.30, 0.24, 0.14, 0.08), 'label': 'Normal'},
    'hard':   {'div': 4, 'min_gap': 0.095, 'keep_frac': 0.94, 'chord_base': 0.04, 'chord_energy': 0.16, 'chord_max': 0.24,
               'chord_space': 0.55, 'hold_prob': 0.38, 'hold_min_gap': 0.40, 'hold_min': 0.33, 'hold_max': 1.54,
               'burst_gap': 0.10,
               'runs_low': (0.42, 0.32, 0.18, 0.06, 0.02), 'runs_mid': (0.30, 0.30, 0.24, 0.11, 0.05),
               'runs_high': (0.18, 0.26, 0.27, 0.18, 0.11), 'label': 'Hard'},
}


# ───────────────────────── 音频解码 ─────────────────────────
def decode_mono(path, sr=SR):
    cmd = [FFMPEG, '-v', 'error', '-i', path, '-ac', '1', '-ar', str(sr), '-f', 's16le', '-']
    raw = subprocess.run(cmd, stdout=subprocess.PIPE, check=True).stdout
    x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    return x


def audio_duration(path):
    """用 ffprobe 快速拿时长（失败则回退解码长度）。"""
    try:
        r = subprocess.run([FFMPEG.replace('ffmpeg.exe', 'ffprobe.exe'), '-v', 'error', '-show_entries',
                            'format=duration', '-of', 'default=nw=1:nk=1', path], stdout=subprocess.PIPE, check=True)
        return float(r.stdout.decode().strip())
    except Exception:
        return len(decode_mono(path)) / SR


# ───────────────────────── 特征 ─────────────────────────
def onset_strength(x):
    """返回 (flux, hop_time)。频谱通量 + 高频加权，突出鼓点/重音起音。"""
    if len(x) < NFFT:
        return np.zeros(1, dtype=np.float32), HOP / SR
    n = 1 + (len(x) - NFFT) // HOP
    win = np.hanning(NFFT).astype(np.float32)
    idx = np.arange(NFFT)[None, :] + (np.arange(n) * HOP)[:, None]
    S = np.abs(np.fft.rfft(x[idx] * win, axis=1)).astype(np.float32)
    # 对数压缩 + 频率权重（中高频权重略高，减弱低频底鼓拖尾）
    f = np.linspace(0, 1, S.shape[1], dtype=np.float32)
    S = np.log1p(S * 12.0) * (0.55 + 0.9 * f)
    d = np.diff(S, axis=0)
    flux = np.maximum(d, 0).sum(axis=1)
    flux = np.concatenate([[0.0], flux]).astype(np.float32)
    # 轻平滑去毛刺
    k = np.array([0.25, 0.5, 0.25], dtype=np.float32)
    flux = np.convolve(flux, k, mode='same')
    mx = float(flux.max())
    if mx > 1e-6:
        flux /= mx
    return flux, HOP / SR


def estimate_bpm(flux, hop_t):
    """自相关估 BPM，折叠到 82~170。"""
    f = flux - float(flux.mean())
    if len(f) < 64 or not np.isfinite(f).all():
        return 120.0
    ac = np.correlate(f, f, mode='full')[len(f) - 1:]
    lo = max(1, int(round(60.0 / 180.0 / hop_t)))
    hi = min(len(ac) - 1, int(round(60.0 / 60.0 / hop_t)))
    if hi <= lo:
        return 120.0
    # 用不同 BPM 先验加权，避免选到倍频/半频
    lags = np.arange(lo, hi + 1)
    bpms = 60.0 / (lags * hop_t)
    prior = np.exp(-0.5 * ((np.log2(bpms / 118.0)) / 0.85) ** 2)
    seg = ac[lo:hi + 1] * prior
    bpm = float(60.0 / (lags[int(np.argmax(seg))] * hop_t))
    while bpm > 172.0:
        bpm /= 2.0
    while bpm < 82.0:
        bpm *= 2.0
    return bpm


def pick_peaks(flux, hop_t, min_gap=0.10, k=1.15, floor=0.06):
    """自适应阈值峰值拾取 → [(t, strength)]。"""
    n = len(flux)
    w = 18
    c = np.cumsum(np.concatenate([[0.0], flux]))
    c2 = np.cumsum(np.concatenate([[0.0], flux * flux]))
    out = []
    last_t = -1e9
    for i in range(1, n - 1):
        v = flux[i]
        if v <= flux[i - 1] or v < flux[i + 1]:
            continue
        a = max(0, i - w)
        b = min(n, i + w + 1)
        m = (c[b] - c[a]) / (b - a)
        var = max(0.0, (c2[b] - c2[a]) / (b - a) - m * m)
        thr = m + k * math.sqrt(var)
        if v < thr or v < floor:
            continue
        t = i * hop_t
        if t - last_t < min_gap:
            # 与上一个太近：保留更强者
            if out and v > out[-1][1]:
                out[-1] = (t, float(v))
                last_t = t
            continue
        out.append((t, float(v)))
        last_t = t
    return out


# ───────────────────────── 节拍网格 / 段落能量 ─────────────────────────
def rms_envelope(x, win=1.5, hop=0.25, sr=SR):
    """返回 (时间数组, 0~1 归一化响度包络)。"""
    if len(x) < sr * win:
        return np.array([0.0, len(x) / sr]), np.array([0.0, 0.0])
    w = int(sr * win)
    h = int(sr * hop)
    rms = np.array([np.sqrt(np.mean(x[i:i + w] ** 2)) for i in range(0, len(x) - w + 1, h)], dtype=np.float64)
    rt = (np.arange(len(rms)) * h + w / 2.0) / sr
    lo = float(np.quantile(rms, 0.08))
    hi = float(np.quantile(rms, 0.95))
    rn = np.clip((rms - lo) / max(1e-6, hi - lo), 0.0, 1.0)
    return rt, rn


class BeatGrid:
    """用起音局部相位确定的节拍网格（step = beat/div 秒）。
    流行/翻唱曲常有人味的速度漂移，用 ±4s 滑窗的加权圆均值相位去吸附起音，比全局固定相位更贴合实际拍点。"""

    def __init__(self, onsets, beat, div=4, win=8.0):
        self.step = float(beat) / float(div)
        self.win = float(win)
        self.ts = np.array([o[0] for o in onsets], dtype=np.float64)
        self.ss = np.array([o[1] for o in onsets], dtype=np.float64)

    def phase_at(self, t):
        step = self.step
        m = np.abs(self.ts - t) <= self.win / 2.0
        if int(m.sum()) < 3:
            m = np.abs(self.ts - t) <= self.win * 2.0
        if int(m.sum()) < 2:
            m = np.ones(len(self.ts), dtype=bool)
        if int(m.sum()) == 0:
            return 0.0
        ang = 2.0 * np.pi * np.mod(self.ts[m], step) / step
        w = self.ss[m]
        c = float((w * np.cos(ang)).sum())
        s = float((w * np.sin(ang)).sum())
        if abs(c) + abs(s) < 1e-9:
            return 0.0
        return (math.atan2(s, c) % (2.0 * math.pi)) / (2.0 * math.pi) * step

    def snap(self, t, max_shift=0.055):
        ph = self.phase_at(t)
        g = round((t - ph) / self.step) * self.step + ph
        return g if abs(g - t) <= max_shift else t

    def nearest(self, t):
        ph = self.phase_at(t)
        return round((t - ph) / self.step) * self.step + ph

    def ceil(self, t):
        ph = self.phase_at(t)
        return math.ceil((t - ph) / self.step) * self.step + ph

    def points_in(self, a, b):
        """[a,b] 区间内所有网格点。"""
        if b < a:
            return []
        ph = self.phase_at((a + b) / 2.0)
        k0 = math.ceil((a - ph) / self.step)
        k1 = math.floor((b - ph) / self.step)
        return [ph + k * self.step for k in range(k0, k1 + 1)]


# ───────────────────────── 谱面构造 ─────────────────────────
def _candidates(onsets, grid, diff, duration, rt, rn, lead_in=2.5, target_heads=None):
    """起音 → 吸附节拍网格 → 合并同格 → 按能量加权分数挑选 → 按目标等级调整音符头数 → 最小间距 → hits 列表。"""
    p = DIFFS[diff]
    raw = []
    for t, s in onsets:
        if t < lead_in or t > duration - 2.2:
            continue
        raw.append((float(grid.snap(t)), float(s)))
    if not raw:
        return []
    raw.sort()
    merged = []
    for t, s in raw:
        if merged and t - merged[-1][0] < 0.085:
            if s > merged[-1][1]:
                merged[-1] = [t, s]
        else:
            merged.append([t, s])
    ct = np.array([m[0] for m in merged], dtype=np.float64)
    cs = np.array([m[1] for m in merged], dtype=np.float64)
    e = np.interp(ct, rt, rn) if rt is not None and len(rt) else np.full(len(ct), 0.5)
    score = cs * (0.62 + 0.75 * e)
    n = len(ct)
    # 分 10s 窗口按「段落能量 + 起音数量」定配额（之后再用目标等级做全局调整）
    win = 10.0
    sel = []
    w0 = 0.0
    while w0 < max(duration, 1.0):
        idx = [i for i in range(n) if w0 <= ct[i] < w0 + win]
        w0 += win
        if not idx:
            continue
        ew = float(np.mean(e[idx]))
        factor = 0.55 + 0.70 * ew
        k = int(round(len(idx) * p['keep_frac'] * factor))
        if w0 < duration + 1.0:
            k = max(k, 2)
        k = max(0, min(k, len(idx)))
        idx_sorted = sorted(idx, key=lambda i: (-score[i], ct[i]))
        sel.extend(idx_sorted[:k])
    if not sel:
        return []

    def _hits_from_indices(idxs):
        idxs = sorted(idxs, key=lambda i: ct[i])
        kept = []
        for i in idxs:
            if kept and ct[i] - ct[kept[-1]] < p['min_gap']:
                if score[i] > score[kept[-1]]:
                    kept[-1] = i
                continue
            kept.append(i)
        return [{'t': float(ct[i]), 's': float(cs[i]), 'e': float(e[i]), 'score': float(score[i]),
                 'lane': TRACK_GROUND, 'chord': False, 'orb': None, 'fixed': False, 'src': 'onset'} for i in kept]

    kept_hits = _hits_from_indices(sel)
    if target_heads:
        target = int(target_heads)
        if len(kept_hits) > target:
            # 高分优先保留，满足最小间距，直到达标
            order = sorted(range(len(kept_hits)), key=lambda j: (-kept_hits[j]['score'], kept_hits[j]['t']))
            picked = []
            for j in order:
                t = kept_hits[j]['t']
                if all(abs(t - kept_hits[k]['t']) >= p['min_gap'] - 1e-6 for k in picked):
                    picked.append(j)
                    if len(picked) >= target:
                        break
            picked.sort(key=lambda j: kept_hits[j]['t'])
            kept_hits = [kept_hits[j] for j in picked]
        elif len(kept_hits) < target:
            # 起音不足：用节拍网格补点（强拍优先），把音符密度补到目标等级附近
            times = [h['t'] for h in kept_hits]
            extra = []
            step_fill = grid.step * (2.0 if diff == 'normal' else 1.0)
            tt = lead_in + step_fill
            while tt < duration - 2.2 and len(kept_hits) + len(extra) < target:
                # 优先补强拍/前半拍（优先整数拍，其次半拍）
                bp = abs((tt / (grid.step * 4.0)) - round(tt / (grid.step * 4.0)))
                sc0 = 0.55 + 0.45 * (1.0 - min(1.0, bp * 2.0))
                if all(abs(tt - x) >= max(p['min_gap'], step_fill * 0.8) - 1e-6 for x in times + [q['t'] for q in extra]):
                    ee = float(np.interp(tt, rt, rn)) if rt is not None and len(rt) else 0.5
                    extra.append({'t': float(tt), 's': 0.42 + 0.25 * ee, 'e': ee, 'score': 0.35 + 0.4 * sc0,
                                  'lane': TRACK_GROUND, 'chord': False, 'orb': None, 'fixed': False, 'src': 'fill'})
                tt += step_fill
            kept_hits.extend(extra)
            kept_hits.sort(key=lambda h: h['t'])
    hits = kept_hits
    # 距离过近的补点再次修正（保留高分）
    hits.sort(key=lambda h: h['t'])
    cleaned = []
    for h in hits:
        if cleaned and h['t'] - cleaned[-1]['t'] < p['min_gap'] - 1e-6:
            if h['src'] == 'fill' and cleaned[-1]['src'] != 'fill':
                continue
            if cleaned[-1]['src'] == 'fill' and h['src'] != 'fill':
                cleaned[-1] = h
            elif h['score'] > cleaned[-1]['score']:
                cleaned[-1] = h
            continue
        cleaned.append(h)
    return cleaned


def _assign_tracks(hits, diff, rng, grid=None, road=None):
    """多形态音符编排（去模板化）：
    1) 普通段：按局部能量从丰富的动作池抽取短句（同轨阶梯 / 交替 / 交叉 / 回弹 / 攀升），
       并与前一轨做翻轨衔接，避免全曲重复同一动机；
    2) 快速段（≥3 个连续短间隔起音）：两轨快速交替；
    3) 坡道段（road.slopes）：上坡按上扬阶梯（地面→跳跃占比递增）编排，下坡按回落阶梯编排，坡顶/坡底重拍更易出双押；
    4) 双押：按能量、强拍位置与难度概率出 7+8 双押，间隔 ≥ chord_space 秒。"""
    p = DIFFS[diff]
    n = len(hits)
    if n == 0:
        return
    burst_gap = p['burst_gap']
    slopes = (road or {}).get('slopes', []) or []
    beat = (grid.step * 4.0) if grid is not None else (60.0 / 120.0)
    hard = diff == 'hard'

    def slope_at(t):
        for s in slopes:
            if s['t0'] - 1e-6 <= t <= s['t1'] + 1e-6:
                return s
        return None

    # 动作池：数值 8=地面轨 G，7=跳跃轨 J
    low_chunks = [[8, 8, 8, 8], [8, 8, 8, 7], [8, 8, 7, 8], [8, 8, 8, 8, 7], [8, 8, 8, 7, 8, 8]]
    mid_chunks = [[8, 8, 8, 7], [8, 8, 7, 7], [8, 7, 7, 7], [8, 7, 8, 7], [8, 8, 7, 8, 7, 7],
                  [7, 7, 8, 7, 8, 8], [8, 7, 7, 8], [7, 8, 8, 7], [8, 7, 8, 8, 7, 7, 8], [8, 8, 7, 8, 7, 7]]
    high_chunks = [[8, 7, 7, 8, 7, 7], [8, 7, 8, 7, 7, 8], [8, 7, 7, 7, 8, 7], [8, 7, 8, 7, 8, 7, 8, 8],
                   [7, 8, 7, 8, 7, 7, 8], [8, 7, 7, 8, 8, 7, 8, 7], [7, 7, 8, 7, 8, 8, 7]]
    up_pat = [8, 8, 7, 8, 7, 7, 8, 7, 7, 7, 7, 8]
    down_pat = [7, 7, 8, 7, 8, 8, 7, 8, 8, 8, 8, 7]

    seq = [TRACK_GROUND] * n
    prev_lane = TRACK_GROUND
    i = 0
    while i < n:
        sp = slope_at(hits[i]['t'])
        j = i
        if burst_gap > 0:
            while j + 1 < n and hits[j + 1]['t'] - hits[j]['t'] <= burst_gap + 1e-6:
                j += 1
        blen = j - i + 1
        if sp is not None and not (burst_gap > 0 and blen >= 3 and blen <= 6):
            pat = up_pat if int(sp.get('dir', 1)) > 0 else down_pat
            # 根据该段起始位置取不同相位，避免所有坡道同一串
            off = int(round(hits[i]['t'] / max(0.05, beat))) % 4
            assigned = 0
            while i + assigned < n and slope_at(hits[i + assigned]['t']) is sp:
                if assigned > 0 and hits[i + assigned]['t'] - hits[i + assigned - 1]['t'] > 1.7:
                    break
                lane = pat[(assigned + off) % len(pat)]
                if assigned == 0 and lane == prev_lane and sp.get('dir', 1) > 0:
                    lane = TRACK_JUMP
                hits[i + assigned]['lane'] = lane
                prev_lane = lane
                assigned += 1
                if assigned >= 16:
                    break
            if assigned == 0:
                assigned = 1
            i += assigned
            continue
        if burst_gap > 0 and blen >= 3:
            cur = TRACK_GROUND if prev_lane == TRACK_JUMP else TRACK_JUMP
            for k in range(i, j + 1):
                hits[k]['lane'] = cur
                prev_lane = cur
                cur = TRACK_GROUND if cur == TRACK_JUMP else TRACK_JUMP
            i = j + 1
            continue
        e = hits[i]['e']
        pool = low_chunks if e < 0.35 else (high_chunks if e > 0.62 else mid_chunks)
        pat = list(pool[int(rng.randint(len(pool)))])
        if pat[0] == prev_lane:
            pat = [15 - v for v in pat]   # G(8)↔J(7) 整体翻轨
        assigned = 0
        for k in range(len(pat)):
            if i + k >= n:
                break
            if k > 0 and hits[i + k]['t'] - hits[i + k - 1]['t'] > 1.45:
                break
            if k > 0 and slope_at(hits[i + k]['t']) is not None:
                break
            hits[i + k]['lane'] = pat[k]
            prev_lane = pat[k]
            assigned += 1
            if assigned >= 10:
                break
        if assigned == 0:
            assigned = 1
        i += assigned

    last_chord = -1e9
    for i, h in enumerate(hits):
        h['chord'] = False
        prev_dt = h['t'] - hits[i - 1]['t'] if i > 0 else 9.0
        next_dt = hits[i + 1]['t'] - h['t'] if i + 1 < n else 9.0
        pch = p['chord_base'] + p['chord_energy'] * h['e'] + 0.06 * max(0.0, h['s'] - 0.6)
        # 强拍 / 句首加成；正拍整数拍更容易出双押
        bpos = abs(h['t'] / beat - round(h['t'] / beat))
        if bpos < 0.12:
            pch += 0.06 if not hard else 0.11
            if int(round(h['t'] / beat)) % 8 == 0:
                pch += 0.05
        sp = slope_at(h['t'])
        if sp is not None and int(sp.get('dir', 1)) < 0:
            pch *= 0.75
        if not hard:
            pch *= 0.42   # Normal 以单点为主，双押只做点缀，难度区分更明显
        if h['e'] < 0.25:
            pch *= 0.45
        pch = min(pch, p['chord_max'])
        if h['t'] - last_chord < p['chord_space']:
            pch = 0.0
        if prev_dt < 0.28 or next_dt < 0.28:
            pch *= 0.30
        if h.get('src') == 'fill':
            pch *= 0.6
        if rng.rand() < pch:
            h['chord'] = True
            last_chord = h['t']
        h['lane'] = int(h.get('lane', TRACK_GROUND))


def _find_gap_cover(hits, g0, g1):
    """缺口已覆盖判定：任意轨道长按覆盖整个缺口（跳跃长按或地面长按都算），或缺口内有跳跃单击/双押。"""
    for h in hits:
        if h.get('orb') and h['t'] <= g0 + 0.06 and h['t'] + h['orb'] >= g1 - 0.06:
            return h
    for h in hits:
        if g0 - 1e-6 <= h['t'] < g1 - 1e-6:
            if h.get('chord') or ((not h.get('orb')) and int(h.get('lane', 8)) == TRACK_JUMP):
                return h
    return None


def _enforce_gaps(hits, gaps, grid, p, rng=None, diff='normal'):
    """沟壑/悬崖规则（多形态覆盖）：
    · 长缺口（>0.60s）：可由「跳跃长按」或「地面长按」覆盖整个缺口（按住对应轨道跨过去），Hard 偶尔在缺口内
      叠对侧轨道单击（触发空中下劈/反向击打）；缺口内其余零散音符改到对侧轨道作为交互击打；
    · 短缺口：缺口内放跳跃单击/双押，或提前起一个短长按跨过，Normal 以跳跃单击为主。
    返回 (新增数, 修补数)。"""
    if rng is None:
        rng = np.random.RandomState(12345)
    added = 0
    fixed = 0
    hard = diff == 'hard'
    for (g0, g1) in gaps:
        L = g1 - g0
        if L < 0.08:
            continue
        cov = _find_gap_cover(hits, g0, g1)
        if cov is not None:
            cov['fixed'] = True
            for h in hits:
                if g0 - 1e-6 <= h['t'] < g1 - 1e-6:
                    h['fixed'] = True
            continue
        if L > 0.60:
            # 覆盖缺口的长按类型：跳跃长按 vs 地面长按（都能跨过悬崖）
            r = float(rng.rand())
            jp = 0.58 if not hard else 0.50
            gp = 0.86 if not hard else 0.80
            lane_hold = TRACK_JUMP if r < jp else (TRACK_GROUND if r < gp else TRACK_JUMP)
            cands_s = grid.points_in(g0 - 0.12, g0 + 0.10)
            t0 = min(cands_s, key=lambda x: abs(x - g0)) if cands_s else g0
            if t0 > g0 + 0.02:
                t0 = g0
            if t0 < g0 - 0.28:
                t0 = g0
            end = grid.ceil(g1 - 0.04)
            if end - t0 < L:
                end = grid.ceil(g1)
            dur = round(float(end - t0), 3)
            near = [h for h in hits if abs(h['t'] - t0) <= 0.085]
            drop_ids = set()
            for h in hits:
                if g0 - 1e-6 <= h['t'] < g1 - 1e-6 and h not in near:
                    if h['t'] < t0 + 0.16:
                        drop_ids.add(id(h))
                    else:
                        # 长按期间同轨不能再出音符：缺口里的零散音符放到对侧轨道
                        h['lane'] = TRACK_GROUND if lane_hold == TRACK_JUMP else TRACK_JUMP
                        h['chord'] = False
                        h['orb'] = None
                        h['fixed'] = True
            if drop_ids:
                hits[:] = [h for h in hits if id(h) not in drop_ids]
            if near:
                h = max(near, key=lambda q: q['s'])
                for q in near:
                    if q is not h and q in hits:
                        hits.remove(q)
                h['t'] = float(t0)
                h['lane'] = lane_hold
                h['chord'] = False
                h['orb'] = dur
                h['fixed'] = True
                fixed += 1
            else:
                hits.append({'t': float(t0), 's': 0.55, 'e': 0.5, 'score': 0.7, 'lane': lane_hold,
                             'chord': False, 'orb': dur, 'fixed': True, 'src': 'gaphold'})
                added += 1
            continue
        # ── 短缺口 ──
        inside = [h for h in hits if g0 - 1e-6 <= h['t'] < g1 - 1e-6]
        if inside:
            for h in inside:
                h['fixed'] = True
            if not any((h.get('chord') or (not h.get('orb') and int(h.get('lane', 8)) == TRACK_JUMP)) for h in inside):
                anchor = min(inside, key=lambda h: abs(h['t'] - (g0 + g1) / 2.0))
                anchor['lane'] = TRACK_JUMP
                anchor['orb'] = None
                anchor['fixed'] = True
                fixed += 1
            continue
        # 缺口内没有起音：按概率选择「跳跃单点 / 双押 / 短长按跨过」
        r = float(rng.rand())
        if hard and r < 0.12:
            cands = grid.points_in(g0, g1 - 0.04)
            t = min(cands, key=lambda x: abs(x - (g0 + g1) / 2.0)) if cands else (g0 + g1) / 2.0
            hits.append({'t': float(t), 's': 0.58, 'e': 0.5, 'score': 0.75, 'lane': TRACK_JUMP,
                         'chord': True, 'orb': None, 'fixed': True, 'src': 'gap'})
            added += 1
        elif (not hard and r > 0.88) or (hard and 0.12 <= r < 0.34):
            # 短长按提前起跳/滑过：地面或跳跃长按
            lane_hold = TRACK_GROUND if (r * 7 % 1) < 0.45 else TRACK_JUMP
            cs = grid.points_in(g0 - 0.48, g0 + 0.015)
            t0 = max(cs) if cs else max(0.5, g0 - 0.15)
            if t0 < g0 - 0.5:
                t0 = max(0.5, g0 - 0.15)
            end = grid.ceil(g1 + 0.08)
            dur = round(float(end - t0), 3)
            if dur >= L + 0.18 and not any(abs(hits[k]['t'] - t0) < 0.12 for k in range(len(hits))):
                hits.append({'t': float(t0), 's': 0.5, 'e': 0.5, 'score': 0.65, 'lane': lane_hold,
                             'chord': False, 'orb': dur, 'fixed': True, 'src': 'gaphold'})
                added += 1
            else:
                cands = grid.points_in(g0, g1 - 0.04)
                t = min(cands, key=lambda x: abs(x - (g0 + g1) / 2.0)) if cands else (g0 + g1) / 2.0
                hits.append({'t': float(t), 's': 0.55, 'e': 0.5, 'score': 0.7, 'lane': TRACK_JUMP,
                             'chord': False, 'orb': None, 'fixed': True, 'src': 'gap'})
                added += 1
        else:
            cands = grid.points_in(g0 + 0.03, g1 - 0.03)
            t = min(cands, key=lambda x: abs(x - (g0 + g1) / 2.0)) if cands else (g0 + g1) / 2.0
            hits.append({'t': float(t), 's': 0.55, 'e': 0.5, 'score': 0.7, 'lane': TRACK_JUMP,
                         'chord': False, 'orb': None, 'fixed': True, 'src': 'gap'})
            added += 1
    hits.sort(key=lambda h: h['t'])
    return added, fixed


def _assign_holds(hits, diff, grid, rng, skip_windows=None, gaps=None):
    """把一部分空档前的单点升级为长按（官方 NoteOrb）。
    只在该音符到下一音符的空档足够大时升级；长按时长按 8 分拍网格量化并收在下一音符前；
    能量越低的长音段越容易出长按；双押/连打/缺口保护音符不随机升级；长按不会横跨悬崖缺口（留给 _enforce_gaps 专项覆盖）。
    skip_windows=[(a,b)]：这些时间段（副歌）由 _refine_sections 人工编排长按，不再随机加。"""
    p = DIFFS[diff]
    unit8 = grid.step * 2.0
    cnt = 0
    prev_hold = False
    gaps = gaps or []

    def _in_gap(t, pad=0.02):
        return any(g0 - pad <= t <= g1 + pad for g0, g1 in gaps)

    for i, h in enumerate(hits):
        if skip_windows and any(a - 1e-6 <= h['t'] <= b + 1e-6 for a, b in skip_windows):
            prev_hold = False
            continue
        if h.get('orb') or h.get('chord') or h.get('fixed') or h.get('multi') or i + 1 >= len(hits):
            prev_hold = False
            continue
        if _in_gap(h['t']):
            prev_hold = False
            continue
        # 只看同轨下一个音符 / 任意双押或连打：对侧轨的单点可以在长按期间继续击打（官方同款）
        lane0 = int(h.get('lane', 8))
        gap = 9.0
        for j in range(i + 1, len(hits)):
            q = hits[j]
            if q.get('chord') or q.get('multi') or int(q.get('lane', 8)) == lane0:
                gap = q['t'] - h['t']; break
        if gap < p['hold_min_gap']:
            prev_hold = False
            continue
        prob = p['hold_prob'] * (1.15 - 0.55 * h['e'])
        if diff == 'normal':
            prob *= 0.80
        if prev_hold:
            prob *= 0.35
        if rng.rand() > prob:
            prev_hold = False
            continue
        maxdur = min(p['hold_max'], gap - 0.16)
        # 长按若快碰上下一个缺口，就收在缺口前，避免无意跨崖
        for g0, g1 in gaps:
            if h['t'] < g0 < h['t'] + maxdur + 0.05:
                maxdur = min(maxdur, g0 - h['t'] - 0.12)
        dur = math.floor(maxdur / unit8 + 1e-9) * unit8
        if dur < p['hold_min'] - 1e-6:
            prev_hold = False
            continue
        h['orb'] = round(float(dur), 3)
        cnt += 1
        prev_hold = True
    return cnt


def verify_gaps(hits, gaps):
    """检查每个缺口都有覆盖：任意轨道长按整段跨过（跳跃长按/地面长按），或缺口内有跳跃单击/双押。
    返回 (覆盖数, 总数, 未覆盖列表)。"""
    ok = 0
    bad = []
    for (g0, g1) in gaps:
        if g1 - g0 < 0.08:
            continue
        covered = False
        for h in hits:
            if h.get('orb') and h['t'] <= g0 + 0.06 and h['t'] + h['orb'] >= g1 - 0.06:
                covered = True; break
            if (not h.get('orb')) and (not h.get('multi')) and (g0 - 1e-6 <= h['t'] < g1 - 1e-6) and (h.get('chord') or int(h['lane']) == TRACK_JUMP):
                covered = True; break
        if covered:
            ok += 1
        else:
            bad.append((round(g0, 2), round(g1, 2)))
    return ok, ok + len(bad), bad


# ───────────────────────── 副歌人工级精修 ─────────────────────────
# 8 拍（2 小节）块的换轨动机，数值为轨道：7=跳跃轨 J，8=地面轨 G。
# 4 个块（8 小节）为一个大句：M0 阶梯三连 → M1 二二交替 → M2 交叉 → M3 收束三连；下一个大句整体翻轨换色。
MOTIFS = (
    (8, 8, 8, 7, 7, 8, 8, 7),   # G G G J J G G J   3-2-2-1 阶梯
    (8, 8, 7, 7, 8, 8, 7, 7),   # G G J J G G J J   2-2 交替
    (8, 7, 7, 8, 8, 7, 7, 8),   # G J J G G J J G   交叉动机
    (8, 8, 8, 7, 7, 8, 7, 8),   # G G G J J G J G   收束三连 + 交替
)


def detect_chorus_sections(audio, thresh=0.66, smooth=13, merge=4.0, min_len=10.0):
    """用 3.25s 滚动 RMS 能量自动检测高能量副歌段（≥0.66 且持续 ≥10s，短间断 <4s 合并）。
    返回 [(start, end)]（秒，来自 rms_envelope 的时间轴）。"""
    if audio is None or len(audio) < SR * 15:
        return []
    rt, rn = rms_envelope(audio)
    if len(rt) < smooth + 2:
        return []
    sm = np.convolve(rn, np.ones(smooth) / float(smooth), mode='same')
    mask = sm >= thresh
    runs = []
    i = 0
    while i < len(mask):
        if not mask[i]:
            i += 1
            continue
        j = i
        while j + 1 < len(mask) and mask[j + 1]:
            j += 1
        t0, t1 = float(rt[i]), float(rt[j])
        if runs and t0 - runs[-1][1] < merge:
            runs[-1] = (runs[-1][0], t1)
        else:
            runs.append((t0, t1))
        i = j + 1
    return [(a, b) for a, b in runs if b - a >= min_len]


def _refine_sections(hits, grid, sections, diff, p, onsets=None, gaps=None):
    """副歌人工级编排（模仿官方手摆的固定动机）：
    1) 补洞：副歌里相邻音符空档 >1.3s 时，把之前被配额筛掉的起音拉回来补上（网格吸附、≥0.33s 间距）；
    2) 固定动机换轨：按 2 小节块套 MOTIFS（M0→M1→M2→M3，8 小节一句，下一句整体翻轨 G↔J），
       不再随机连点；块内按音符序号依次取动机轨道；
    3) 重拍双押：每块首拍（±3 个 16 分格内最近的音符）改 7+8 双押，双押间隔 ≥0.9s，避开缺口；
    4) 长按收句：每 4 小节句最后一个空档够大的非双押音符升级为长按（0.44~1.32s，8 分网格量化，避开缺口）。
    缺口内部音符（None 缺口区间）不改轨道/不加双押长按，交给 _enforce_gaps 兜底。"""
    gaps = gaps or []
    hard = diff == 'hard'
    step = grid.step
    unit8 = step * 2.0
    stats = {'sections': [], 'fill_added': 0, 'chords': 0, 'holds': 0}

    def in_gap(t):
        return any(g0 - 0.02 <= t <= g1 + 0.02 for g0, g1 in gaps)

    for (ws, we) in sections:
        a, b = ws - 1.0, we + 0.5
        # ── 1) 补洞：拉回被配额筛掉的起音 ──
        if onsets:
            sec_hits = sorted([h for h in hits if a <= h['t'] <= b], key=lambda h: h['t'])
            existing = [h['t'] for h in sec_hits]
            added = []
            for t0, t1 in zip(existing, existing[1:]):
                if t1 - t0 <= 1.30:
                    continue
                cands = []
                for ot, os_ in onsets:
                    if ot <= t0 + 0.30 or ot >= t1 - 0.30 or os_ < 0.14:
                        continue
                    g = grid.snap(ot)
                    if g <= t0 + 0.30 or g >= t1 - 0.30 or in_gap(g):
                        continue
                    if any(abs(g - x) < 0.33 for x in existing + cands):
                        continue
                    if any(abs(g - h['t']) < 0.33 for h in hits):
                        continue
                    cands.append(g)
                    added.append(g)
                # 合并相邻太近（>0.33 已保证）
            for g in added:
                hits.append({'t': float(g), 's': 0.30, 'e': 0.5, 'score': 0.35, 'lane': TRACK_GROUND,
                             'chord': False, 'orb': None, 'fixed': False, 'src': 'fill'})
                stats['fill_added'] += 1
        hits.sort(key=lambda h: h['t'])
        sec_hits = [h for h in hits if a <= h['t'] <= b]
        if len(sec_hits) < 8:
            continue
        anchor = sec_hits[0]['t']
        stats['sections'].append((round(anchor, 2), round(sec_hits[-1]['t'], 2), len(sec_hits)))

        # ── 2) 清掉重复段旧长按（缺口里的保护不动），保留 _assign_tracks 的多元动作与双押编排 ──
        for h in sec_hits:
            if in_gap(h['t']):
                h['gap_protect'] = True
                continue
            h['orb'] = None
            if h.get('fixed') or h.get('multi'):
                continue

        kk_of = {}
        for h in sec_hits:
            kk = int(round((h['t'] - anchor) / step))
            kk_of[id(h)] = kk

        sec_hits.sort(key=lambda h: h['t'])
        g_sorted = sorted(hits, key=lambda h: h['t'])
        g_idx = {id(h): i for i, h in enumerate(g_sorted)}

        def prev_next(h):
            gi = g_idx[id(h)]
            pt = g_sorted[gi - 1]['t'] if gi > 0 else -99.0
            nt = g_sorted[gi + 1]['t'] if gi + 1 < len(g_sorted) else 999.0
            return h['t'] - pt, nt - h['t']

        # ── 3) 乐句重拍双押：Normal 每 4 拍小节首拍附近出 1 个；Hard 每 2 拍补 1 个，间隔足够才出 ──
        last_chord = -1e9
        existing_chords = [h['t'] for h in sec_hits if h.get('chord') and not h.get('gap_protect')]
        bstep = 8 if hard else 16
        blocks = sorted(set(kk_of[id(h)] // bstep for h in sec_hits))
        for blk in blocks:
            k0 = blk * bstep
            cand = [h for h in sec_hits if id(h) in kk_of and kk_of[id(h)] // bstep == blk
                    and abs(kk_of[id(h)] - k0) <= 2
                    and not h.get('gap_protect') and not h.get('fixed') and not h.get('multi')]
            if not cand:
                continue
            cand.sort(key=lambda h: abs(kk_of[id(h)] - k0))
            h = cand[0]
            if h.get('chord'):
                continue
            pdt, ndt = prev_next(h)
            if pdt < 0.21 or ndt < 0.21:
                continue
            if h['t'] - last_chord < (0.82 if hard else 0.9):
                continue
            if any(abs(h['t'] - ct) < (0.72 if hard else 0.85) for ct in existing_chords):
                continue
            h['chord'] = True
            existing_chords.append(h['t'])
            last_chord = h['t']
            stats['chords'] += 1

        # ── 4) 长按收句：Normal 每 4 小节 1 个；Hard 每 2 小节 1 个；只看同轨下一个音符/双押/连打 ──
        if sec_hits:
            kk_max = max(kk_of.values())
            ph_step = 32 if hard else 64
            n_phr = kk_max // ph_step + 1
            for ph in range(n_phr):
                lo, hi = ph * ph_step, (ph + 1) * ph_step
                cands = [h for h in sec_hits if id(h) in kk_of and lo <= kk_of[id(h)] < hi
                         and not h.get('gap_protect') and not h.get('fixed') and not h.get('chord') and not h.get('orb') and not h.get('multi')]
                for h in reversed(cands):
                    gi = g_idx[id(h)]
                    pdt, ndt = prev_next(h)
                    lane0 = int(h.get('lane', 8))
                    nt = 999.0
                    for q in g_sorted[gi + 1:]:
                        if q.get('chord') or q.get('multi') or int(q.get('lane', 8)) == lane0 or q.get('orb'):
                            nt = q['t'] - h['t']; break
                    if nt < p['hold_min_gap'] - 1e-6:
                        continue
                    maxdur = min(p['hold_max'], nt - 0.16)
                    # 同轨下一个音符之前要收住（看全曲下一个音符，不只看本段）
                    for q in g_sorted[gi + 1:]:
                        if q.get('chord') or int(q.get('lane', 8)) == int(h['lane']) or q.get('orb'):
                            maxdur = min(maxdur, q['t'] - h['t'] - 0.12)
                            break
                    # 不横跨悬崖缺口（缺口交给专门覆盖策略）
                    for g0, g1 in gaps:
                        if h['t'] < g0 < h['t'] + maxdur + 0.05:
                            maxdur = min(maxdur, g0 - h['t'] - 0.12)
                    dur = math.floor(maxdur / unit8 + 1e-9) * unit8
                    if dur < p['hold_min'] - 1e-6:
                        continue
                    h['orb'] = round(float(dur), 3)
                    stats['holds'] += 1
                    break
        for h in sec_hits:
            h.pop('gap_protect', None)
    hits.sort(key=lambda h: h['t'])
    return stats


def _place_multihits(hits, sections, grid, road, diff, rng, bpm, duration):
    """在副歌/高潮段合适位置加入官方连打键（CRAFormatDataNoteMultiHit）：
    只在没有缺口/坡道切换、前后留白充足的乐句里放；Normal 少而短，Hard 更多更长。"""
    hard = diff == 'hard'
    if duration < 32.0:
        return 0
    if hard:
        want = 2 if duration < 75 else (3 if duration < 150 else 4)
    else:
        want = 1 if duration >= 50 else 0
    if want <= 0:
        return 0
    beat = 60.0 / max(60.0, float(bpm))
    gaps = (road or {}).get('gaps', []) or []
    slopes = (road or {}).get('slopes', []) or []

    def overlaps_gap(a, b):
        return any(not (b < g0 - 0.15 or a > g1 + 0.15) for g0, g1 in gaps)

    def overlaps_slope(a, b):
        return any(not (b < s['t0'] - 0.15 or a > s['t1'] + 0.15) for s in slopes)

    windows = []
    for (ws, we) in (sections or []):
        if we - ws >= 4.5:
            windows.append((max(6.0, ws + 0.4), min(duration - 4.0, we - 0.4)))
    if not windows:
        # 无副歌检测：用中段高分起音附近做候选
        if len(hits) >= 8:
            order = sorted(range(len(hits)), key=lambda i: -hits[i]['e'])
            for idx in order[:6]:
                t = hits[idx]['t']
                if 8.0 <= t <= duration - 8.0:
                    windows.append((t - 4.0, t + 4.0))
    if not windows:
        return 0
    placed = []
    attempts = 0
    while len(placed) < want and attempts < 90:
        attempts += 1
        ws, we = windows[int(rng.randint(len(windows)))]
        if we - ws < 2.5:
            continue
        dur_mul = float(rng.choice([1.5, 2.0])) if hard else 1.0
        mdur = min(1.65 if hard else 0.95, max(0.58, beat * dur_mul))
        lo = ws + 0.6
        hi = we - mdur - 0.6
        if hi <= lo:
            continue
        # 起点吸附到 16 分网格
        t0 = grid.ceil(lo + float(rng.rand()) * min(2.5, hi - lo))
        t0 = round(t0, 3)
        if t0 + mdur > duration - 3.0:
            continue
        if any(abs(t0 - pt) < 4.2 for pt in placed):
            continue
        if overlaps_gap(t0 - 0.15, t0 + mdur + 0.15) or overlaps_slope(t0 - 0.15, t0 + mdur + 0.15):
            continue
        # 连打区间内不能有缺口/坡道/缺口保护音符；其余普通音符（含双押/普通长按）可为连打腾位
        near = [h for h in hits if t0 - 0.16 <= h['t'] <= t0 + mdur + 0.16]
        if any(h.get('fixed') or h.get('multi') or h.get('src') in ('gap', 'gaphold', 'doublehold') for h in near):
            continue
        # 当前还没有随机长按（本函数在 _assign_holds 之前运行），如有则由后续不再补在连打区间
        drop = set(id(h) for h in hits if t0 - 0.06 <= h['t'] <= t0 + mdur + 0.06)
        if drop:
            hits[:] = [h for h in hits if id(h) not in drop]
        lane = TRACK_GROUND if (len(placed) % 2 == 0) else TRACK_JUMP
        # Hard 偶尔在连打结束瞬间接一个对侧跳跃收尾（若末拍附近没有音符，由后续重排自然补）
        hits.append({'t': float(t0), 's': 0.72, 'e': 0.85, 'score': 0.92, 'lane': lane,
                     'chord': False, 'orb': None, 'fixed': True, 'src': 'multihit', 'multi': float(round(mdur, 3))})
        placed.append(t0)
    hits.sort(key=lambda h: h['t'])
    return len(placed)


def _add_double_holds(hits, grid, road, diff, rng, bpm, duration):
    """Hard 专属：双长按（上轨跳跃长按 + 下轨地面长按同时按住），挑选实心段的空档长按配对，绝不跨缺口。"""
    if diff != 'hard' or duration < 30.0:
        return 0
    gaps = (road or {}).get('gaps', []) or []

    def in_gap_span(a, b):
        return any(not (b < g0 - 0.05 or a > g1 + 0.05) for g0, g1 in gaps)

    cands = []
    for h in hits:
        if not h.get('orb') or h.get('simul') or h.get('fixed') or h.get('src') == 'gaphold':
            continue
        if int(h.get('lane', 8)) not in (7, 8):
            continue
        if h['orb'] < max(0.60, 60.0 / max(60.0, bpm) * 1.0):
            continue
        a, b = h['t'], h['t'] + h['orb']
        if in_gap_span(a - 0.1, b + 0.1):
            continue
        opp = 8 if int(h['lane']) == 7 else 7
        bad = False
        for q in hits:
            if q is h:
                continue
            if q['t'] >= a - 0.12 and q['t'] <= b + 0.12:
                if q.get('orb') or q.get('chord') or q.get('multi') or q.get('src') in ('gap', 'gaphold'):
                    bad = True; break
                if int(q.get('lane', 8)) == opp:
                    bad = True; break
            elif q.get('orb') and int(q.get('lane', 8)) == opp:
                qb = q['t'] + q['orb']
                if not (qb < a - 0.08 or q['t'] > b + 0.08):
                    bad = True; break
        if not bad:
            cands.append(h)
    want_target = 2 if duration < 95 else 3
    want = min(want_target, len(cands))
    idxs = list(range(len(cands)))
    rng.shuffle(idxs)
    done = 0
    for ci in idxs:
        if done >= want:
            break
        h = cands[ci]
        if h.get('simul'):
            continue
        opp = 8 if int(h['lane']) == 7 else 7
        # 再次确认时间段与上次配对不重叠
        a, b = h['t'], h['t'] + h['orb']
        clash = False
        for q in hits:
            if q is h:
                continue
            if a - 0.10 <= q['t'] <= b + 0.10 and (q.get('orb') or q.get('chord') or q.get('multi') or int(q.get('lane', 8)) == opp):
                clash = True; break
        if clash:
            continue
        h['simul'] = True
        hits.append({'t': float(h['t']), 's': 0.6, 'e': h.get('e', 0.5), 'score': 0.7, 'lane': opp,
                     'chord': False, 'orb': float(h['orb']), 'fixed': True, 'src': 'doublehold', 'simul': True})
        done += 1
    # 兜底：Hard 谱面较密时找不到「对侧完全空档」，主动在强拍/副歌实心段清出双长按窗口（不动 multi/缺口/连打/长按）
    if done < want_target:
        beat = 60.0 / max(60.0, bpm)
        dur_h = max(0.62, beat * (1.0 if duration < 120 else 1.25))
        cand_t = []
        n8 = int(duration / (beat * 0.5))
        for i in range(8, n8 - 8):
            tt = i * beat * 0.5
            if in_gap_span(tt - 0.25, tt + dur_h + 0.25):
                continue
            # 避开已有 multi/gap 保护音符与已有 doublehold
            prot = False
            for q in hits:
                if q.get('multi') or q.get('src') in ('gap', 'gaphold', 'doublehold'):
                    if q['t'] < tt + dur_h + 0.35 and q['t'] + max(0.0, q.get('multi') or q.get('orb') or 0.0) > tt - 0.35:
                        prot = True; break
            if prot:
                continue
            cand_t.append(tt)
        if cand_t:
            # 优先在强拍（整拍）与副歌附近
            cand_t.sort(key=lambda x: (0 if abs(x / beat - round(x / beat)) < 0.03 else 1, rng.rand()))
            for tt in cand_t:
                if done >= want_target:
                    break
                a, b = tt, tt + dur_h
                # 窗口内 lane 7/8 若已有保护音符则跳过
                bad = False
                for q in hits:
                    if int(q.get('lane', 8)) in (7, 8) and q['t'] <= b + 0.10 and (q['t'] + max(0.0, q.get('orb') or 0.0)) >= a - 0.10:
                        if q.get('orb') or q.get('multi') or q.get('chord') or q.get('fixed') or q.get('src') in ('gap', 'gaphold', 'doublehold'):
                            bad = True; break
                if bad:
                    continue
                # 清掉 7/8 轨窗口内的普通点击音符，腾出双手长按位置（其他轨音符保留，不影响手感）
                drop = set()
                for q in hits:
                    if int(q.get('lane', 8)) in (7, 8) and a - 0.10 <= q['t'] <= b + 0.10 and not q.get('multi'):
                        drop.add(id(q))
                if drop:
                    hits[:] = [q for q in hits if id(q) not in drop]
                for ln in (8, 7):
                    hits.append({'t': float(tt), 's': 0.6, 'e': 0.5, 'score': 0.7, 'lane': ln,
                                 'chord': False, 'orb': float(dur_h), 'fixed': True, 'src': 'doublehold', 'simul': True})
                done += 1
    hits.sort(key=lambda h: h['t'])
    return done


def build_notes(onsets, bpm, diff, duration, audio=None, none_gaps=None, lead_in=2.5, road=None,
                target_level=None, sections=None, seed=20261226):
    """onsets → hits（dict 列表，含 t/lane/chord/orb/multi/simul/fixed）。"""
    p = DIFFS[diff]
    rt = rn = None
    if audio is not None:
        rt, rn = rms_envelope(audio)
    grid = BeatGrid(onsets, 60.0 / bpm, div=p['div'], win=8.0)
    if road is not None:
        gaps = [tuple(g) for g in road.get('gaps', [])]
    else:
        gaps = list(none_gaps or [])
    if sections is None and audio is not None:
        sections = detect_chorus_sections(audio)
    sections = sections or []
    target_heads = target_notes_for_level(target_level if target_level else DEFAULT_TARGET.get(diff, 5), bpm, duration, diff)
    hits = _candidates(onsets, grid, diff, duration, rt, rn, lead_in=lead_in, target_heads=target_heads)
    if not hits:
        return [], grid
    rng = np.random.RandomState(seed + (0 if diff == 'normal' else 17))
    _assign_tracks(hits, diff, rng, grid=grid, road=road)
    skip_windows = []
    ref = {'sections': [], 'fill_added': 0, 'chords': 0, 'holds': 0}
    if sections:
        ref = _refine_sections(hits, grid, sections, diff, p, onsets=onsets, gaps=gaps)
        skip_windows = [(a, b) for (a, b, _) in ref['sections']]
    if gaps:
        added, fixed = _enforce_gaps(hits, gaps, grid, p, rng=rng, diff=diff)
        if added or fixed:
            print('[gaps] enforced: added=%d fixed=%d (gaps=%d)' % (added, fixed, len(gaps)))
    _place_multihits(hits, sections, grid, road, diff, rng, bpm, duration)
    _assign_holds(hits, diff, grid, rng, skip_windows=skip_windows, gaps=gaps)
    if gaps:
        added2, fixed2 = _enforce_gaps(hits, gaps, grid, p, rng=rng, diff=diff)
        if added2 or fixed2:
            print('[gaps] post-enforced: added=%d fixed=%d' % (added2, fixed2))
    _add_double_holds(hits, grid, road, diff, rng, bpm, duration)
    # 目标等级微调：音符头数明显超出目标时，裁掉低分非保护普通音符
    target_cap = int(target_heads * 1.16) + 8
    if len(hits) > target_cap:
        removable = [h for h in hits if (not h.get('fixed')) and (not h.get('orb')) and (not h.get('multi')) and (not h.get('chord')) and h.get('src') not in ('gap', 'gaphold', 'doublehold')]
        removable.sort(key=lambda h: h.get('score', 0.0))
        need = len(hits) - target_cap
        drop = set(id(h) for h in removable[:need])
        hits[:] = [h for h in hits if id(h) not in drop]
    hits.sort(key=lambda h: h['t'])
    grid.refine = ref
    grid.road = road
    grid.target_heads = target_heads
    return hits, grid


def ascii_name(s):
    """谱面头 aMusicName 仅接受 ASCII（256 字节），非 ASCII 字符转下划线。"""
    s = ''.join(c if 32 <= ord(c) < 127 else '_' for c in str(s)).strip('_ ')
    return s[:60] or 'Workshop Track'


# ───────────────────────── 舞台地面预设 ─────────────────────────
def ground_schedule(end_t, cycle=46.0):
    """舞台地面节奏（仿官方分段）：
    每 46s 一个循环：0~14s 厚草地 Default(0) → 14~22s 细地面 Thin(1) → 22~36s 厚草地 →
    36~43s 断续平台「Thin 1.05s + None 0.32s ×3 → Thin 1.05s + None 0.97s(长缺口·跳跃长按) → Thin 0.87s」→ 43~46s 厚草地。
    None 只是短缺口或 0.97s 长缺口（长缺口由跳跃长按覆盖）；临近结尾 4 秒内不放缺口，尾声回到实心。
    返回 [(time, value)]（仅记录变化点，首个为 (0,0)）。"""
    scheduled = []
    cur = [None]

    def emit(t, v):
        if t < 0 or t >= end_t - 0.2:
            return
        if v != cur[0]:
            scheduled.append((float(t), int(v)))
            cur[0] = int(v)

    cs = 0.0
    broken_pat = [(0.0, 1), (1.05, 2), (1.37, 1), (2.42, 2), (2.74, 1), (3.79, 2),
                  (4.11, 1), (5.16, 2), (6.13, 1)]
    while cs < end_t - 1.0:
        emit(cs, 0)
        emit(cs + 14.0, 1)
        emit(cs + 22.0, 0)
        b0, b1 = cs + 36.0, cs + 43.0
        if b1 <= end_t - 4.0:
            for dt, v in broken_pat:
                emit(b0 + dt, v)
        emit(cs + 43.0, 0)
        cs += cycle
    emit(end_t - 1.5, 0)
    if not scheduled or scheduled[0][0] > 0.0:
        scheduled.insert(0, (0.0, 0))
    return scheduled


def gaps_from_schedule(sched, end_t):
    gaps = []
    for i, (t, v) in enumerate(sched):
        if v != 2:
            continue
        t2 = sched[i + 1][0] if i + 1 < len(sched) else end_t
        if t2 - t > 0.05:
            gaps.append((float(t), float(t2)))
    return gaps


def make_chart(audio_path, out_bytes, music_name='Workshop Track', difficulty='normal',
               max_events=None, progress=None, theme=1, target_level=None, road=None):
    """端到端：音频 → .bytes（+ 同名 .road.json 跑道数据）。theme=官方 EFFTheme 枚举；target_level=目标等级。"""
    log = progress or (lambda *a: None)
    import chartgen, make_chart as mc
    assert difficulty in DIFFS, difficulty
    p = DIFFS[difficulty]
    hard = difficulty == 'hard'
    log('解码音频…')
    x = decode_mono(audio_path)
    duration = len(x) / SR if len(x) else 0.0
    if duration < 5:
        raise RuntimeError('音频太短或解码失败: %.2fs' % duration)
    log('计算节奏特征… %.1fs' % duration)
    flux, hop_t = onset_strength(x)
    bpm = estimate_bpm(flux, hop_t)
    onsets = pick_peaks(flux, hop_t, min_gap=0.09, k=1.05, floor=0.05)
    log('估测 BPM %.1f，检出起音 %d 个' % (bpm, len(onsets)))

    sig, hdr, lst0, items = chartgen.load_parts(SRC_CHART)
    tpl = mc.crystal_tpl(items)
    orb_t = mc.orb_tpl(items)
    coin_t = mc.coin_tpl(items)
    # 官方 MultiHit 模板（取自官方 Hard 曲 luckycoaster：CRAFormatDataNoteMultiHit）
    multi_t = None
    try:
        hard_src = os.path.join(HERE, 'src', 'FreePlay_track.luckycoaster_1.bytes')
        if os.path.exists(hard_src):
            _sH, _hH, _lH, itemsH = chartgen.load_parts(hard_src)
            for itH in itemsH:
                if str(itH.get('__class__', '')).endswith('CRAFormatDataNoteMultiHit'):
                    multi_t = copy.deepcopy(itH); break
    except Exception as e:
        log('⚠ 读取官方 MultiHit 模板失败: %s' % e)
    base_skel = mc.skeleton(items)
    # 修正骨架里的 EndOfTrack 到歌曲结尾（原始来自模板曲 ~125.8s）
    end_t = duration + 1.2
    for it in base_skel:
        cls0 = str(it.get('__class__', ''))
        if cls0.endswith('CRAFormatDataEndOfTrack'):
            it['fTimePlay'] = float(end_t)
            it['fTimeTrack'] = float(end_t) * mc.SPEED
        elif cls0.endswith('CRAFormatDataFFChangeTheme'):
            it['eFFTheme'] = {'__class__': 'FormatLiora.EFFTheme', 'value__': int(theme)}

    # ── 跑道（缺口 + 坡道）先于音符生成，让音符编排严格遵循跑道轨迹 ──
    sections0 = detect_chorus_sections(x)
    if road is None:
        rd = make_road(end_t, bpm, duration, difficulty, sections=sections0,
                       seed=int(duration * 100) + int(bpm * 7) + (101 if hard else 0))
    else:
        rd = road
        if 'gaps' not in rd or 'slopes' not in rd or 'ground_events' not in rd or 'angle_events' not in rd:
            ev0 = road_events(rd, end_t)
            rd = dict(rd); rd.update(ev0)
    log('跑道编排：%d 个缺口、%d 段坡道' % (len(rd.get('gaps', [])), len(rd.get('slopes', []))))

    def extend_stage_presets(skel):
        SPEED = mc.SPEED
        ground_tpl = angle_tpl = mood_tpl = None
        for it in skel:
            cls = it['__class__']
            if cls.endswith('CRAFormatDataFFChangeGroundPreset') and ground_tpl is None: ground_tpl = copy.deepcopy(it)
            elif cls.endswith('CRAFormatDataFFChangeAnglePreset') and angle_tpl is None: angle_tpl = copy.deepcopy(it)
            elif cls.endswith('CRAFormatDataFFChangeMoodPreset') and mood_tpl is None: mood_tpl = copy.deepcopy(it)
        hid = 50000
        if ground_tpl is not None and end_t > 2.0:
            skel[:] = [it for it in skel if not it['__class__'].endswith('CRAFormatDataFFChangeGroundPreset')]
            for e0 in rd.get('ground_events', [{'t': 0.0, 'v': 0}]):
                g = copy.deepcopy(ground_tpl)
                g['iFormatDataGroupID'] = 0; g['iFormatDataLinkedID'] = 0
                g['eFFGroundPreset'] = {'__class__': 'FormatLiora.EFFGroundPreset', 'value__': int(e0.get('v', 0))}
                t = float(e0.get('t', 0.0))
                g['fTimePlay'] = t; g['fTimeTrack'] = t * SPEED
                g['hFormatDataID'] = hid; hid += 1
                skel.append(g)
        if angle_tpl is not None and end_t > 2.0:
            # 清掉模板原有的角度事件（包括 119.35s 的回正），全部改用 runway 的坡道编排
            skel[:] = [it for it in skel if not it['__class__'].endswith('CRAFormatDataFFChangeAnglePreset')]
            for e0 in rd.get('angle_events', [{'t': 0.0, 'v': 0}]):
                e = copy.deepcopy(angle_tpl)
                e['eFFAnglePreset'] = {'__class__': 'FormatLiora.EFFAnglePreset', 'value__': int(e0.get('v', 0))}
                e['iFormatDataGroupID'] = 0; e['iFormatDataLinkedID'] = 0
                t = float(e0.get('t', 0.0))
                e['fTimePlay'] = t; e['fTimeTrack'] = t * SPEED
                e['hFormatDataID'] = hid; hid += 1
                skel.append(e)
        last_g = 119.35
        if end_t > last_g + 5.0 and mood_tpl is not None:
            marks = [(last_g + 1.5, 1)]
            mid = last_g + (end_t - last_g) * 0.55
            if mid > last_g + 8.0: marks.append((mid, 0))
            fin = end_t - 45.0
            if fin > last_g + 12.0: marks.append((fin, 2))
            for tt, val in marks:
                e = copy.deepcopy(mood_tpl)
                e['eFFMoodPreset'] = {'__class__': 'FormatLiora.EFFMoodPreset', 'value__': val}
                e['iFormatDataGroupID'] = 0; e['iFormatDataLinkedID'] = 0
                e['fTimePlay'] = float(tt); e['fTimeTrack'] = float(tt) * SPEED
                e['hFormatDataID'] = hid; hid += 1
                skel.append(e)
        return True

    extend_stage_presets(base_skel)
    none_gaps = [tuple(g) for g in rd.get('gaps', [])]
    log('地面预设：%d 个缺口、%d 段坡道' % (len(none_gaps), len(rd.get('slopes', []))))

    tl = int(target_level) if target_level else DEFAULT_TARGET.get(difficulty, 5)
    hits, grid = build_notes(onsets, bpm, difficulty, duration, audio=x, none_gaps=none_gaps, road=rd,
                             target_level=tl, sections=sections0, seed=int(duration * 13) + int(bpm * 3) + (5 if hard else 0))
    log('生成音符 %d 个（目标 Lv.%d；多形态编排：地面/跳跃长按、双长按、连打、双押），写入谱面…' % (len(hits), tl))

    # 官方交互标记：长按期间击打另一轨（跳跃长按下方地面单击 / 地面长按上方跳跃单击）→ interactor=1 + simultaneous=True，
    # 触发官方“空中下劈/反向击打”动画（否则游戏按普通地面挥砍处理，出现“人在空中跑、剑在头上飞”）。
    hold_intervals = {TRACK_JUMP: [], TRACK_GROUND: []}
    for h in hits:
        if h.get('orb'):
            lane0 = int(h.get('lane', TRACK_GROUND))
            dur0 = float(h['orb'])
            if dur0 > 0.05 and lane0 in hold_intervals:
                hold_intervals[lane0].append((float(h['t']), float(h['t']) + dur0))

    def during_opposite_hold(tt, lane):
        opp = TRACK_GROUND if lane == TRACK_JUMP else TRACK_JUMP
        return any(a + 0.03 < tt < b - 0.03 for a, b in hold_intervals[opp])

    def make_coin_streams(hs):
        """黄色星星（Coin）流：始终保留（不再被删掉）。在音符空白段铺连续星星流，
        不足时用尾声/间奏补足，八分音符间距，8/7 轨交替并带小弧线。"""
        spans = []
        for h in hs:
            t0 = float(h['t'])
            d0 = float(h.get('orb') or 0.0)
            m0 = float(h.get('multi') or 0.0)
            spans.append((t0, t0 + max(d0, m0) + 0.10))
        spans.sort()
        merged = []
        for a, b in spans:
            if merged and a <= merged[-1][1] + 0.22:
                merged[-1] = (merged[-1][0], max(merged[-1][1], b))
            else:
                merged.append((a, b))
        empty = []
        prev = 1.2
        for a, b in merged:
            if a - prev >= 0.85:
                empty.append((prev, a - 0.05))
            prev = max(prev, b)
        if end_t - 1.1 - prev >= 0.85:
            empty.append((prev + 0.05, end_t - 1.1))
        wanted = 3 if hard else 2
        picked = []
        for a, b in sorted(empty, key=lambda g: -(g[1] - g[0])):
            mid = (a + b) * 0.5
            if all(abs(mid - (pa + pb) * 0.5) >= 14.0 for pa, pb in picked):
                picked.append((a, b))
            if len(picked) >= wanted:
                break
        if not picked:
            # 兜底：尾声最后空档
            a = max(1.5, min(end_t - 3.0, (merged[-1][1] if merged else 2.0) + 0.25))
            b = max(a + 0.9, end_t - 1.0)
            picked = [(a, b)]
        coin_step = min(0.30, max(0.16, (60.0 / max(60.0, bpm)) / 2.0))
        coins = []
        for a, b in sorted(picked):
            dur = max(0.6, b - a)
            n = int((dur - 0.28) / coin_step) + 1
            n = max(4, min(10, n))
            total_w = (n - 1) * coin_step
            start = a + max(0.05, (dur - total_w) * 0.5)
            for i in range(n):
                # 8 轨为主，每 4 颗抬到 7 轨做上扬弧线；第 3 颗偶尔跳跃增加层次
                lane = TRACK_JUMP if (i % 4 == 3 or (i % 7 == 5)) else TRACK_GROUND
                coins.append((round(start + i * coin_step, 3), lane))
        if len(coins) < 8:
            # 极密谱面兜底：在最后 3 秒空档铺 6 颗星星
            st = max(end_t - 3.2, 1.5)
            for i in range(6):
                coins.append((round(st + i * coin_step, 3), TRACK_JUMP if i % 3 == 2 else TRACK_GROUND))
        return coins

    def make_multi(t, lane, dur, hid, gid):
        if multi_t is None:
            return mc.new_orb(orb_t, t, lane, dur, hid, gid, simultaneous=False)
        c = copy.deepcopy(multi_t)
        c['fTimePlay'] = float(t); c['fTimeTrack'] = float(t) * mc.SPEED
        c['fLongNotePairTimePlay'] = float(t + dur); c['fLongNotePairTimeTrack'] = float(t + dur) * mc.SPEED
        c['iTrackIndexStart'] = int(lane); c['iTrackIndexEnd'] = int(lane)
        c['hFormatDataID'] = int(hid); c['iFormatDataGroupID'] = int(gid); c['iFormatDataLinkedID'] = 0
        c['bAutoHit'] = False; c['iHitCount'] = 0
        c['iReserve1'] = 0; c['iReserve2'] = 0; c['fReserve1'] = 0.0; c['fReserve2'] = 0.0
        return c

    def build_with(hs):
        ev_notes = []
        hid = 7000
        gid = 500
        hold_n = 0
        chord_n = 0
        cross_n = 0
        multi_n = 0
        double_n = 0
        simul_gids = {}
        for h in hs:
            t = float(h['t'])
            lane = int(h.get('lane', TRACK_GROUND))
            if h.get('multi'):
                ev_notes.append((t, make_multi(t, lane, float(h['multi']), hid, gid)))
                gid += 1; hid += 1; multi_n += 1
            elif h.get('orb'):
                simul = bool(h.get('simul'))
                key = round(t, 3)
                if simul and key in simul_gids:
                    use_gid = simul_gids[key]
                else:
                    use_gid = gid
                    if simul:
                        simul_gids[key] = gid
                    gid += 1
                ev_notes.append((t, mc.new_orb(orb_t, t, lane, float(h['orb']), hid, use_gid, simultaneous=simul)))
                hid += 1; hold_n += 1
                if simul:
                    double_n += 1
            elif h.get('chord'):
                # 官方双押：地面音符 interactor=1（下劈命中）、跳跃音符 interactor=0，两者 simultaneous=True
                ev_notes.append((t, mc.new_crystal(tpl, t, TRACK_JUMP, hid, simultaneous=True, interactor=0))); hid += 1
                ev_notes.append((t, mc.new_crystal(tpl, t, TRACK_GROUND, hid, simultaneous=True, interactor=1))); hid += 1
                chord_n += 1
            else:
                cross = during_opposite_hold(t, lane)
                if cross:
                    cross_n += 1
                ev_notes.append((t, mc.new_crystal(tpl, t, lane, hid, simultaneous=cross, interactor=1 if cross else 0))); hid += 1
        coins = make_coin_streams(hs)
        coin_n = len(coins)
        for ct, cl in coins:
            ev_notes.append((ct, mc.new_coin(coin_t, ct, cl, hid))); hid += 1
        ev = [(q['fTimePlay'], q) for q in base_skel] + ev_notes
        ev.sort(key=lambda pr: (pr[0], pr[1]['__class__'], pr[1].get('hFormatDataID', 0)))
        lst_items = [q for _, q in ev]
        for i, q in enumerate(lst_items):
            q['iFormatDataIndex'] = i
        return lst_items, hold_n, chord_n, coin_n, multi_n, double_n

    def write(hs, total=65536):
        chart_items, hold_n, chord_n, coin_n, multi_n, double_n = build_with(hs)
        chartgen.set_char_array(hdr['aMusicName'], ascii_name(music_name))
        lst = dict(lst0)
        lst['_items'] = chart_items
        lst['_size'] = len(chart_items)
        raw = chartgen.build_bytes(sig, hdr, lst, total=total)
        return raw, len(chart_items), hold_n, chord_n, coin_n, multi_n, double_n

    # 缓冲区自动扩容（部署阶段 build_slots 会按实际字节数扩容 TextAsset）：先扩缓冲区，最大 1MiB 仍不够才裁剪音符
    totals = [65536, 131072, 262144, 524288, 1048576]
    ti = 0
    while True:
        try:
            raw, ev_count, hold_count, chord_count, coin_count, multi_count, double_hold_count = write(hits, totals[ti])
            break
        except AssertionError as e:
            if ti < len(totals) - 1:
                ti += 1
                log('谱面 %d 音符超过 %d 字节缓冲区，扩容到 %d 字节并重试…' % (len(hits), totals[ti - 1], totals[ti]))
                continue
            log('事件超长(%s)，裁剪音符重试…' % (e,))
            droppable = [h for h in hits if not h.get('fixed') and not h.get('orb') and not h.get('chord') and not h.get('multi')]
            if len(droppable) <= 4:
                raise
            droppable.sort(key=lambda h: h['score'])
            n_drop = max(4, int(len(droppable) * 0.10))
            drop = set(id(h) for h in droppable[:n_drop])
            hits = [h for h in hits if id(h) not in drop]

    os.makedirs(os.path.dirname(os.path.abspath(out_bytes)), exist_ok=True)
    with open(out_bytes, 'wb') as f:
        f.write(raw)

    # 跑道数据 sidecar（与谱面同名 .road.json）：供编辑器可视化与二次编辑，游戏读取 .bytes 内已写入的原生事件
    ev_fin = road_events(rd, end_t)
    road_doc = {
        'version': 2, 'difficulty': difficulty, 'duration': round(duration, 3), 'end_t': round(end_t, 3),
        'bpm': round(bpm, 1), 'source': rd.get('source', 'auto'), 'target_level': int(tl),
        'gaps': [{'t0': float(g[0]), 't1': float(g[1])} for g in ev_fin['gaps']], 'slopes': ev_fin['slopes'],
        'ground_events': ev_fin['ground_events'], 'angle_events': ev_fin['angle_events'],
    }
    road_path = os.path.splitext(os.path.abspath(out_bytes))[0] + '.road.json'
    save_road(road_doc, road_path)

    cov_ok, cov_total, cov_bad = verify_gaps(hits, none_gaps)
    # 音符形态统计
    lanes = [int(h.get('lane', TRACK_GROUND)) for h in hits]
    runs = []
    cur = 1
    for i in range(1, len(lanes)):
        if lanes[i] == lanes[i - 1] and not hits[i].get('chord') and not hits[i - 1].get('chord'):
            cur += 1
        else:
            runs.append(cur); cur = 1
    if lanes: runs.append(cur)
    level_actual = compute_level(len(hits), bpm, duration, difficulty)
    stats = {
        'duration': round(duration, 2), 'bpm': round(bpm, 1), 'difficulty': difficulty,
        'notes': len(hits), 'note_heads': len(hits),
        'holds': hold_count, 'chords': chord_count, 'coins': coin_count, 'multihits': multi_count,
        'double_holds': double_hold_count,
        'jump_holds': len([h for h in hits if h.get('orb') and int(h['lane']) == TRACK_JUMP]),
        'ground_holds': len([h for h in hits if h.get('orb') and int(h['lane']) == TRACK_GROUND]),
        'gap_covers': len(none_gaps), 'slopes': len(ev_fin['slopes']),
        'gap_cover': '%d/%d' % (cov_ok, cov_total), 'gap_missing': cov_bad,
        'level': level_actual, 'target_level': int(tl),
        'max_run': max(runs) if runs else 0,
        'first': round(min([h['t'] for h in hits], default=0), 2),
        'last': round(max([h['t'] for h in hits], default=0), 2),
        'events': ev_count, 'bytes': len(raw), 'out': out_bytes, 'road_path': road_path,
        'refine': getattr(grid, 'refine', {}),
    }
    log('完成 Lv.%d（目标 Lv.%d）：%d 音符（长按 %d：跳跃 %d/地面 %d；双押 %d；双长按 %d；连打 %d；黄星 %d），%.1f BPM，%.0f 秒' % (
        level_actual, int(tl), stats['notes'], stats['holds'], stats['jump_holds'], stats['ground_holds'],
        stats['chords'], stats['double_holds'], stats['multihits'], stats['coins'], stats['bpm'], stats['duration']))
    log('跑道：%d 个缺口、%d 段坡道；缺口覆盖 %s；最长同轨连点 %d' % (len(none_gaps), stats['slopes'], stats['gap_cover'], stats['max_run']))
    if cov_bad:
        log('⚠ 未覆盖缺口：%s' % cov_bad)
    return stats


if __name__ == '__main__':
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)
    audio = sys.argv[1]
    out = sys.argv[2]
    name = sys.argv[3] if len(sys.argv) > 3 else 'Workshop Track'
    diff = sys.argv[4] if len(sys.argv) > 4 else 'normal'
    st = make_chart(audio, out, music_name=name, difficulty=diff, progress=print)
    print(json.dumps(st, ensure_ascii=False))