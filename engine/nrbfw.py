# -*- coding: utf-8 -*-
"""NRBF (.NET BinaryFormatter) 写出器：按官方谱面里观察到的类结构重新编码。
值用嵌套 dict 表示：{'__class__': '类名', ...成员...}; 枚举为 {'__class__': 'FormatLiora.EXX', 'value__': n}。
"""
import struct

LIB = 'RADataFormats, Version=0.0.0.0, Culture=neutral, PublicKeyToken=null'
LIB_ID = 2


def s7(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def pack_str(s):
    b = s.encode('utf-8')
    return s7(len(b)) + b


class Writer:
    def __init__(self, schema, root_id=1):
        self.schema = schema      # class name -> list of (member, bt, info)
        self.buf = bytearray()
        self.root_id = root_id
        self.next_id = root_id     # root 用 root_id，library 占 LIB_ID
        self.defined = {}          # 类名 -> 首次登记该类元数据的对象 id

    def new_id(self):
        i = self.next_id
        self.next_id += 1
        if self.next_id == LIB_ID:
            self.next_id = LIB_ID + 1
        return i

    def w8(self, v): self.buf += struct.pack('<B', v & 0xFF)
    def wi32(self, v): self.buf += struct.pack('<i', v)
    def wf32(self, v): self.buf += struct.pack('<f', v)
    def wf64(self, v): self.buf += struct.pack('<d', v)

    def prim(self, pt, v):
        if pt == 1: self.w8(1 if v else 0)
        elif pt == 2: self.w8(int(v) & 0xFF)
        elif pt == 3: self.w8(ord(v) & 0xFF)  # char as single byte (仅 ASCII)
        elif pt == 6: self.wf64(float(v))
        elif pt == 7: self.buf += struct.pack('<h', int(v))
        elif pt == 8: self.wi32(int(v))
        elif pt == 9: self.buf += struct.pack('<q', int(v))
        elif pt == 10: self.buf += struct.pack('<b', int(v))
        elif pt == 11: self.wf32(float(v))
        elif pt == 14: self.buf += struct.pack('<H', int(v))
        elif pt == 15: self.buf += struct.pack('<I', int(v))
        elif pt == 16: self.buf += struct.pack('<Q', int(v))
        else: raise Exception('unsupported prim pt=%d' % pt)

    def write_mti(self, members):
        # members: list of (name, bt, info)
        for _, bt, info in members:
            self.w8(bt)
        for _, bt, info in members:
            if bt == 0:
                self.w8(info)             # pt
            elif bt == 3:
                self.buf += pack_str(info)
            elif bt == 4:
                name, libid = info if isinstance(info, tuple) else (info, LIB_ID)
                self.buf += pack_str(name)
                self.wi32(libid)
            elif bt == 7:
                self.w8(info)

    def write_class(self, obj, sys_class=False):
        name = obj['__class__']
        members = self.schema[name]
        oid = self.new_id()
        if name in self.defined:
            # ClassWithId: 复用先前的类元数据
            self.w8(0x01); self.wi32(oid); self.wi32(self.defined[name])
            for m, bt, info in members:
                self.write_value(obj.get(m), bt, info)
            return
        self.defined[name] = oid
        if sys_class:
            self.w8(0x04)
        else:
            self.w8(0x05)
        self.wi32(oid)
        self.buf += pack_str(name)
        self.wi32(len(members))
        for m, _, _ in members:
            self.buf += pack_str(m)
        self.write_mti(members)
        if not sys_class:
            self.wi32(LIB_ID)
        for m, bt, info in members:
            self.write_value(obj.get(m), bt, info)

    def write_value(self, v, bt, info):
        if bt == 0:
            self.prim(info, v)
            return
        if bt == 1:      # string
            if v is None: self.w8(0x0A)
            else:
                self.w8(0x06); self.wi32(self.new_id()); self.buf += pack_str(v)
            return
        if bt in (2, 3, 4, 5, 6, 7):
            # record-based
            if v is None:
                self.w8(0x0A); return
            if isinstance(v, str):
                self.w8(0x06); self.wi32(self.new_id()); self.buf += pack_str(v); return
            if isinstance(v, list):
                if bt == 7:
                    # ArraySinglePrimitive (0x0F)
                    pt = info
                    self.w8(0x0F); self.wi32(self.new_id()); self.wi32(len(v)); self.w8(pt)
                    for x in v: self.prim(pt, x)
                    return
                self.write_array(v, bt, info); return
            if isinstance(v, dict):
                self.write_class(v); return
            raise Exception('unexpected value %r for bt=%d' % (v, bt))
        raise Exception('unsupported bt=%d' % bt)

    def write_array(self, arr, bt, info):
        self.w8(0x07)                 # BinaryArray
        self.wi32(self.new_id())      # objectId
        self.w8(0)                    # BinaryArrayTypeEnum.Single
        self.wi32(1)                  # rank
        self.wi32(len(arr))           # length
        # element type
        if bt == 4 and isinstance(info, tuple) and info[0].endswith('[]'):
            self.w8(4); self.buf += pack_str(info[0]); self.wi32(LIB_ID)
        elif bt == 5:                 # ObjectArray
            self.w8(5)
        elif bt == 6:
            self.w8(6)
        elif bt == 7:
            self.w8(7); self.w8(info)
        else:
            self.w8(2)                # Object
        for x in arr:
            if x is None:
                self.w8(0x0A)
            elif isinstance(x, str):
                self.w8(0x06); self.wi32(self.new_id()); self.buf += pack_str(x)
            elif isinstance(x, dict):
                self.write_class(x)
            elif isinstance(x, list):
                raise Exception('nested arrays unsupported')
            else:
                raise Exception('unexpected array element %r' % (x,))

    def serialize(self, root, sys_class=False):
        # header
        self.w8(0x00); self.wi32(self.root_id); self.wi32(-1); self.wi32(1); self.wi32(0)
        # library
        self.w8(0x0C); self.wi32(LIB_ID); self.buf += pack_str(LIB)
        # root record
        self.write_class(root, sys_class=sys_class)
        # end
        self.w8(0x0B)
        return bytes(self.buf)