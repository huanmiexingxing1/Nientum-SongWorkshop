# -*- coding: utf-8 -*-
"""谱面生成（Normal/Hard）、音频特征、精修复核、谱面文件读写（供编辑器）"""
import os, sys, copy, json, hashlib, tempfile
import numpy as np
from . import paths
from .paths import FFMPEG

# 延迟导入 engine，确保 paths 已把 engine 加进 sys.path
import chart_maker as cm
import chartgen
import make_chart as mc
import lora
from roundtrip import resolve_tree, strip_ids

OWN_NOTE_CLASSES = set(chartgen.NOTE_CLASSES) | {'FormatLiora.CRAFormatDataNoteMultiHit'}
KIND = lambda it: str(it.get('__class__', '')).split('.')[-1]


def analyze_features(wav_path):
    """BPM / 能量 / 明亮度 / 大小调（用于自动场景匹配与编辑器节拍网格）。"""
    try:
        x = cm.decode_mono(wav_path)
        if len(x) < 4096:
            return {'bpm': 120.0, 'energy': 0.4, 'brightness': 0.5, 'minor': False, 'duration': len(x) / float(cm.SR)}
        flux, hop = cm.onset_strength(x)
        bpm = float(cm.estimate_bpm(flux, hop))
        rms = float(np.sqrt(np.mean(x * x)))
        energy = float(min(1.0, rms * 6.5))
        # 频谱质心 / 明亮度 + 简易大小调（音级能量模板相关）
        n = min(len(x), cm.SR * 180)
        seg = x[:n]
        nfft = 4096
        nfr = max(1, min(600, len(seg) // nfft))
        win = np.hanning(nfft).astype(np.float32)
        step = max(1, (len(seg) - nfft) // max(1, nfr)) if len(seg) > nfft else 1
        cents = []; chroma = np.zeros(12, dtype=np.float64)
        freqs = np.fft.rfftfreq(nfft, 1.0 / cm.SR)
        valid = (freqs >= 65) & (freqs <= 2000)
        for i in range(nfr):
            s0 = i * step
            frame = seg[s0:s0 + nfft]
            if len(frame) < nfft:
                break
            sp = np.abs(np.fft.rfft(frame * win)) ** 2
            tot = sp.sum() + 1e-9
            cents.append(float((sp * freqs).sum() / tot))
            # chroma from 65..2000 Hz
            for f, p in zip(freqs[valid], sp[valid]):
                if p <= 0:
                    continue
                midi = 69 + 12 * np.log2(f / 440.0)
                pc = int(round(midi)) % 12
                chroma[pc] += p
        brightness = float(np.clip((np.mean(cents) if cents else 1800.0) / 3600.0, 0.0, 1.0))
        if chroma.sum() > 0:
            chroma /= chroma.sum()
        major_t = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
        minor_t = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
        major_t /= np.linalg.norm(major_t); minor_t /= np.linalg.norm(minor_t)
        best_maj = -1; best_min = -1
        for k in range(12):
            c = np.roll(chroma, -k)
            best_maj = max(best_maj, float(np.dot(c, major_t)))
            best_min = max(best_min, float(np.dot(c, minor_t)))
        minor = bool(best_min > best_maj)
        return {'bpm': round(bpm, 2), 'energy': round(energy, 3), 'brightness': round(brightness, 3),
                'minor': minor, 'duration': round(len(x) / float(cm.SR), 2)}
    except Exception as e:
        return {'bpm': 120.0, 'energy': 0.4, 'brightness': 0.5, 'minor': False, 'duration': 0.0, 'error': str(e)}


def generate_chart(wav_path, out_bytes, music_name, difficulty, theme=1, progress=None, target_level=None, road=None):
    log = progress or (lambda *a: None)
    stats = cm.make_chart(wav_path, out_bytes, music_name=music_name, difficulty=difficulty, progress=log,
                          theme=theme, target_level=target_level, road=road)
    return stats


def inspect_chart(path):
    """返回谱面统计 + 缺口覆盖核查。"""
    d = lora.load(path)
    items = [strip_ids(resolve_tree(x, d['reader'].objects)) for x in d['items']]
    notes = []
    for it in items:
        k = KIND(it)
        if k == 'CRAFormatDataNoteCrystal':
            notes.append({'kind': 'crystal', 'lane': int(it['iTrackIndexStart']), 't': float(it['fTimePlay']),
                          'chord': bool(it.get('bIsSimultaneous', False)), 'dur': 0.0, 'gid': int(it.get('iFormatDataGroupID', 0))})
        elif k == 'CRAFormatDataNoteOrb':
            dur = float(it.get('fLongNotePairTimePlay', 0.0)) - float(it['fTimePlay'])
            notes.append({'kind': 'orb', 'lane': int(it['iTrackIndexStart']), 't': float(it['fTimePlay']),
                          'chord': bool(it.get('bIsSimultaneous', False)), 'dur': dur, 'gid': int(it.get('iFormatDataGroupID', 0))})
        elif k == 'CRAFormatDataCoin':
            notes.append({'kind': 'coin', 'lane': int(it['iTrackIndexStart']), 't': float(it['fTimePlay']), 'chord': False, 'dur': 0.0, 'gid': 0})
        elif k == 'CRAFormatDataNoteMultiHit':
            dur = float(it.get('fLongNotePairTimePlay', 0.0)) - float(it['fTimePlay'])
            notes.append({'kind': 'multihit', 'lane': int(it['iTrackIndexStart']), 't': float(it['fTimePlay']), 'chord': False, 'dur': max(0.0, dur), 'gid': int(it.get('iFormatDataGroupID', 0))})
    ground = sorted([(float(it['fTimePlay']), int(it['eFFGroundPreset']['value__'])) for it in items if KIND(it) == 'CRAFormatDataFFChangeGroundPreset'])
    gaps = []
    for i, (t, v) in enumerate(ground):
        if v == 2:
            t2 = ground[i + 1][0] if i + 1 < len(ground) else 9999.0
            if t2 - t > 0.08:
                gaps.append((t, t2))
    crys = [n for n in notes if n['kind'] == 'crystal']
    orbs = [n for n in notes if n['kind'] == 'orb']
    heads = sorted(set(round(n['t'], 3) for n in notes if n['kind'] in ('crystal', 'orb', 'multihit')))
    chords = set((round(n['t'], 2)) for n in crys if n['chord'])
    good = 0; bad = []
    for g0, g1 in gaps:
        ok = False
        # 任意轨道长按整段跨过缺口（跳跃长按 / 地面长按均可）都算通过
        for o in orbs:
            if o['t'] <= g0 + 0.06 and o['t'] + o['dur'] >= g1 - 0.06:
                ok = True; break
        if not ok:
            for c in crys:
                if g0 - 1e-6 <= c['t'] < g1 - 1e-6 and (c['chord'] or c['lane'] == 7):
                    ok = True; break
        if ok: good += 1
        else: bad.append((round(g0, 2), round(g1, 2)))
    # 坡道 / 时长（从同名 road.json 补取更精确）
    road_file = os.path.splitext(path)[0] + '.road.json'
    road_doc = cm.load_road(road_file) or {}
    slopes = []
    ang = sorted([(float(it['fTimePlay']), int(it['eFFAnglePreset']['value__'])) for it in items if KIND(it) == 'CRAFormatDataFFChangeAnglePreset'])
    for i, (t, v) in enumerate(ang):
        if v != 0:
            t2 = ang[i + 1][0] if i + 1 < len(ang) and ang[i + 1][1] == 0 else (ang[i + 2][0] if i + 2 < len(ang) and ang[i + 1][1] != 0 else 9999.0)
            slopes.append((t, t2, v))
    duration = float(road_doc.get('duration') or 0.0)
    if not duration:
        duration = max([n['t'] + n['dur'] for n in notes] + [0.0]) + 1.0
    density = {}
    for n in notes:
        if n['kind'] in ('crystal', 'orb', 'multihit'):
            b = int(n['t'] // 10) * 10
            density[b] = density.get(b, 0) + 1
    end_t = max([n['t'] + n['dur'] for n in notes] + [0.0])
    stats = {
        'notes': sum(1 for n in notes if n['kind'] in ('crystal', 'orb', 'multihit')),
        'note_heads': len(heads),
        'objects': len(notes),
        'heads': len(heads),
        'duration': round(duration, 2),
        'bpm': float(road_doc.get('bpm') or 0.0),
        'holds': sum(1 for n in notes if n['kind'] == 'orb'),
        'jump_holds': sum(1 for n in notes if n['kind'] == 'orb' and n['lane'] == 7),
        'ground_holds': sum(1 for n in notes if n['kind'] == 'orb' and n['lane'] == 8),
        'double_holds': len(set(round(n['t'], 3) for n in orbs if n.get('chord'))) if False else 0,
        'chords': sum(1 for n in notes if n['kind'] == 'crystal' and n['chord'] and n['lane'] == 7),
        'coins': sum(1 for n in notes if n['kind'] == 'coin'),
        'multihits': sum(1 for n in notes if n['kind'] == 'multihit'),
        'gaps': len(gaps), 'gaps_ok': good, 'gaps_bad': bad, 'slopes': len(set(s[0] for s in slopes)),
        'first': min(heads) if heads else 0.0, 'last': round(end_t, 2),
        'density': density,
        'bytes': os.path.getsize(path), 'md5': hashlib.md5(open(path, 'rb').read()).hexdigest(),
    }
    # 双长按：同一时刻同时存在的 7 轨与 8 轨长按
    _orb_by_t = {}
    for o in orbs:
        if o.get('chord'):
            _orb_by_t.setdefault(round(o['t'], 2), set()).add(int(o['lane']))
    stats['double_holds'] = sum(1 for lanes0 in _orb_by_t.values() if 7 in lanes0 and 8 in lanes0)
    return stats


def calc_level(stats, difficulty):
    """Normal 3~8 / Hard 9~15，基于音符密度（音符头/分钟）+ BPM 权重；与生成器同一套公式。"""
    notes = max(1, int(stats.get('note_heads', stats.get('notes', 0)) or 0))
    bpm = float(stats.get('bpm', 120) or 120)
    duration = float(stats.get('duration') or 0.0)
    if duration <= 1.0:
        duration = max(20.0, float(stats.get('last', 0.0) or 0.0) + 1.0)
    return cm.compute_level(notes, bpm, duration, difficulty)


def generate_pair(wav_path, out_dir, music_name, theme=1, progress=None, target_normal=5, target_hard=11):
    """生成 Normal + Hard 两份自制谱面（各自独立按目标等级与难度规则生成跑道 + 谱面）；
    返回 {stats, levels, features, verify}。"""
    log = progress or (lambda *a: None)
    os.makedirs(out_dir, exist_ok=True)
    feats = analyze_features(wav_path)
    log('音频特征：BPM %.1f，能量 %.2f，明亮度 %.2f，%s' % (feats.get('bpm', 120), feats.get('energy', .5), feats.get('brightness', .5), '小调' if feats.get('minor') else '大调'))
    targets = {'normal': target_normal, 'hard': target_hard}
    out = {}
    for diff in ('normal', 'hard'):
        outp = os.path.join(out_dir, 'chart_%s.bytes' % diff)
        log('—— 生成 %s 谱面（目标 Lv.%s：卡点 + 跑道 + 多形态编排 + 精修）——' % (diff.upper(), targets[diff]))
        st = generate_chart(wav_path, outp, music_name + ' [' + diff + ']', diff, theme=theme, progress=log, target_level=targets[diff])
        st['path'] = outp
        if not st.get('level'):
            st['level'] = calc_level(st, diff)
        out[diff] = st
        log('%s 完成：Lv.%d（目标 Lv.%d）/ %d 音符 / 长按 %d（地面 %d 跳跃 %d）/ 双押 %d / 双长按 %d / 连打 %d / 黄星 %d / 缺口 %d / 坡道 %d / BPM %.1f' % (
            diff.upper(), st.get('level', 0), targets[diff], st.get('notes', 0), st.get('holds', 0), st.get('ground_holds', 0),
            st.get('jump_holds', 0), st.get('chords', 0), st.get('double_holds', 0), st.get('multihits', 0),
            st.get('coins', 0), st.get('gap_covers', 0), st.get('slopes', 0), st.get('bpm', 0)))
    # 精修复核：检查两份谱面字节、缺口覆盖、双难度差异
    for diff in ('normal', 'hard'):
        ins = inspect_chart(out[diff]['path'])
        ins['bpm'] = out[diff]['bpm']; ins['duration'] = out[diff]['duration']
        ins['level'] = calc_level(ins, diff)
        out[diff]['verify'] = ins
        if ins['gaps_bad']:
            log('⚠ %s 有 %d 个缺口未覆盖：%s' % (diff, len(ins['gaps_bad']), ins['gaps_bad'][:5]))
        else:
            log('✓ %s 缺口覆盖 %d/%d，坡道 %d 段，等级 Lv.%d，字节 %d B' % (diff, ins['gaps_ok'], ins['gaps'], ins['slopes'], ins['level'], ins['bytes']))
    out['features'] = feats
    out['levels'] = {'normal': out['normal']['level'], 'hard': out['hard']['level']}
    return out


def build_wave_cache(wav_path, out_json, fps=40.0):
    """生成编辑器用的波形包络 + 起音卡点时间，写入 wave.json。"""
    try:
        x = cm.decode_mono(wav_path)
        sr = cm.SR
        dur = len(x) / float(sr)
        hop = int(sr / fps)
        n = max(1, len(x) // hop)
        peaks = []
        for i in range(n):
            seg = x[i * hop:(i + 1) * hop]
            peaks.append(round(float(np.sqrt(np.mean(seg * seg))) if len(seg) else 0.0, 4))
        peaks = np.array(peaks, dtype=np.float64) if peaks else np.zeros(1)
        lo = float(np.quantile(peaks, 0.05)); hi = float(np.quantile(peaks, 0.97))
        norm = np.clip((peaks - lo) / max(1e-6, hi - lo), 0.0, 1.0)
        flux, hop_t = cm.onset_strength(x)
        onsets = [(round(float(t), 3), round(float(v), 3)) for t, v in cm.pick_peaks(flux, hop_t)]
        if len(onsets) > 4000:
            onsets = onsets[::max(1, len(onsets) // 4000)]
        data = {'fps': fps, 'duration': round(dur, 3), 'peaks': [round(float(v), 3) for v in norm], 'onsets': onsets}
        with open(out_json, 'w', encoding='utf-8') as f:
            json.dump(data, f)
        return data
    except Exception as e:
        return {'error': str(e)}


# ============================ 谱面文档（编辑器读写） ============================
_MULTI_TPL_CACHE = None

def _official_multi_tpl():
    """从官方 Hard 模板谱里借一个 CRAFormatDataNoteMultiHit 作为标准模板（缓存）。"""
    global _MULTI_TPL_CACHE
    if _MULTI_TPL_CACHE is not None:
        return copy.deepcopy(_MULTI_TPL_CACHE)
    try:
        p = os.path.join(paths.ENGINE_DIR, 'src', 'FreePlay_track.luckycoaster_1.bytes')
        if not os.path.exists(p):
            return None
        d = lora.load(p)
        for x in d['items']:
            it = strip_ids(resolve_tree(x, d['reader'].objects))
            if KIND(it) == 'CRAFormatDataNoteMultiHit':
                _MULTI_TPL_CACHE = it
                return copy.deepcopy(it)
    except Exception:
        pass
    return None


def _road_path_for(chart_path):
    return os.path.splitext(chart_path)[0] + '.road.json'


class ChartDoc:
    """可编辑谱面：保留官方非音符舞台骨架，重新生成全部音符事件；同步维护跑道（缺口/坡道）数据。"""

    def __init__(self, path=None):
        self.path = path
        self.features = {}
        self.sig, self.hdr, self.lst0, self.items = chartgen.load_parts(path)
        self.skeleton = [copy.deepcopy(x) for x in self.items if x['__class__'] not in OWN_NOTE_CLASSES]
        self.tpl_crystal = mc.crystal_tpl(self.items)
        self.tpl_orb = mc.orb_tpl(self.items)
        self.tpl_coin = mc.coin_tpl(self.items)
        self.tpl_multi = None
        for x in self.items:
            if KIND(x) == 'CRAFormatDataNoteMultiHit':
                self.tpl_multi = copy.deepcopy(x); break
        if self.tpl_multi is None:
            self.tpl_multi = _official_multi_tpl()
        self.notes = []
        self._parse_notes()
        # 跑道模板（骨架中原始 Ground/Angle 事件作为模板）
        self._ground_tpl = None; self._angle_tpl = None
        for it in self.items:
            k0 = KIND(it)
            if k0 == 'CRAFormatDataFFChangeGroundPreset' and self._ground_tpl is None:
                self._ground_tpl = copy.deepcopy(it)
            elif k0 == 'CRAFormatDataFFChangeAnglePreset' and self._angle_tpl is None:
                self._angle_tpl = copy.deepcopy(it)
        self.road = self._load_or_parse_road()
        self.difficulty = self.road.get('difficulty', 'normal')
        self.road_dirty = False

    def _load_or_parse_road(self):
        rp = _road_path_for(self.path) if self.path else None
        rd = cm.load_road(rp) if rp else None
        if rd and isinstance(rd, dict) and ('gaps' in rd or 'ground_events' in rd):
            # 统一成 dict 形式，兼容旧版 list 数据
            ng = []
            for g in (rd.get('gaps') or []):
                if isinstance(g, (list, tuple)) and len(g) >= 2:
                    ng.append({'t0': float(g[0]), 't1': float(g[1])})
                elif isinstance(g, dict):
                    ng.append({'t0': float(g.get('t0', 0.0)), 't1': float(g.get('t1', 0.0))})
            ns = []
            for s in (rd.get('slopes') or []):
                if isinstance(s, (list, tuple)) and len(s) >= 2:
                    ns.append({'t0': float(s[0]), 't1': float(s[1]), 'dir': 1 if (len(s) < 3 or int(s[2]) >= 0) else -1,
                               'level': 2 if (len(s) > 3 and int(s[3]) >= 2) else 1})
                elif isinstance(s, dict):
                    ns.append({'t0': float(s.get('t0', 0.0)), 't1': float(s.get('t1', 0.0)),
                               'dir': 1 if int(s.get('dir', 1)) >= 0 else -1, 'level': 2 if int(s.get('level', 1)) >= 2 else 1})
            rd['gaps'] = ng; rd['slopes'] = ns
            return rd
        # 从骨架事件反推缺口与坡道
        end_t = 0.0
        for it in self.skeleton:
            if KIND(it) == 'CRAFormatDataEndOfTrack':
                end_t = max(end_t, float(it.get('fTimePlay', 0.0)))
        ge = sorted([(float(it['fTimePlay']), int(it['eFFGroundPreset']['value__'])) for it in self.skeleton
                     if KIND(it) == 'CRAFormatDataFFChangeGroundPreset'])
        gaps = []
        for i, (t, v) in enumerate(ge):
            if v == 2:
                t2 = ge[i + 1][0] if i + 1 < len(ge) else end_t
                if t2 - t > 0.08:
                    gaps.append({'t0': round(t, 3), 't1': round(t2, 3)})
        ae = sorted([(float(it['fTimePlay']), int(it['eFFAnglePreset']['value__'])) for it in self.skeleton
                     if KIND(it) == 'CRAFormatDataFFChangeAnglePreset'])
        slopes = []
        for i, (t, v) in enumerate(ae):
            if v != 0:
                t2 = ae[i + 1][0] if i + 1 < len(ae) else end_t
                d = 1 if v in (1, 2) else -1
                lv = 2 if v in (2, 6) else 1
                if t2 - t > 0.4:
                    slopes.append({'t0': round(t, 3), 't1': round(t2, 3), 'dir': d, 'level': lv})
        rd = {'version': 2, 'difficulty': 'normal', 'duration': round(max(0.0, end_t - 1.2), 3), 'end_t': round(end_t, 3),
              'gaps': gaps, 'slopes': slopes, 'source': 'parsed'}
        ev = cm.road_events(rd, end_t)
        # 注意：不能 rd.update(ev)——road_events 的 gaps 是 [[t0,t1],...] 列表，会覆盖上面统一的 dict 结构，
        # 编辑器/保存逻辑统一按 {'t0','t1'} / {'t0','t1','dir','level'} 处理。
        rd['ground_events'] = ev['ground_events']; rd['angle_events'] = ev['angle_events']
        return rd

    def road_duration(self):
        return float(self.road.get('end_t') or (float(self.road.get('duration', 0.0)) + 1.2))

    def apply_road_to_skeleton(self):
        """把编辑后的 road（gaps/slopes）归一化为原生 GroundPreset / AnglePreset 事件写回骨架。"""
        if not self.road:
            return
        end_t = self.road_duration()
        ev = cm.road_events(self.road, end_t)
        self.road['gaps'] = [{'t0': float(g[0]), 't1': float(g[1])} for g in ev['gaps']]
        self.road['slopes'] = ev['slopes']
        self.road['ground_events'] = ev['ground_events']; self.road['angle_events'] = ev['angle_events']
        self.road['difficulty'] = self.difficulty
        self.skeleton = [it for it in self.skeleton if KIND(it) not in ('CRAFormatDataFFChangeGroundPreset', 'CRAFormatDataFFChangeAnglePreset')]
        hid = 60000
        if self._ground_tpl is not None:
            for e0 in ev['ground_events']:
                g = copy.deepcopy(self._ground_tpl)
                g['iFormatDataGroupID'] = 0; g['iFormatDataLinkedID'] = 0
                g['eFFGroundPreset'] = {'__class__': 'FormatLiora.EFFGroundPreset', 'value__': int(e0.get('v', 0))}
                t = float(e0.get('t', 0.0))
                g['fTimePlay'] = t; g['fTimeTrack'] = t * mc.SPEED
                g['hFormatDataID'] = hid; hid += 1
                self.skeleton.append(g)
        if self._angle_tpl is not None:
            for e0 in ev['angle_events']:
                e = copy.deepcopy(self._angle_tpl)
                e['eFFAnglePreset'] = {'__class__': 'FormatLiora.EFFAnglePreset', 'value__': int(e0.get('v', 0))}
                e['iFormatDataGroupID'] = 0; e['iFormatDataLinkedID'] = 0
                t = float(e0.get('t', 0.0))
                e['fTimePlay'] = t; e['fTimeTrack'] = t * mc.SPEED
                e['hFormatDataID'] = hid; hid += 1
                self.skeleton.append(e)
        self.road_dirty = True

    # ---- 跑道编辑 API ----
    def add_gap(self, t0, t1):
        t0 = max(1.0, round(float(t0), 3)); t1 = round(float(t1), 3)
        if t1 - t0 < 0.16:
            t1 = round(t0 + 0.32, 3)
        self.road.setdefault('gaps', []).append({'t0': t0, 't1': t1})
        self.apply_road_to_skeleton()

    def remove_gap(self, idx):
        gaps = self.road.get('gaps', [])
        if 0 <= idx < len(gaps):
            gaps.pop(idx); self.apply_road_to_skeleton()

    def update_gap(self, idx, t0=None, t1=None):
        gaps = self.road.get('gaps', [])
        if 0 <= idx < len(gaps):
            g = gaps[idx]
            if t0 is not None: g['t0'] = max(1.0, round(float(t0), 3))
            if t1 is not None: g['t1'] = round(float(t1), 3)
            if g['t1'] - g['t0'] < 0.16:
                g['t1'] = round(g['t0'] + 0.25, 3)
            self.apply_road_to_skeleton()

    def add_slope(self, t0, t1, direction=1, level=1):
        self.road.setdefault('slopes', []).append({'t0': max(1.0, round(float(t0), 3)), 't1': round(float(t1), 3),
                                                   'dir': 1 if int(direction) >= 0 else -1, 'level': 2 if int(level) >= 2 else 1})
        self.apply_road_to_skeleton()

    def remove_slope(self, idx):
        sl = self.road.get('slopes', [])
        if 0 <= idx < len(sl):
            sl.pop(idx); self.apply_road_to_skeleton()

    def update_slope(self, idx, t0=None, t1=None, direction=None, level=None):
        sl = self.road.get('slopes', [])
        if 0 <= idx < len(sl):
            s = sl[idx]
            if t0 is not None: s['t0'] = max(1.0, round(float(t0), 3))
            if t1 is not None: s['t1'] = round(float(t1), 3)
            if direction is not None: s['dir'] = 1 if int(direction) >= 0 else -1
            if level is not None: s['level'] = 2 if int(level) >= 2 else 1
            if s['t1'] - s['t0'] < 0.8:
                s['t1'] = round(s['t0'] + 0.9, 3)
            self.apply_road_to_skeleton()

    def set_difficulty(self, difficulty, target_level=None):
        if difficulty not in ('normal', 'hard'):
            return
        self.difficulty = difficulty
        self.road['difficulty'] = difficulty
        if target_level is not None:
            self.road['target_level'] = int(target_level)
        self.road_dirty = True

    def _parse_notes(self):
        notes = []
        for it in self.items:
            k = KIND(it)
            if k == 'CRAFormatDataNoteCrystal':
                notes.append({'kind': 'crystal', 't': round(float(it['fTimePlay']), 4), 'lane': int(it['iTrackIndexStart']), 'dur': 0.0,
                              'chord': bool(it.get('bIsSimultaneous', False)), 'interactor': int(it.get('eInteractorType', {}).get('value__', 0))})
            elif k == 'CRAFormatDataNoteOrb':
                notes.append({'kind': 'orb', 't': round(float(it['fTimePlay']), 4), 'lane': int(it['iTrackIndexStart']),
                              'dur': round(float(it.get('fLongNotePairTimePlay', 0.0)) - float(it['fTimePlay']), 4), 'chord': False,
                              'simul': bool(it.get('bIsSimultaneous', False)), 'interactor': 0})
            elif k == 'CRAFormatDataCoin':
                notes.append({'kind': 'coin', 't': round(float(it['fTimePlay']), 4), 'lane': int(it['iTrackIndexStart']), 'dur': 0.0, 'chord': False, 'interactor': 0})
            elif k == 'CRAFormatDataNoteMultiHit':
                notes.append({'kind': 'multihit', 't': round(float(it['fTimePlay']), 4), 'lane': int(it['iTrackIndexStart']),
                              'dur': round(float(it.get('fLongNotePairTimePlay', 0.0)) - float(it['fTimePlay']), 4), 'chord': False, 'interactor': 0})
        notes.sort(key=lambda n: (n['t'], n['lane'], n['kind']))
        self.notes = notes

    def add_note(self, kind, t, lane=8, dur=0.6):
        t = max(0.0, round(float(t), 4))
        if kind == 'chord':
            self.notes.append({'kind': 'crystal', 't': t, 'lane': 7, 'dur': 0.0, 'chord': True, 'interactor': 0})
            self.notes.append({'kind': 'crystal', 't': t, 'lane': 8, 'dur': 0.0, 'chord': True, 'interactor': 1})
        elif kind == 'crystal':
            self.notes.append({'kind': 'crystal', 't': t, 'lane': int(lane), 'dur': 0.0, 'chord': False, 'interactor': 0})
        elif kind == 'orb':
            self.notes.append({'kind': 'orb', 't': t, 'lane': int(lane), 'dur': max(0.15, float(dur)), 'chord': False, 'interactor': 0})
        elif kind == 'coin':
            self.notes.append({'kind': 'coin', 't': t, 'lane': int(lane), 'dur': 0.0, 'chord': False, 'interactor': 0})
        elif kind == 'multihit':
            self.notes.append({'kind': 'multihit', 't': t, 'lane': int(lane), 'dur': max(0.2, float(dur)), 'chord': False, 'interactor': 0})
        elif kind == 'doublehold':
            d = max(0.35, float(dur))
            self.notes.append({'kind': 'orb', 't': t, 'lane': 8, 'dur': d, 'chord': False, 'simul': True, 'interactor': 0})
            self.notes.append({'kind': 'orb', 't': t, 'lane': 7, 'dur': d, 'chord': False, 'simul': True, 'interactor': 0})

    def remove_nearest(self, t, lane=None, tol=0.12):
        best = None; bd = 1e9
        for i, n in enumerate(self.notes):
            if n['kind'] == 'coin' and lane is not None and n['lane'] != lane:
                continue
            if lane is not None and n['lane'] != lane:
                continue
            dt = abs(n['t'] - t)
            if dt < bd and dt <= tol:
                bd = dt; best = i
        if best is not None:
            self.notes.pop(best)
            return True
        return False

    def _new_multi(self, t, lane, dur, hid, gid):
        if self.tpl_multi is not None:
            c = copy.deepcopy(self.tpl_multi)
            c['fTimePlay'] = float(t); c['fTimeTrack'] = float(t) * mc.SPEED
            c['fLongNotePairTimePlay'] = float(t + dur); c['fLongNotePairTimeTrack'] = float(t + dur) * mc.SPEED
            c['iTrackIndexStart'] = int(lane); c['iTrackIndexEnd'] = int(lane)
            c['hFormatDataID'] = int(hid); c['iFormatDataGroupID'] = int(gid); c['iFormatDataLinkedID'] = 0
            c['bAutoHit'] = False; c['iHitCount'] = 0
            c['iReserve1'] = 0; c['iReserve2'] = 0; c['fReserve1'] = 0.0; c['fReserve2'] = 0.0
            return c
        # 没有模板时用 Orb 代替
        return mc.new_orb(self.tpl_orb, t, lane, dur, hid, gid, simultaneous=False)

    def build_items(self):
        hold_int = {7: [], 8: []}
        for n in self.notes:
            if n['kind'] == 'orb' and n['lane'] in hold_int:
                hold_int[n['lane']].append((n['t'], n['t'] + n['dur']))

        def during_opp(tt, lane):
            opp = 8 if lane == 7 else 7
            return any(a + 0.03 < tt < b - 0.03 for a, b in hold_int[opp])

        # 双押配对：同时刻带 chord 的 7/8 轨合并为一个 simultaneously 组
        chord_times = {}
        for n in self.notes:
            if n['kind'] == 'crystal' and n.get('chord'):
                chord_times.setdefault(round(n['t'], 3), set()).add(n['lane'])
        ev_notes = []
        hid = 7000; gid = 500
        simul_gids = {}
        for n in self.notes:
            t = float(n['t']); lane = int(n['lane'])
            if n['kind'] == 'orb':
                simul = bool(n.get('simul'))
                key = round(t, 3)
                if simul and key in simul_gids:
                    use_gid = simul_gids[key]
                else:
                    use_gid = gid
                    if simul:
                        simul_gids[key] = gid
                    gid += 1
                ev_notes.append((t, mc.new_orb(self.tpl_orb, t, lane, float(n['dur']), hid, use_gid, simultaneous=simul)))
                hid += 1
            elif n['kind'] == 'crystal':
                is_chord = n.get('chord') and round(t, 3) in chord_times and len(chord_times[round(t, 3)]) >= 2
                if is_chord:
                    inter = 1 if lane == 8 else 0
                    ev_notes.append((t, mc.new_crystal(self.tpl_crystal, t, lane, hid, simultaneous=True, interactor=inter)))
                else:
                    cross = during_opp(t, lane)
                    ev_notes.append((t, mc.new_crystal(self.tpl_crystal, t, lane, hid, simultaneous=cross, interactor=1 if cross else 0)))
                hid += 1
            elif n['kind'] == 'coin':
                ev_notes.append((t, mc.new_coin(self.tpl_coin, t, lane, hid))); hid += 1
            elif n['kind'] == 'multihit':
                ev_notes.append((t, self._new_multi(t, lane, float(n['dur']), hid, gid))); gid += 1; hid += 1
        ev = [(x['fTimePlay'], x) for x in self.skeleton] + ev_notes
        ev.sort(key=lambda pr: (pr[0], pr[1]['__class__'], pr[1].get('hFormatDataID', 0)))
        items = [x for _, x in ev]
        for i, q in enumerate(items):
            q['iFormatDataIndex'] = i
        return items

    def to_bytes(self, total=262144):
        items = self.build_items()
        lst = dict(self.lst0)
        lst['_items'] = items
        lst['_size'] = len(items)
        raw = chartgen.build_bytes(self.sig, self.hdr, lst, total=total)
        return raw

    def save(self, path=None):
        path = path or self.path
        if getattr(self, 'road_dirty', False) or self.road:
            self.apply_road_to_skeleton()
        raw = self.to_bytes()
        tmp = path + '.tmp'
        with open(tmp, 'wb') as f:
            f.write(raw)
        os.replace(tmp, path)
        self.path = path
        # 同步写跑道 sidecar（编辑器下次打开可继续可视化/修改）
        try:
            rd = dict(self.road or {})
            rd['difficulty'] = self.difficulty
            ev = cm.road_events(rd, self.road_duration())
            rd.update(ev)
            cm.save_road(rd, _road_path_for(path))
            self.road = rd; self.road_dirty = False
        except Exception:
            pass
        return len(raw)

    def stats(self):
        heads = sorted(set(round(n['t'], 3) for n in self.notes if n['kind'] in ('crystal', 'orb', 'multihit')))
        orb_by_t = {}
        for n in self.notes:
            if n['kind'] == 'orb' and n.get('simul'):
                orb_by_t.setdefault(round(n['t'], 2), set()).add(int(n['lane']))
        return {'notes': sum(1 for n in self.notes if n['kind'] in ('crystal', 'orb', 'multihit')),
                'note_heads': len(heads),
                'coins': sum(1 for n in self.notes if n['kind'] == 'coin'),
                'holds': sum(1 for n in self.notes if n['kind'] == 'orb'),
                'ground_holds': sum(1 for n in self.notes if n['kind'] == 'orb' and int(n['lane']) == 8),
                'jump_holds': sum(1 for n in self.notes if n['kind'] == 'orb' and int(n['lane']) == 7),
                'double_holds': sum(1 for s in orb_by_t.values() if 7 in s and 8 in s),
                'multihits': sum(1 for n in self.notes if n['kind'] == 'multihit'),
                'chords': sum(1 for n in self.notes if n['kind'] == 'crystal' and n.get('chord') and n['lane'] == 7),
                'gaps': len(self.road.get('gaps', [])), 'slopes': len(self.road.get('slopes', [])),
                'difficulty': self.difficulty}


# 编辑器调色板：官方所有音符类型
NOTE_PALETTE = [
    ('crystal_ground', '地面单击（下轨青色）', 'crystal', 8),
    ('crystal_jump', '空中单击（上轨粉色 / 跳跃）', 'crystal', 7),
    ('orb_ground', '地面长按（下轨）', 'orb', 8),
    ('orb_jump', '跳跃长按（上轨腾空，可配下方单击）', 'orb', 7),
    ('chord', '双押（上轨+下轨同时，官方下劈交互）', 'chord', 8),
    ('coin', '黄色星星 Coin', 'coin', 8),
    ('multihit', '连打 MultiHit（官方长条连打）', 'multihit', 8),
]