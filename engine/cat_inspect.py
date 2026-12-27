# -*- coding: utf-8 -*-
"""Addressables BinaryStorageBuffer v2 catalog key-table reader.

Used by build_slots.py to inspect / verify keys in a Unity Addressables catalog.bin
(Addressables 2.x / BinaryStorageBuffer v2).

CLI: python cat_inspect.py <catalog.bin> [substring-filter]
"""
import struct
import sys

MAX = 0xFFFFFFFF
UNI = 0x80000000
DYN = 0x40000000
MASK = 0x3FFFFFFF


class Cat:
    """Read the key -> location list table from a BinaryStorageBuffer catalog."""

    def __init__(self, data):
        self.d = data
        magic, ver, keys_off, id_off, ip, sp, ioa, brh = struct.unpack_from('<iiIIIIII', data, 0)
        assert magic == 233015618, hex(magic & 0xFFFFFFFF)
        self.version = ver
        self.keys_off = keys_off
        self.id = self._dyn_str(id_off, '/') if id_off != MAX else ''
        self.n_keys = struct.unpack_from('<I', data, keys_off - 4)[0] // 8

    def _auto(self, id_):
        if id_ == MAX:
            return None
        base = id_ & MASK
        n = struct.unpack_from('<I', self.d, base - 4)[0]
        raw = self.d[base:base + n]
        if id_ & UNI:
            return raw.decode('utf-16le', 'replace')
        return raw.decode('ascii', 'replace')

    def _dyn_str(self, id_, sep):
        if id_ == MAX:
            return None
        if (id_ & DYN) == DYN:
            segs = []
            cur = id_
            guard = 0
            while cur != MAX and guard < 10000:
                sid, nxt = struct.unpack_from('<II', self.d, cur & MASK)
                segs.append(self._auto(sid))
                cur = nxt
                guard += 1
            segs.reverse()
            return sep.join(segs)
        return self._auto(id_)

    def _type(self, type_id):
        aid, cid = struct.unpack_from('<II', self.d, type_id)
        return self._dyn_str(aid, '.'), self._dyn_str(cid, '.')

    def _obj(self, obj_id):
        tid, oid = struct.unpack_from('<II', self.d, obj_id)
        asm, cls = self._type(tid)
        if cls == 'System.String':
            sid, sep = struct.unpack_from('<IH', self.d, oid)
            return cls, self._dyn_str(sid, chr(sep))
        if cls == 'System.Int32':
            return cls, struct.unpack_from('<i', self.d, oid)[0]
        return cls, '<%s @0x%x>' % (cls, oid)

    def keys(self):
        out = []
        for i in range(self.n_keys):
            koff, loff = struct.unpack_from('<II', self.d, self.keys_off + i * 8)
            cls, val = self._obj(koff)
            out.append((val, loff))
        return out

    def _str_at(self, off, sep='/'):
        if off == MAX:
            return None
        return self._dyn_str(off, sep)

    def locate(self, key_index):
        koff, loff = struct.unpack_from('<II', self.d, self.keys_off + key_index * 8)
        cnt = struct.unpack_from('<I', self.d, loff - 4)[0] // 4
        res = []
        for i in range(cnt):
            loc_off = struct.unpack_from('<I', self.d, loff + i * 4)[0]
            pk, iid, pr, dep, dephash, extra, tid = struct.unpack_from('<IIIIiII', self.d, loc_off)
            asm, cls = self._type(tid)
            bname = None
            if extra != MAX:
                etid, eoid = struct.unpack_from('<II', self.d, extra)
                _, ecls = self._type(etid)
                if ecls and 'AssetBundleRequestOptions' in ecls:
                    hashId, bnameId = struct.unpack_from('<II', self.d, eoid)
                    bname = self._dyn_str(bnameId, '_')
            res.append(dict(off=loc_off, primaryKey=self._str_at(pk, '/'),
                            internalId=self._str_at(iid, '/'), provider=self._str_at(pr, '.'),
                            bundle=bname, type=cls, dep=dep, extra=extra))
        return res


def main():
    path = sys.argv[1]
    flt = sys.argv[2] if len(sys.argv) > 2 else None
    c = Cat(open(path, 'rb').read())
    print('locator id:', c.id, 'version:', c.version, 'keys:', c.n_keys)
    ks = c.keys()
    hit = 0
    for k, loff in ks:
        s = str(k)
        if flt and flt not in s:
            continue
        hit += 1
        if hit <= 60:
            print('  KEY %-48s locset@0x%x' % (s, loff))
    print('matched', hit, 'of', len(ks))


if __name__ == '__main__':
    main()