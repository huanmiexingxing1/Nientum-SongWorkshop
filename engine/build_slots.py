# -*- coding: utf-8 -*-
"""多槽位新曲系统：把「不在官方 30 首曲目清单里」的闲置曲目键（theaterdoll / test 等开发用测试轨）
改名成自建 key，让工坊可以「借槽」放入自制曲，而**完全不动任何官方曲目**的资源/封面/谱面。

旧方案借用了官方 12 首曲目的槽位，结果被借位的那首歌（如 Furfur）封面/谱面被顶掉、还会玩不了。
现在只用 catalog 里存在但服务器曲目列表里没有的隐藏测试轨：
  track.theaterdoll   (_0 65481 / _1 130943)
  track.test          (_0 8188  / _1 8188)
  (track.testfreeplaymusic 只有 _0、没有 Hard 谱面键，不采用)

用法：
  py -3 build_slots.py catalog <out_dir>           # 生成改版 catalog（写到 out_dir/catalog.bin 与 catalog_10143.bin）
  py -3 build_slots.py bundle <charts.json> <out>  # 生成改版 patterns bundle；charts.json = {槽号: chart.bytes 路径}
  py -3 build_slots.py list                        # 打印槽位表
"""
import os, sys, re, json, struct, shutil

HERE = os.path.dirname(os.path.abspath(__file__))
ORIG_DIR = os.path.normpath(os.path.join(HERE, '..', 'data', 'orig_bundle'))
ORIG_CATALOGS = ['catalog.bin.orig', 'catalog_10143.bin.orig']
ORIG_BUNDLE = os.path.join(ORIG_DIR, '332dd945.bundle.orig')
CRC_OFF = 624539
CRC_ORIG = bytes.fromhex('87168449')

# 默认 2 个安全槽：借用 catalog 里「不在官方 30 首曲目清单里」的闲置隐藏测试轨，官方 30 首完全不动。
# 玩家自定义扩建（3~8 槽）时，额外槽位会借用玩家自己勾选的官方曲目轨（被借位的官方曲会被自制曲替换、从选曲列表隐藏，
# 恢复 2 槽后自动还原），由 core/deploy.py 在构建前调用 configure_slots() 动态设置。
SAFE_SLOTS = [
    (1, 'track.theaterdoll'),
    (2, 'track.test'),
]
MAX_EXPAND_SLOTS = 8
SLOTS = list(SAFE_SLOTS)
MAX_SLOTS = 2


def _validate_slots():
    """每个槽位必须：(a) catalog 里 FreePlay_<orig>_0/_1 两个难度键齐全；(b) 旧 key 不与其它含同名子串的键混淆。"""
    sys.path.insert(0, HERE)
    from cat_inspect import Cat
    keys = set(str(k) for k, _ in Cat(open(os.path.join(ORIG_DIR, ORIG_CATALOGS[0]), 'rb').read()).keys())
    for s, o in SLOTS:
        for expect in (f'FreePlay_{o}_0', f'FreePlay_{o}_1'):
            assert expect in keys, ('missing key', s, expect)
    for s1, a in SLOTS:
        for s2, b in SLOTS:
            if s1 != s2:
                # 槽1 theaterdoll 是槽3 theaterdollflipcrack 的前缀，但按 token 边界替换互不影响，只在非边界撞名时才算冲突
                assert not re.search(re.escape(a) + r'(?![a-z0-9])', b), ('substring conflict', a, b)
    return keys


def new_key_for(slot, orig):
    """等长新 key：'track.sw' + 槽号补零。"""
    n = len(orig)
    digits = n - len('track.sw')
    assert digits >= 2, orig
    k = 'track.sw' + str(slot).zfill(digits)
    assert len(k) == n, (k, orig)
    return k


SLOT_NEW = {s: new_key_for(s, o) for s, o in SLOTS}
NEW2ORIG = {SLOT_NEW[s]: o for s, o in SLOTS}
ORIG2NEW = {o: SLOT_NEW[s] for s, o in SLOTS}
ORIG2SLOT = {o: s for s, o in SLOTS}


def official_track_keys():
    """官方 30 首曲目 key 清单（用于扩建槽位勾选借用与防止重复占用）。"""
    p = os.path.join(HERE, 'templates', 'official_tracks.json')
    if not os.path.exists(p):
        p = os.path.normpath(os.path.join(HERE, '..', 'data', 'templates', 'official_tracks.json'))
    if not os.path.exists(p):
        return []
    try:
        return [x['key'] for x in json.load(open(p, encoding='utf-8')) if x.get('key')]
    except Exception:
        return []


def configure_slots(extra_origs=None, max_slots=None, strict=True):
    """按玩家扩建设置重建槽位表（默认 2 个安全隐藏槽；3 槽起借用官方曲目，最高 MAX_EXPAND_SLOTS 槽）。

    extra_origs: 槽位 3 起依次借用的官方曲目 key 列表（不能重复、必须属于官方 30 首）。
    返回 (slots, err)。err 非空表示设置无效；strict=True 时抛 RuntimeError 或不改当前表。
    """
    global SLOTS, MAX_SLOTS
    safe = list(SAFE_SLOTS)
    safe_origs = {o for _, o in safe}
    off = set(official_track_keys())
    extras = []
    err = ''
    for raw in (extra_origs or []):
        k = str(raw or '').strip()
        if not k:
            continue
        if k in safe_origs or k in extras:
            err = '重复或冲突的借用曲目: ' + k
            break
        if off and k not in off:
            err = '只能借用官方曲目轨，未知曲目: ' + k
            break
        extras.append(k)
    try:
        want = int(max_slots) if max_slots is not None else 2 + len(extras)
    except Exception:
        want = 2 + len(extras)
    want = max(2, min(MAX_EXPAND_SLOTS, want))
    if len(extras) != want - 2:
        err = '扩建到 %d 槽需要恰好选择 %d 首借用官方曲目（当前 %d 首）' % (want, want - 2, len(extras))
    if want > 2 + len(off) and off:
        err = '官方曲目数量不足，无法扩建到 %d 槽' % want
    if err:
        if strict:
            raise RuntimeError(err)
        return list(SLOTS), err
    slots = list(safe)
    for i, k in enumerate(extras):
        slots.append((3 + i, k))
    # 校验 catalog 中 _0/_1 双难度键齐全，且新 key 不与已有键冲突
    new_keys = [new_key_for(s, o) for s, o in slots]
    if len(set(new_keys)) != len(new_keys):
        raise RuntimeError('槽位新 key 冲突')
    SLOTS[:] = slots
    MAX_SLOTS = len(slots)
    SLOT_NEW.clear(); SLOT_NEW.update({s: new_key_for(s, o) for s, o in slots})
    NEW2ORIG.clear(); NEW2ORIG.update({SLOT_NEW[s]: o for s, o in slots})
    ORIG2NEW.clear(); ORIG2NEW.update({o: SLOT_NEW[s] for s, o in slots})
    ORIG2SLOT.clear(); ORIG2SLOT.update({o: s for s, o in slots})
    _validate_slots()
    return list(SLOTS), ''


def _sub_key(data: bytes, old_key: str, new_key: str) -> bytes:
    """按 token 边界替换曲目 key（old_key 后面不能紧跟小写字母/数字，避免误伤 track.testfreeplaymusic 之类长 key）。"""
    old = old_key.encode()
    new = new_key.encode()
    assert len(old) == len(new)
    pat = re.compile(re.escape(old) + rb'(?![a-z0-9])')
    return pat.sub(new, data)


# ---------------------------------------------------------------- catalog
def build_catalog_bytes(src_name):
    """对原始 catalog 做改名，返回 (bytes, log)。只替换完整 key（含边界），不做裸尾段全局替换。"""
    sys.path.insert(0, HERE)
    from cat_inspect import Cat
    d = open(os.path.join(ORIG_DIR, src_name), 'rb').read()
    orig = bytes(d)
    dd = orig
    log = []
    for slot, orig_key in SLOTS:
        nk = SLOT_NEW[slot]
        cnt = len(re.findall(re.escape(orig_key.encode()) + rb'(?![a-z0-9])', dd))
        assert cnt >= 1, orig_key
        dd = _sub_key(dd, orig_key, nk)
        log.append(f'slot{slot} {orig_key} -> {nk}: key x{cnt}')
    # CRC 清零（只改了 patterns bundle 332dd945）
    assert bytes(dd[CRC_OFF:CRC_OFF + 4]) == CRC_ORIG, bytes(dd[CRC_OFF:CRC_OFF + 4]).hex()
    dd = dd[:CRC_OFF] + b'\x00\x00\x00\x00' + dd[CRC_OFF + 4:]
    # 自检
    new_keys = [str(k) for k, _ in Cat(dd).keys()]
    for slot in SLOT_NEW:
        nk = SLOT_NEW[slot]
        for suf in ('_0', '_1'):
            assert f'FreePlay_{nk}{suf}' in new_keys, (nk, suf)
    old_keys = [str(k) for k, _ in Cat(orig).keys()]
    # 官方曲的 key（非槽位来源）必须一个不少地原样存在
    slot_origs = [o for _, o in SLOTS]
    def is_slot_key(k):
        return any(re.search(re.escape(o) + r'(?![a-z0-9])', k) for o in slot_origs)
    lost = [k for k in old_keys if not is_slot_key(k) and k not in set(new_keys)]
    assert not lost, ('official keys lost', lost[:10])
    # Cat 会把 catalog 里遗留的 trackcover_/trackthumbnail_ 前缀条目按原始曲名重建出来（即使底层 bytes 已替换），
    # 这里以真实 bytes 为准：除 slot3 内部遗留的 18 字节独立串 "theaterdollflipcrack"（曲目内部动画标记，非目录键）外，
    # 不允许任何旧目录键残留。
    raw_left = []
    for slot, o in SLOTS:
        b = o.encode()
        pat = re.compile(re.escape(b) + rb'(?![a-z0-9])')
        hits = list(pat.finditer(dd))
        for m in hits:
            # 允许：'theaterdollflipcrack' 裸串（没有 'track.' 前缀，不属于 catalog 曲目键）
            if o == 'track.theaterdollflipcrack' and dd[max(0, m.start()-6):m.start()] != b'track.':
                continue
            raw_left.append((slot, dd[max(0, m.start()-12):m.end()+8]))
    assert not raw_left, ('old slot keys left in catalog', raw_left[:5])
    leftovers = [k for k in new_keys if is_slot_key(k) and not any(k in ('trackcover_' + o, 'trackthumbnail_' + o) for _, o in SLOTS)]
    assert not leftovers, leftovers[:10]
    # 槽位新键必须存在
    for slot in SLOT_NEW:
        nk = SLOT_NEW[slot]
        assert any(k.startswith('FreePlay_' + nk + '_') for k in new_keys), nk
    changed = sorted(set(old_keys) ^ set(new_keys))
    log.append(f'changed key entries: {len(changed)}')
    return bytes(dd), log, changed, old_keys, new_keys


def write_catalogs(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    for src in ORIG_CATALOGS:
        data, log, changed, ok, nk = build_catalog_bytes(src)
        p = os.path.join(out_dir, src.replace('.orig', ''))
        open(p, 'wb').write(data)
        print('catalog', p, len(data))
        for x in log:
            print('   ', x)
        if src == ORIG_CATALOGS[0]:
            print('changed keys:', changed)
    return True


# ---------------------------------------------------------------- bundle
def normalize_chart_md5(chart_bytes, sl):
    """游戏 CRAPlayDataBase.Read 会按 TextAsset 实际字节长度校验 aMD5Hash；不同槽位的缓冲长度不同
    （slot1 Hard=131072、slot2=8192 扩容），必须按目标缓冲总长重算谱面内嵌 MD5，否则报 MissMatch MD5 读到空谱。"""
    trimmed = chart_bytes.rstrip(b'\x00')
    total = sl if len(trimmed) <= sl else (len(trimmed) + ((-len(trimmed)) % 16))
    if len(chart_bytes) == total:
        return chart_bytes
    import tempfile
    import chartgen
    fd, tmpp = tempfile.mkstemp(suffix='.bytes', dir=os.path.dirname(os.path.abspath(__file__)))
    os.close(fd)
    try:
        with open(tmpp, 'wb') as f:
            f.write(chart_bytes)
        sig, hdr, lst, items = chartgen.load_parts(tmpp)
        raw = chartgen.build_bytes(sig, hdr, lst, total=total)
        assert len(raw) == total
        return raw
    finally:
        try:
            os.remove(tmpp)
        except Exception:
            pass


def build_bundle(charts, out_path):
    """charts: {slot:int -> chart bytes}；只改槽位测试轨的 TextAsset 名，有谱面的槽替换 _0/_1 内容。"""
    import UnityPy
    env = UnityPy.load(ORIG_BUNDLE)
    want = {}  # old TextAsset name -> new name
    slot_of_new = {}  # new TextAsset name -> slot
    for slot, orig_key in SLOTS:
        nk = SLOT_NEW[slot]
        for suf in ('_0', '_1'):
            want[f'FreePlay_{orig_key}{suf}'] = f'FreePlay_{nk}{suf}'
            slot_of_new[f'FreePlay_{nk}{suf}'] = slot
    done = []
    for obj in env.objects:
        if obj.type.name == 'TextAsset':
            t = obj.read()
            if t.m_Name in want:
                old_name = t.m_Name
                new_name = want[old_name]
                slot = slot_of_new[new_name]
                if slot in charts:
                    cval = charts[slot]
                    # 按当前 TextAsset 名（_0=Normal / _1=Hard）取对应难度，不能沿用循环残留的 suf
                    _idx = 0 if old_name.endswith('_0') else 1
                    if isinstance(cval, dict):
                        chart = cval.get(_idx)
                        if chart is None:
                            chart = cval.get(str(_idx))
                        if chart is None:
                            chart = cval.get(0) or cval.get(1)
                    elif isinstance(cval, (tuple, list)):
                        chart = cval[_idx]
                    else:
                        chart = cval
                    raw = bytes(obj.get_raw_data())
                    nl = struct.unpack_from('<I', raw, 0)[0]
                    off = (4 + nl + 3) & ~3
                    sl = struct.unpack_from('<I', raw, off)[0]
                    assert off + 4 + sl == len(raw), (old_name, off, sl, len(raw))
                    trimmed = chart.rstrip(b'\x00')
                    target = sl if len(trimmed) <= sl else (len(trimmed) + ((-len(trimmed)) % 16))
                    fixed = normalize_chart_md5(chart, sl)
                    if target > sl:
                        # 谱面比原测试轨长：变长（按 16 字节对齐），UnityPy 保存时会重算对象长度
                        print(f'   [resize] {old_name}: {sl} -> {target} (md5按新长度重算)')
                    elif target != 65536:
                        print(f'   [md5] {old_name}: buffer {sl} 重算谱面MD5')
                    new_script = fixed
                    # TextAsset.m_Script 在本版 UnityPy 是「utf-8 + surrogateescape」解码的 str，这样写回才是逐字节无损的；
                    # 不要用 obj.set_raw_data()（随后 t.save() 又会用 t.m_Script 把它覆盖成受损数据）。
                    t.m_Script = new_script.decode('utf-8', 'surrogateescape')
                t.m_Name = new_name
                t.save()
                done.append((old_name, new_name))
        elif obj.type.name == 'AssetBundle':
            d = obj.read()
            cont = []
            for k, v in d.m_Container:
                if isinstance(k, str):
                    for o, n in ORIG2NEW.items():
                        # token 边界替换：别把 track.testfreeplaymusic / track.theaterdollflipcrack 误伤
                        k = re.sub(re.escape(o) + r'(?![a-z0-9])', n, k)
                cont.append((k, v))
            d.m_Container = cont
            d.save()
    miss = [o for o in want if o not in [x[0] for x in done]]
    assert not miss, miss
    f = list(env.files.values())[0]
    data = f.save(packer='none')
    open(out_path, 'wb').write(data)
    print('bundle written', out_path, len(data), 'renamed', len(done))
    return out_path


def verify_bundle(path, charts=None):
    """重新读回 bundle：确认槽位改名生效、官方曲的 TextAsset 名保持原样、谱面内容写入正确。"""
    import UnityPy
    env = UnityPy.load(path)
    names = {}
    for obj in env.objects:
        if obj.type.name == 'TextAsset':
            t = obj.read()
            raw = bytes(obj.get_raw_data())
            nl = struct.unpack_from('<I', raw, 0)[0]
            off = (4 + nl + 3) & ~3
            sl = struct.unpack_from('<I', raw, off)[0]
            names[t.m_Name] = raw[off + 4:off + 4 + sl]
    for slot, orig_key in SLOTS:
        nk = SLOT_NEW[slot]
        for suf in ('_0', '_1'):
            assert f'FreePlay_{nk}{suf}' in names, ('missing new asset', nk, suf)
        if charts and slot in charts:
            cval = charts[slot]
            if isinstance(cval, dict):
                w0, w1 = cval.get(0) or cval.get(1), cval.get(1) or cval.get(0)
            elif isinstance(cval, (tuple, list)):
                w0, w1 = cval[0], cval[1]
            else:
                w0 = w1 = cval
            g0 = names[f'FreePlay_{nk}_0']; g1 = names[f'FreePlay_{nk}_1']
            want0 = normalize_chart_md5(w0, len(g0)).rstrip(b'\x00'); want1 = normalize_chart_md5(w1, len(g1)).rstrip(b'\x00')
            got0 = g0.rstrip(b'\x00'); got1 = g1.rstrip(b'\x00')
            assert got0 == want0 and got1 == want1, ('chart mismatch', slot, len(got0), len(want0), len(got1), len(want1))
    for orig_key in ('furfur', 'xenoscars', 'hinadori', 'devourer', 'illsayitforyou', 'luckycoaster'):
        assert f'FreePlay_track.{orig_key}_0' in names, ('official missing', orig_key)
    return True


if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'list'
    if cmd == 'list':
        for s, o in SLOTS:
            print(s, o, '->', SLOT_NEW[s])
    elif cmd == 'catalog':
        write_catalogs(sys.argv[2])
    elif cmd == 'bundle':
        cj = json.load(open(sys.argv[2], encoding='utf-8'))
        charts = {int(k): open(v, 'rb').read() for k, v in cj.items()}
        build_bundle(charts, sys.argv[3])