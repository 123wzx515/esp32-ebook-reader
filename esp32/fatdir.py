# -*- coding: utf-8 -*-
# =====================================================================
#  fatdir.py —— 自己读 FAT32 目录项(绕开 MicroPython 的名字解码)
#
#  为什么需要它
#    卡上有些名字是"GBK 字节"存的(Windows/旧工具写的), 固件按 UTF-16 读会
#    落到代理区(0xD800~0xDFFF), 转 UTF-8 失败 -> os.ilistdir() 抛 UnicodeError,
#    一抛异常整个目录就作废(看起来是空的)。
#    这个模块直接读扇区、自己解析目录项, 于是:
#      * LFN 里是 GBK 字节  -> 直接当 GB2312 用(正好和 HZK16 同源, 能显示)
#      * LFN 里是真 UTF-16  -> 用 U2G 表转成 GB2312
#      * 打开文件/进目录    -> 用 8.3 短名(纯 ASCII), 固件百分百认
#
#  用法(由 main.py 调用)
#    fatdir.init(sd)                 传入 sdcard.SDCard 对象(要能 readblocks)
#    fatdir.list_dir("/sd/jjj")      -> [(显示字节, 打开用的名字, 是否文件夹)]
#
#  只读: 全程只用 readblocks, 不做任何写操作, 不会破坏文件系统。
# =====================================================================

VER = 29          # 必须和 cfg.py / disp.py / main.py 一致

import disp        # 只为 u2g()(Unicode -> GB2312)

_rb = None         # sd.readblocks
_BPS = 0           # 每扇区字节数
_SPC = 0           # 每簇扇区数
_RSVD = 0          # 保留扇区数
_NFAT = 0
_FATSZ = 0
_ROOT = 0          # 根目录起始簇(FAT32)
_DATA0 = 0         # 数据区起始扇区(相对分区起点)
_PART0 = 0         # 分区起始扇区(卡上有 MBR 时不为 0, 实测你这张卡是 128)
_inited = False
_cache = {}        # 路径 -> [(显示字节, 名字, isdir)]


def _find_partition():
    """卡上有 MBR 就找出第一个 FAT32 分区的起始扇区; 直接是引导扇区就返回 0"""
    bs = bytearray(512)
    _rb(0, bs)
    if bs[82:87] == b'FAT32' or bs[3:11] == b'MSDOS5.0':
        return 0                              # 超级软盘(无分区表)
    for i in range(4):                        # MBR: 分区表在 446, 每项 16 字节
        o = 446 + i * 16
        ptype = bs[o + 4]
        lba = bs[o + 8] | (bs[o + 9] << 8) | (bs[o + 10] << 16) | (bs[o + 11] << 24)
        if ptype in (0x0B, 0x0C) and 0 < lba < 0x1000000:
            probe = bytearray(512)
            _rb(lba, probe)
            bps = probe[11] | (probe[12] << 8)
            if probe[82:87] == b'FAT32' or bps == 512:
                return lba
    return 0


def init(sd):
    """读引导扇区, 记住布局(自动跳过 MBR 分区表)。返回是否可用。"""
    global _rb, _BPS, _SPC, _RSVD, _NFAT, _FATSZ, _ROOT, _DATA0, _PART0, _inited
    if _inited:
        return True
    try:
        _rb = sd.readblocks
        _PART0 = _find_partition()
        bs = bytearray(512)
        _rb(_PART0, bs)
    except Exception as e:
        print("fatdir: 读引导扇区失败:", repr(e))
        return False
    if bs[510] != 0x55 or bs[511] != 0xAA:
        print("fatdir: 引导扇区签名不对, 不做原始解析")
        return False
    bps = bs[11] | (bs[12] << 8)
    if bps != 512:
        print("fatdir: 扇区大小 %d, 只支持 512" % bps)
        return False
    _BPS = bps
    _SPC = bs[13]
    _RSVD = bs[14] | (bs[15] << 8)
    _NFAT = bs[16]
    fat32 = bs[36] | (bs[37] << 8) | (bs[38] << 16) | (bs[39] << 24)
    _FATSZ = fat32
    _ROOT = bs[44] | (bs[45] << 8) | (bs[46] << 16) | (bs[47] << 24)
    if not _FATSZ or not _ROOT:
        print("fatdir: 不是 FAT32(或者布局异常), 不做原始解析")
        return False
    _DATA0 = _RSVD + _NFAT * _FATSZ
    _inited = True
    print("fatdir: FAT32 就绪 分区起=%d 簇=%d扇区 保留=%d FAT大小=%d 根簇=%d" % (
        _PART0, _SPC, _RSVD, _FATSZ, _ROOT))
    return True


def _sector(n):
    b = bytearray(512)
    _rb(_PART0 + n, b)
    return b


def _next_cluster(cl):
    off = cl * 4
    b = _sector(_RSVD + off // 512)
    o = off % 512
    v = b[o] | (b[o + 1] << 8) | (b[o + 2] << 16) | (b[o + 3] << 24)
    return v & 0x0FFFFFFF


def _iter_entries(start):
    """流式读一个目录(可能跨多个簇), 每读到一个有效项就 yield:
        (短名bytes, isdir, 起始簇, [LFN code units])

       为什么要流式: 一个 193 条的目录如果把每条的 LFN 单元列表都攒起来,
       光这一项就要 50KB+ 内存(板子只剩 60KB 左右), 会 MemoryError。
       逐条 yield 的话峰值只有一条的大小。"""
    lfn = []
    cl = start
    guard = 0
    while 2 <= cl < 0x0FFFFFF8 and guard < 64:
        guard += 1
        for s in range(_SPC):
            buf = _sector(_DATA0 + (cl - 2) * _SPC + s)
            for i in range(0, 512, 32):
                b0 = buf[i]
                if b0 == 0x00:                     # 目录结束
                    return
                if b0 == 0xE5:                     # 已删除
                    lfn = []
                    continue
                attr = buf[i + 11]
                if (attr & 0x3F) == 0x0F:          # LFN 项(13 个 UTF-16 单元, 倒序)
                    chunk = []
                    for j in (i + 1, i + 3, i + 5, i + 7, i + 9,
                              i + 14, i + 16, i + 18, i + 20, i + 22, i + 24,
                              i + 28, i + 30):
                        chunk.append(buf[j] | (buf[j + 1] << 8))
                    lfn = chunk + lfn
                    continue
                if attr & 0x08:                    # 卷标
                    lfn = []
                    continue
                sn = bytearray()
                for j in range(8):
                    c = buf[i + j]
                    if c == 0x20:
                        break
                    sn.append(c)
                ext = bytearray()
                for j in range(8, 11):
                    c = buf[i + j]
                    if c == 0x20:
                        break
                    ext.append(c)
                if ext:
                    sn.append(0x2E)
                    sn.extend(ext)
                if sn == b'.' or sn == b'..':
                    lfn = []
                    continue
                hi = buf[i + 20] | (buf[i + 21] << 8)
                lo = buf[i + 26] | (buf[i + 27] << 8)
                yield (bytes(sn), (attr & 0x10) != 0, lo | (hi << 16), lfn)
                lfn = []
        cl = _next_cluster(cl)


def _gb_from_raw(raw):
    """把"原始字节"当 GB2312/ASCII 处理 -> 可以画的字节"""
    out = bytearray()
    i = 0
    n = len(raw)
    while i < n:
        b = raw[i]
        if b == 0:
            break
        if b < 0x80:
            if b >= 0x20:
                out.append(b)
            i += 1
        elif i + 1 < n and 0xA1 <= b <= 0xF7 and 0xA1 <= raw[i + 1] <= 0xFE:
            out.append(b)
            out.append(raw[i + 1])
            i += 2
        else:
            if not out or out[-1] != 0x7E:
                out.append(0x7E)
            i += 1
    return bytes(out)


def _decode(units, short_name):
    """LFN 的 UTF-16 单元 -> 显示用 GB2312 字节。

       关键判断: 如果这些"单元"落进了 UTF-16 代理区(0xD800~0xDFFF),
       说明它根本不是 UTF-16, 而是 GBK 双字节被当成 UTF-16 读了 —— 这时把
       每个单元拆回两个字节, 正好就是原始 GBK/GB2312, 直接能画。"""
    if not units:
        return _gb_from_raw(short_name)            # 没有 LFN: 直接用 8.3 名字
    gbk = False
    for u in units:
        if 0xD800 <= u <= 0xDFFF:
            gbk = True
            break
    if gbk:
        raw = bytearray()
        for u in units:
            if u == 0 or u == 0xFFFF:
                break
            raw.append(u & 0xFF)
            raw.append((u >> 8) & 0xFF)
        return _gb_from_raw(bytes(raw))
    # 真 UTF-16: 逐个字符转 GB2312
    out = bytearray()
    for u in units:
        if u == 0 or u == 0xFFFF:
            break
        if u < 0x80:
            if u >= 0x20:
                out.append(u)
            continue
        g = disp.u2g(u)
        if g is not None:
            out.append(g[0])
            out.append(g[1])
        elif not out or out[-1] != 0x7E:
            out.append(0x7E)
    return bytes(out)


def _path_bytes(s):
    """把"内部路径(可能是 latin-1 存的短名)"还原成真正用于比较的字节。

       短名里可能是 GBK 字节, 内部存成"每字节一个字符"; 直接 .encode() 会按
       UTF-8 编码, 字节数翻倍, 和 FAT 里的名字对不上, 于是"目录不存在"。
       纯 ASCII 的情况原样 encode, 不受影响。"""
    high = False
    for ch in s:
        o = ord(ch)
        if o > 0xFF:
            return s.encode()          # 真 Unicode 名字, 走 UTF-8
        if o > 0x7F:
            high = True
    if not high:
        return s.encode()
    out = bytearray()
    for ch in s:
        out.append(ord(ch) & 0xFF)
    return bytes(out)


def _find_start(parts):
    """按路径(每段是"打开用的名字", 短名)从根目录一路找到目标目录的起始簇。

       名字比较用 bytes: 短名里可能就是 GBK 字节, 不能 decode。"""
    cl = _ROOT
    for want in parts:
        wu = _path_bytes(want).upper()
        found = None
        for (sn, isdir, start, lfn) in _iter_entries(cl):
            if sn.upper() == wu:
                found = start
                break
        if found is None:
            return None
        cl = found
    return cl


def _latin1_str(b):
    """字节 -> 字符串(每个字节对应一个字符, 完全可逆)。

       MicroPython 没有 latin-1 编解码器(只有 utf-8), 所以手工映射:
       b'\\xc7\\xb0' -> '\\u00c7\\u00b0'。反过来 main.py 的 _fs() 再变回 bytes。"""
    out = []
    for x in b:
        out.append(chr(x))
    return "".join(out)


def list_dir(path):
    """列目录(原始解析), 返回 [(显示字节, 打开用名字, isdir)]。

       名字用 latin-1 解码保存(每个字节 -> 一个字符, 完全可逆): 短名里可能含
       GBK 字节, 直接 decode() 会抛 UnicodeError。真正 open() 时由 main 的 _fs()
       还原成 bytes 路径 —— 实测 open(b'/sd/jjj/000_\\xc7\\xb0\\xd1\\xd4.TXT') 可行。"""
    hit = _cache.get(path)
    if hit is not None:
        return hit
    if not _inited:
        return []
    parts = [p for p in path.split('/') if p and p != 'sd']
    try:
        start = _find_start(parts)
    except Exception as e:
        print("fatdir: 找目录失败 %s: %r" % (path, e))
        return []
    if start is None:
        print("fatdir: 目录不存在(按短名找) %s" % path)
        return []
    out = []
    try:
        for (sn, isdir, _st, lfn) in _iter_entries(start):
            nm = _latin1_str(sn)               # 可逆, 不会抛异常
            out.append((_decode(lfn, sn), nm, isdir))
            if len(out) >= 512:                # 单个目录最多记这么多, 保内存
                break
    except Exception as e:
        print("fatdir: 解析目录失败 %s: %r" % (path, e))
        if not out:
            return []
    if len(_cache) >= 8:
        _cache.clear()
    _cache[path] = out
    return out
