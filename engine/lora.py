# -*- coding: utf-8 -*-
"""FormatLiora 谱面 (.bytes) 读取封装。"""
import re, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nrbf import Reader

PAT = b'\x00\x01\x00\x00\x00\xff\xff\xff\xff\x01\x00\x00\x00\x00\x00\x00\x00'

def _deref(v, objects):
    while isinstance(v, tuple) and len(v) == 2 and v[0] == 'REF':
        v = objects.get(v[1])
    return v

def load(path):
    data = open(path, 'rb').read()
    offs = [m.start() for m in re.finditer(re.escape(PAT), data)]
    streams = []
    for i, o in enumerate(offs):
        end = offs[i + 1] if i + 1 < len(offs) else len(data)
        sub = data[o:end]
        r = Reader(sub)
        rec = r.read_record()
        root = None
        while r.p < len(sub):
            if sub[r.p] == 0x0B:
                r.p += 1
                break
            v = r.read_record()
            if isinstance(v, dict) and v.get('__id__') == rec[1]:
                root = v
        streams.append({'offset': o, 'reader': r, 'root': root, 'consumed': r.p, 'len': len(sub)})
    sig = streams[0]['root']
    hdr = streams[1]['root']
    lst = streams[2]['root']
    r2 = streams[2]['reader']
    raw_items = _deref(lst['_items'], r2.objects)
    n = lst['_size']
    items = [_deref(x, r2.objects) for x in raw_items[:n]]
    return {'data': data, 'offsets': offs, 'signature': sig, 'header': hdr, 'list': lst,
            'items_raw': raw_items, 'size': n, 'items': items, 'reader': r2, 'streams': streams}