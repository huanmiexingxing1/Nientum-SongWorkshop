# -*- coding: utf-8 -*-
"""按官方 BinaryFormatter 写出习惯重写 FormatLiora 谱面三段流：
- 流0签名 / 流1头部：根对象 0x05；字符串内联 0x06；原始类型数组成员写成 MemberReference，数组记录 0x0F 延后到根对象之后。
- 流2事件表：根 List(0x04,id=1) 的 _items 为 MemberReference→3；0x07 BinaryArray(id=3) 元素全是 MemberReference→4..；
  随后依次写出事件对象（同类别用 0x01+metadataId 复用；内嵌枚举用负 id 0x05/0x01；NoteOrb.LongMiddleIds 的 List<int> 延后写，List<int> 用 0x04，其 _items 再延后为 0x0F 原始数组）。
"""
import struct

LIB = 'RADataFormats, Version=0.0.0.0, Culture=neutral, PublicKeyToken=null'
LIB_ID = 2
LIST_NAME_CRA = 'CRAPlayDataBase+CRAFormatDataBase'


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


class OfficialWriter:
    def __init__(self, schema):
        self.schema = schema
        self.class_defs = {}
        self.next_pos = 3
        # 负 id 池必须远离正 id 区间：实测 .NET/Mono BinaryFormatter 会按绝对值/符号归一化对象 id，
        # 正 id 到 400+ 与 -400 起的枚举类 id 相撞 → 反序列化“类型转换失败/重复登记”。官方同样保持互不相交（正≥1..1019，负-400..-1016 且错位）。
        self.next_neg = -100000
        self.out = bytearray()      # 顶层输出缓冲（含 header/library/root/顶层对象）
        self.queue = []             # 待延后写的引用对象 (id, obj)
        self.pending = []           # 待延后写的原始数组 (id, pt, arr)
        self.arr_cache = {}         # (pt, tuple(arr)) -> 已分配的数组 id（同内容数组复用，对齐官方共享空数组的行为）

    # ---------- 低层 ----------
    def w8(self, v): self.out += struct.pack('<B', v & 0xFF)
    def wi32(self, v): self.out += struct.pack('<i', v)
    def wf32(self, v): self.out += struct.pack('<f', v)
    def wf64(self, v): self.out += struct.pack('<d', float(v))

    def prim(self, pt, v):
        if pt == 1: self.w8(1 if v else 0)
        elif pt == 2: self.w8(int(v) & 0xFF)
        elif pt == 3: self.w8(ord(v) & 0xFF)
        elif pt == 6: self.wf64(v)
        elif pt == 7: self.out += struct.pack('<h', int(v))
        elif pt == 8: self.wi32(int(v))
        elif pt == 9: self.out += struct.pack('<q', int(v))
        elif pt == 10: self.out += struct.pack('<b', int(v))
        elif pt == 11: self.wf32(v)
        elif pt == 14: self.out += struct.pack('<H', int(v))
        elif pt == 15: self.out += struct.pack('<I', int(v))
        elif pt == 16: self.out += struct.pack('<Q', int(v))
        else: raise Exception('unsupported pt %d' % pt)

    def write_mti(self, members):
        for _, bt, _ in members:
            self.w8(bt)
        for _, bt, info in members:
            if bt == 0:
                self.w8(info)
            elif bt == 3:
                self.out += pack_str(info)
            elif bt == 4:
                name, libid = info if isinstance(info, tuple) else (info, LIB_ID)
                self.out += pack_str(name); self.wi32(libid)
            elif bt == 7:
                self.w8(info)

    def header(self, root_id=1):
        self.w8(0x00); self.wi32(root_id); self.wi32(-1); self.wi32(1); self.wi32(0)
        self.w8(0x0C); self.wi32(LIB_ID); self.out += pack_str(LIB)

    def is_enum(self, cls):
        m = self.schema.get(cls)
        return bool(m) and len(m) == 1 and m[0][0] == 'value__'

    def is_sys_class(self, cls):
        return cls.startswith('System.')

    # ---------- 值 ----------
    def write_value(self, v, bt, info):
        if bt == 0:
            self.prim(info, v); return
        if v is None:
            self.w8(0x0A); return
        if bt == 1:   # string
            self.w8(0x06); self.wi32(self.next_pos); self.next_pos += 1; self.out += pack_str(v); return
        if bt == 7:   # primitive array member -> MemberReference + 延后 0x0F
            key = (info, tuple(v)) if info == 8 else None   # 仅 int[] 按内容复用（官方多个空 List<int> 共享同一数组对象）
            aid = self.arr_cache.get(key) if key else None
            if aid is None:
                aid = self.next_pos; self.next_pos += 1
                if key: self.arr_cache[key] = aid
                self.pending.append((aid, info, v))
            self.w8(0x09); self.wi32(aid); return
        if bt in (2, 3, 4, 5, 6):
            if isinstance(v, str):
                self.w8(0x06); self.wi32(self.next_pos); self.next_pos += 1; self.out += pack_str(v); return
            if isinstance(v, dict):
                cls = v['__class__']
                if self.is_enum(cls):
                    nid = self.next_neg; self.next_neg -= 1
                    self.write_class(v, oid=nid); return
                # 引用类型 → 延后
                oid = self.next_pos; self.next_pos += 1
                self.w8(0x09); self.wi32(oid)
                self.queue.append((oid, v)); return
            raise Exception('unexpected value %r bt=%d' % (v, bt))
        raise Exception('unsupported bt=%d' % bt)

    # ---------- 对象 ----------
    def write_class(self, obj, oid=None, sys_class=None):
        name = obj['__class__']
        members = self.schema[name]
        if oid is None:
            oid = self.next_pos; self.next_pos += 1
        if sys_class is None:
            sys_class = self.is_sys_class(name)
        if name in self.class_defs:
            self.w8(0x01); self.wi32(oid); self.wi32(self.class_defs[name])
        else:
            self.class_defs[name] = oid
            self.w8(0x04 if sys_class else 0x05)
            self.wi32(oid)
            self.out += pack_str(name)
            self.wi32(len(members))
            for m, _, _ in members:
                self.out += pack_str(m)
            self.write_mti(members)
            if not sys_class:
                self.wi32(LIB_ID)
        for m, bt, info in members:
            self.write_value(obj.get(m), bt, info)

    def drain(self):
        """按入队顺序写出延后的引用对象与原始数组。"""
        while self.queue or self.pending:
            while self.queue:
                oid, obj = self.queue.pop(0)
                self.write_class(obj, oid=oid)
            while self.pending:
                aid, pt, arr = self.pending.pop(0)
                self.w8(0x0F); self.wi32(aid); self.wi32(len(arr)); self.w8(pt)
                for x in arr:
                    self.prim(pt, x)

    def end(self):
        self.w8(0x0B)
        return bytes(self.out)

    # ---------- 三段 ----------
    def serialize_simple(self, root):
        self.header(1)
        self.write_class(root, oid=1)
        self.drain()
        return self.end()

    def serialize_list(self, lst, items):
        # 根 List：0x04 id=1；_items → REF 3（延后的 BinaryArray）
        self.header(1)
        name = lst['__class__']
        members = self.schema[name]
        self.class_defs[name] = 1
        self.w8(0x04); self.wi32(1); self.out += pack_str(name); self.wi32(len(members))
        for m, _, _ in members:
            self.out += pack_str(m)
        self.write_mti(members)
        # _items / _size / _version
        self.w8(0x09); self.wi32(3)
        self.wi32(int(lst['_size'])); self.wi32(int(lst.get('_version', 0)))
        # BinaryArray id=3
        n = len(items)
        item_ids = list(range(4, 4 + n))
        self.next_pos = 4 + n
        self.w8(0x07); self.wi32(3); self.w8(0); self.wi32(1); self.wi32(n)
        self.w8(4); self.out += pack_str(LIST_NAME_CRA); self.wi32(LIB_ID)
        for iid in item_ids:
            self.w8(0x09); self.wi32(iid)
        # 事件对象（按 id 升序）
        for iid, obj in zip(item_ids, items):
            self.write_class(obj, oid=iid)
        self.drain()
        return self.end()