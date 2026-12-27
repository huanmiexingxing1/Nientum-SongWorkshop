# -*- coding: utf-8 -*-
"""新曲谱面生成器：官方“非音符骨架” + 自生成音符事件 → 可被游戏反序列化的 .bytes。
用法示例：py -3 make_chart.py out_pattern.bytes
"""
import sys, os, copy
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import chartgen
from chartgen import load_parts, build_bytes, set_char_array

SRC = os.path.join(HERE, 'src', 'FreePlay_track.luckycoaster_0.bytes')
NOTE_CLASSES = chartgen.NOTE_CLASSES
SPEED = 1.3  # 与 EventSpeed.fSpeedValue 一致；官方 fTimeTrack = fTimePlay * 1.3


def skeleton(items):
    """保留非音符事件（舞台/演出/BPM/主题/地面/角度/情绪/结束标记）。"""
    return [copy.deepcopy(x) for x in items if x['__class__'] not in NOTE_CLASSES]


def crystal_tpl(items):
    for x in items:
        if x['__class__'] == 'FormatLiora.CRAFormatDataNoteCrystal':
            return copy.deepcopy(x)
    raise RuntimeError('no crystal template')


def new_crystal(tpl, t, track, hid, simultaneous=False, interactor=0):
    """interactor=1 表示官方 EInteractorType 特殊交互（空中下劈/反向攻击）：
    官方谱面中，长按期间按另一轨的音符、以及双押中的地面音符都会设 interactor=1 + bIsSimultaneous=True。"""
    c = copy.deepcopy(tpl)
    c['fTimePlay'] = float(t)
    c['fTimeTrack'] = float(t) * SPEED
    c['iTrackIndexStart'] = int(track)
    c['iTrackIndexEnd'] = int(track)
    c['bIsDodge'] = False
    c['bIsHard'] = False
    c['bAutoHit'] = False
    c['bIsSimultaneous'] = bool(simultaneous or interactor)
    c['eInteractorType'] = {'__class__': 'FormatLiora.EInteractorType', 'value__': 1 if interactor else 0}
    c['fDamage'] = 0.0
    c['eFFObjectPreset'] = {'__class__': 'FormatLiora.EFFObjectPreset', 'value__': 0}
    c['hFormatDataID'] = int(hid)
    c['iFormatDataType'] = 1
    c['iFormatDataShapeType'] = 0
    c['iFormatDataGroupID'] = 0
    c['iFormatDataLinkedID'] = 0
    c['iReserve1'] = 0; c['iReserve2'] = 0
    c['fReserve1'] = 0.0; c['fReserve2'] = 0.0
    return c


def orb_tpl(items):
    """长按音符模板（官方 NoteOrb：fLongNotePairTimePlay/Track 记录长按尾判时间）。"""
    for x in items:
        if x['__class__'] == 'FormatLiora.CRAFormatDataNoteOrb':
            return copy.deepcopy(x)
    raise RuntimeError('no orb template')


def new_orb(tpl, t, track, dur, hid, gid, simultaneous=False):
    """生成一个长按音符（无中间节点）；按住对应轨道键直到 t+dur。"""
    c = copy.deepcopy(tpl)
    t = float(t); end = float(t + dur)
    c['fTimePlay'] = t
    c['fTimeTrack'] = t * SPEED
    c['fLongNotePairTimePlay'] = end
    c['fLongNotePairTimeTrack'] = end * SPEED
    c['iTrackIndexStart'] = int(track)
    c['iTrackIndexEnd'] = int(track)
    c['bIsHard'] = False
    c['bAutoHit'] = False
    c['bIsSimultaneous'] = bool(simultaneous)
    c['eInteractorType'] = {'__class__': 'FormatLiora.EInteractorType', 'value__': 0}
    c['fDamage'] = 0.0
    c['eFFObjectPreset'] = {'__class__': 'FormatLiora.EFFObjectPreset', 'value__': 0}
    c['hFormatDataID'] = int(hid)
    c['iFormatDataType'] = 2
    c['iFormatDataShapeType'] = 0
    c['iFormatDataGroupID'] = int(gid)
    c['iFormatDataLinkedID'] = 0
    # 空中间节点列表（官方允许 LongMiddleIds 为空，长按仍从 head 持续到 pair 时间）
    lm = c.get('LongMiddleIds')
    if isinstance(lm, dict):
        lm['_items'] = []
        lm['_size'] = 0
        lm['_version'] = 0
    c['iReserve1'] = 0; c['iReserve2'] = 0
    c['fReserve1'] = 0.0; c['fReserve2'] = 0.0
    return c


def coin_tpl(items):
    """黄色星星音符（官方 Coin）模板。"""
    for x in items:
        if x['__class__'] == 'FormatLiora.CRAFormatDataCoin':
            return copy.deepcopy(x)
    raise RuntimeError('no coin template')


def new_coin(tpl, t, track, hid):
    """生成一个黄色星星音符（Coin，iFormatDataType=5）：官方用来在间奏/长句尾铺星星流。"""
    c = copy.deepcopy(tpl)
    t = float(t)
    c['fTimePlay'] = t
    c['fTimeTrack'] = t * SPEED
    c['iTrackIndexStart'] = int(track)
    c['iTrackIndexEnd'] = int(track)
    c['bIsHard'] = False
    c['bAutoHit'] = False
    c['hFormatDataID'] = int(hid)
    c['iFormatDataType'] = 5
    c['iFormatDataShapeType'] = 0
    c['iFormatDataGroupID'] = 0
    c['iFormatDataLinkedID'] = 0
    c['iReserve1'] = 0; c['iReserve2'] = 0
    c['fReserve1'] = 0.0; c['fReserve2'] = 0.0
    return c


def pattern_notes(tpl, hid0=9000):
    """测试图案：4.0s 起每 0.6s 一个点击音符，7/8 轨交替；每 4 拍处一个双押。"""
    out = []; hid = hid0; t = 4.0; i = 0
    while t <= 119.0:
        track = 7 if i % 2 == 0 else 8
        out.append((t, new_crystal(tpl, t, track, hid))); hid += 1
        t += 0.6; i += 1
    return out


def assemble(items, notes, music_name='Workshop Test', title=None):
    ev = [(x['fTimePlay'], x) for x in skeleton(items)] + notes
    ev.sort(key=lambda p: (p[0], p[1]['__class__'], p[1].get('hFormatDataID', 0)))
    lst_items = [x for _, x in ev]
    for i, x in enumerate(lst_items):
        x['iFormatDataIndex'] = i
    return lst_items


def build(chart_items, music_name, out_path):
    sig, hdr, lst0, _ = load_parts(SRC)
    set_char_array(hdr['aMusicName'], music_name)
    lst = dict(lst0); lst['_items'] = chart_items; lst['_size'] = len(chart_items)
    raw = build_bytes(sig, hdr, lst)
    open(out_path, 'wb').write(raw)
    return raw


if __name__ == '__main__':
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, 'out_pattern.bytes')
    sig, hdr, lst, items = load_parts(SRC)
    tpl = crystal_tpl(items)
    notes = pattern_notes(tpl)
    ev = assemble(items, notes)
    raw = build(out if False else ev, 'Workshop Test', out)
    print('written', out, len(raw), 'events', len(ev), 'notes', len(notes))