# -*- coding: utf-8 -*-
"""极简 .NET Remoting BinaryFormatter (NRBF) 读取器，用于解析 FormatLiora 谱面 (.bytes)。"""
import struct

class Reader:
    def __init__(self, data):
        self.d = data
        self.p = 0
        self.objects = {}   # id -> python value / dict
        self.libs = {}      # id -> library string
        self.classes = {}   # objectId -> (name, [member names], [member type infos])

    def u8(self):
        v = self.d[self.p]; self.p += 1; return v
    def i32(self):
        v = struct.unpack_from('<i', self.d, self.p)[0]; self.p += 4; return v

    def s7(self):
        # 7-bit encoded int length prefix + utf8 (correct little-endian varint)
        d = self.d; p = self.p
        b0 = d[p]; p += 1
        if b0 < 0x80:
            n = b0
        else:
            n = b0 & 0x7F; shift = 7
            while True:
                b = d[p]; p += 1
                n |= (b & 0x7F) << shift
                if not (b & 0x80): break
                shift += 7
        self.p = p
        s = d[self.p:self.p+n].decode('utf-8', 'replace'); self.p += n
        return s

    def prim(self, pt):
        if pt == 1: v = self.u8() != 0
        elif pt == 2: v = self.u8()
        elif pt == 3: c = self.u8(); v = chr(c) if c < 128 else chr(c)
        elif pt == 6: v = struct.unpack_from('<d', self.d, self.p)[0]; self.p += 8
        elif pt == 7: v = struct.unpack_from('<h', self.d, self.p)[0]; self.p += 2
        elif pt == 8: v = self.i32()
        elif pt == 9: v = struct.unpack_from('<q', self.d, self.p)[0]; self.p += 8
        elif pt == 10: v = struct.unpack_from('<b', self.d, self.p)[0]; self.p += 1
        elif pt == 11: v = struct.unpack_from('<f', self.d, self.p)[0]; self.p += 4
        elif pt == 12: v = struct.unpack_from('<q', self.d, self.p)[0]; self.p += 8
        elif pt == 13: v = struct.unpack_from('<q', self.d, self.p)[0]; self.p += 8
        elif pt == 14: v = struct.unpack_from('<H', self.d, self.p)[0]; self.p += 2
        elif pt == 15: v = struct.unpack_from('<I', self.d, self.p)[0]; self.p += 4
        elif pt == 16: v = struct.unpack_from('<Q', self.d, self.p)[0]; self.p += 8
        else: raise Exception('unknown primitive type %d at %d' % (pt, self.p))
        return v

    def read_primtype_info(self, bt):
        # returns additional info for BinaryTypeEnum
        if bt == 0: return self.u8()          # Primitive
        if bt == 3: return self.s7()          # SystemClass
        if bt == 4: return (self.s7(), self.i32())   # Class: className + libraryId(实测多 4 字节)
        if bt == 7: return self.u8()          # PrimitiveArray (primitive type)
        return None

    def read_member_type_info(self, n):
        bts = [self.u8() for _ in range(n)]
        infos = [self.read_primtype_info(bt) for bt in bts]
        return list(zip(bts, infos))

    def read_class_info(self):
        oid = self.i32(); name = self.s7(); n = self.i32()
        names = [self.s7() for _ in range(n)]
        return oid, name, names

    def read_value(self, bt, info):
        if bt == 0:  # primitive
            return self.prim(info)
        if bt in (1, 2, 3, 4):  # string/object/systemclass/class -> a record
            return self.read_record()
        if bt == 5:  # object array . BinaryArray record
            return self.read_record()
        if bt == 6:  # string array
            return self.read_record()
        if bt == 7:  # primitive array
            return self.read_record()
        raise Exception('bad bt %d' % bt)

    def read_records_for_values(self, bts_infos):
        return [self.read_value(bt, info) for bt, info in bts_infos]

    def read_record(self):
        rt = self.u8()
        return self.read_record_body(rt)

    def read_record_body(self, rt):
        if rt == 0x00:  # SerializedStreamHeader
            root = self.i32(); hdr = self.i32(); maj = self.i32(); minv = self.i32()
            return ('header', root)
        if rt == 0x01:  # ClassWithId
            oid = self.i32(); mid = self.i32()
            name, names, bts = self.classes[mid]
            d = {'__class__': name, '__id__': oid}
            self.objects[oid] = d; self.classes[oid] = (name, names, bts)
            vals = self.read_records_for_values(bts)
            for k, v in zip(names, vals): d[k] = v
            return d
        if rt in (0x02, 0x03, 0x04, 0x05):
            oid, name, names = self.read_class_info()
            if rt in (0x04, 0x05):
                bts = self.read_member_type_info(len(names))
            else:
                bts = [(2, None)] * len(names)
            if rt in (0x03, 0x05):
                libid = self.i32(); lib = self.libs.get(libid, '?')
            d = {'__class__': name, '__id__': oid}
            self.objects[oid] = d; self.classes[oid] = (name, names, bts)
            vals = self.read_records_for_values(bts)
            for k, v in zip(names, vals): d[k] = v
            return d
        if rt == 0x06:  # BinaryObjectString
            oid = self.i32(); s = self.s7()
            self.objects[oid] = s
            return s
        if rt == 0x07:  # BinaryArray
            oid = self.i32(); at = self.u8(); rank = self.i32()
            lens = [self.i32() for _ in range(rank)]
            if at in (3, 4, 5):
                _ = [self.i32() for _ in range(rank)]
            bt = self.u8(); info = self.read_primtype_info(bt)
            n = 1
            for L in lens: n *= L
            if bt == 0:
                vals = [self.prim(info) for _ in range(n)]
            else:
                vals = []
                while len(vals) < n:
                    v = self.read_record()
                    if isinstance(v, list) and v and all(x is None for x in v):
                        vals.extend(v)   # ObjectNullMultiple(256) 展开
                    else:
                        vals.append(v)
                vals = vals[:n]
            self.objects[oid] = vals
            return vals
        if rt == 0x08:  # MemberPrimitiveTyped
            pt = self.u8(); return ('prim', pt, self.prim(pt))
        if rt == 0x09:  # MemberReference
            return ('REF', self.i32())
        if rt == 0x0A:  # ObjectNull
            return None
        if rt == 0x0B:  # MessageEnd
            return ('end',)
        if rt == 0x0C:  # BinaryLibrary
            lid = self.i32(); s = self.s7(); self.libs[lid] = s
            return ('lib', lid, s)
        if rt == 0x0D:  # ObjectNullMultiple256
            c = self.u8(); return [None] * c
        if rt == 0x0E:  # ObjectNullMultiple
            c = self.i32(); return [None] * c
        if rt == 0x0F:  # ArraySinglePrimitive
            oid = self.i32(); n = self.i32(); pt = self.u8()
            vals = [self.prim(pt) for _ in range(n)]
            self.objects[oid] = vals
            return vals
        if rt == 0x10:  # ArraySingleObject
            oid = self.i32(); n = self.i32()
            vals = []
            while len(vals) < n:
                v = self.read_record()
                if isinstance(v, list) and v and v[0] is None:
                    vals.extend(v); continue
                vals.append(v)
            self.objects[oid] = vals
            return vals
        if rt == 0x11:  # ArraySingleString
            oid = self.i32(); n = self.i32()
            vals = []
            while len(vals) < n:
                v = self.read_record()
                if isinstance(v, list) and v and v[0] is None:
                    vals.extend(v); continue
                vals.append(v)
            self.objects[oid] = vals
            return vals
        raise Exception('unknown record type 0x%02x at %d' % (rt, self.p - 1))

    def parse(self):
        rec = self.read_record()  # header
        root = rec[1]
        # read remaining top-level records until MessageEnd
        res = None
        while self.p < len(self.d):
            save = self.p
            rt = self.d[self.p]
            if rt == 0x0B:
                self.p += 1
                break
            v = self.read_record()
            if isinstance(v, dict) and '__id__' in v and v.get('__id__') == root:
                res = v
                break
            if res is None and isinstance(v, dict) and '__id__' in v:
                res = v
        return res