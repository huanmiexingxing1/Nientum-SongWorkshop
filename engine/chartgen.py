# -*- coding: utf-8 -*-
"""从官方谱面生成自定义谱面：解析 → 修改 → 按 NRBF 写回（三段拼接 + 0 填充）。"""
import sys, os, json, copy
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import lora
from nrbfw import Writer
from roundtrip import build_schema, load_schema_json, strip_ids, resolve_tree

SCHEMA = os.path.join(HERE, 'schema.json')
NOTE_CLASSES = {'FormatLiora.CRAFormatDataNoteCrystal', 'FormatLiora.CRAFormatDataNoteOrb',
                'FormatLiora.CRAFormatDataNoteLongMiddle', 'FormatLiora.CRAFormatDataCoin'}


def load_parts(path):
    """解析官方谱面为可写的纯 Python 结构（去掉 __id__，REF 已解引用）。"""
    d = lora.load(path)
    sig = strip_ids(resolve_tree(d['signature'], d['streams'][0]['reader'].objects))
    hdr = strip_ids(resolve_tree(d['header'], d['streams'][1]['reader'].objects))
    lname = d['list']['__class__']
    items = [strip_ids(resolve_tree(x, d['reader'].objects)) for x in d['items']]
    lst = {'__class__': lname, '_items': items, '_size': len(items), '_version': d['list'].get('_version', 0)}
    return sig, hdr, lst, items


def build_bytes(sig, hdr, lst, total=65536):
    """三段流 + 0 填充；aMD5Hash = MD5(bytes[after-stream0 : end of 65536-byte buffer])，与官方比对得出。"""
    import hashlib
    from nrbfw2 import OfficialWriter
    schema = load_schema_json(SCHEMA)
    w = OfficialWriter(schema); b1 = w.serialize_simple(hdr)
    w = OfficialWriter(schema); b2 = w.serialize_list(lst, lst['_items'])
    w = OfficialWriter(schema); b0 = w.serialize_simple(sig)   # 先占位，算长度
    pad = total - len(b0) - len(b1) - len(b2)
    assert pad >= 0, (len(b0), len(b1), len(b2), total)
    h = hashlib.md5(b1 + b2 + b'\x00' * pad).digest()
    sig2 = dict(sig); sig2['aMD5Hash'] = list(h)
    w = OfficialWriter(schema); b0 = w.serialize_simple(sig2)
    raw = b0 + b1 + b2 + b'\x00' * pad
    assert len(raw) == total
    print('stream sizes:', len(b0), len(b1), len(b2), 'total', len(b0) + len(b1) + len(b2), 'md5', h.hex())
    return raw


def set_char_array(arr, s, n=256):
    b = [chr(c) for c in s.encode('ascii')]
    out = b + ['\x00'] * (n - len(b))
    arr[:] = out[:n]


if __name__ == '__main__':
    src = os.path.join(HERE, 'src', 'FreePlay_track.luckycoaster_0.bytes')
    sig, hdr, lst, items = load_parts(src)
    names = sorted({x['__class__'] for x in items})
    print('event classes:', names)
    # 试验谱面：只保留非音符事件（舞台/演出/BPM/主题等），音乐名改写
    kept = [x for x in items if x['__class__'] not in NOTE_CLASSES]
    print('items:', len(items), '->', len(kept))
    set_char_array(hdr['aMusicName'], 'Workshop Test')
    lst['_items'] = kept; lst['_size'] = len(kept)
    out = os.path.join(HERE, 'out_test_nonote.bytes')
    open(out, 'wb').write(build_bytes(sig, hdr, lst))
    d = lora.load(out)
    print('written', out, 'size', d['size'], 'music', ''.join(hdr['aMusicName']).rstrip('\x00'))