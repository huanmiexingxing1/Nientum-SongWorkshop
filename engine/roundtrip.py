# -*- coding: utf-8 -*-
import sys, os, json, copy
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lora
from nrbfw import Writer

def build_schema(streams):
    schema = {}
    for st in streams:
        for name, names, bts in st['reader'].classes.values():
            if name not in schema:
                schema[name] = [(n, bt, info) for n, (bt, info) in zip(names, bts)]
    return schema

def dump_schema_json(schema, path):
    out = {k: [[m, bt, (list(info) if isinstance(info, tuple) else info)] for m, bt, info in v] for k, v in schema.items()}
    json.dump(out, open(path, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)

def load_schema_json(path):
    j = json.load(open(path, encoding='utf-8'))
    return {k: [(m, bt, (tuple(info) if isinstance(info, list) else info)) for m, bt, info in v] for k, v in j.items()}

def deref_stream(val, st):
    objects = st['reader'].objects
    return lora._deref(val, objects)

def resolve_tree(v, objects, seen=None):
    # 解析 REF 引用（同行对象）
    if isinstance(v, tuple) and len(v) == 2 and v[0] == 'REF':
        return resolve_tree(objects.get(v[1]), objects)
    if isinstance(v, dict):
        return {k: resolve_tree(x, objects) for k, x in v.items()}
    if isinstance(v, list):
        return [resolve_tree(x, objects) for x in v]
    return v

def strip_ids(v):
    if isinstance(v, dict):
        return {k: strip_ids(x) for k, x in v.items() if k != '__id__'}
    if isinstance(v, list):
        return [strip_ids(x) for x in v]
    return v

if __name__ == '__main__':
    # 用法: python roundtrip.py <官方谱面 .bytes 路径> [输出目录]
    if len(sys.argv) < 2:
        raise SystemExit('usage: python roundtrip.py <chart.bytes> [outdir]')
    src = sys.argv[1]
    outdir = sys.argv[2] if len(sys.argv) > 2 else os.path.dirname(os.path.abspath(src))
    d = lora.load(src)
    schema = build_schema(d['streams'])
    print("schema classes:", len(schema))
    dump_schema_json(schema, os.path.join(outdir, 'schema.json'))

    sig = resolve_tree(d['signature'], d['streams'][0]['reader'].objects)
    hdr = resolve_tree(d['header'], d['streams'][1]['reader'].objects)
    lstc = d['list']
    lname = lstc['__class__']
    items = [resolve_tree(x, d['reader'].objects) for x in d['items']]
    root_list = {'__class__': lname, '_items': items, '_size': d['size'], '_version': lstc.get('_version', 0)}

    w1 = Writer(schema); b1 = w1.serialize(sig)
    w2 = Writer(schema); b2 = w2.serialize(hdr)
    w3 = Writer(schema); b3 = w3.serialize(root_list, sys_class=True)
    print("sizes:", len(b1), len(b2), len(b3), "orig:", d['offsets'], len(d['data']))
    raw = b1 + b2 + b3
    pad = 65536 - len(raw)
    if pad < 0: raise SystemExit("too big: %d" % len(raw))
    raw = raw + b'\x00' * pad
    out = os.path.join(outdir, 'rt_test.bytes')
    open(out, 'wb').write(raw)

    d2 = lora.load(out)
    print("reparsed streams:", len(d2['offsets']), "size:", d2['size'])
    # compare items
    mism = 0; checked = 0
    for i, (a, b) in enumerate(zip(items, d2['items'])):
        checked += 1
        if a.get('__class__') != b.get('__class__'):
            print("class mismatch at", i, a.get('__class__'), b.get('__class__')); mism += 1; continue
        ra = strip_ids(resolve_tree(a, d['reader'].objects)); rb = strip_ids(resolve_tree(b, d2['reader'].objects))
        if ra != rb:
            mism += 1
            if mism <= 3:
                print("item diff at", i, ra.get('__class__'))
                for k in ra:
                    if ra[k] != rb.get(k): print("   ", k, ra[k], "!=", rb.get(k))
    print("items compared:", checked, "mismatch:", mism)
    print("hdr equal:", resolve_tree(hdr, d['streams'][1]['reader'].objects) == resolve_tree(d2['header'], d2['streams'][1]['reader'].objects))
    print("sig equal:", resolve_tree(sig, d['streams'][0]['reader'].objects) == resolve_tree(d2['signature'], d2['streams'][0]['reader'].objects))