# -*- coding: utf-8 -*-
# =====================================================================
#  disp.py —— 屏幕: ILI9341 驱动 + 字库读取 + 画字/画状态栏
#
#  对外用这些(其它都是内部实现):
#    init_lcd()                  初始化屏幕(建 SPI 总线 + 复位 + 清屏)
#    tft()                       拿到屏幕对象(要用 fill/fill_rect 时)
#    fill(color) / fill_rect(x, y, w, h, color)
#    load_fonts()                打开 ASC16/HZK16(优先板内 flash) + 预载界面字模
#    mem_report()                开机打印 flash/内存/字库是否已在内存
#    text_width(s) / draw_str() / draw_gb()
#    draw_status(...) / status_msg() / boot_msg() / fatal()
#    prefetch_glyphs(f, off, span)  按页预取字模
# =====================================================================

import gc
import os
import time

from machine import Pin, SPI, SoftSPI

from cfg import *

VER = 29          # 必须和 cfg.py / main.py 里的 VER 一致(不一致开机会提示)


# ---------------- 屏幕/字库的全局状态(只在本文件里改) ----------------
_tft        = None
_bus        = None
_f_hzk      = None
_asc        = b''
_hzk_size   = 0
_hzk_base   = 0xA1
_hzk_rows   = 94
_hzk_data   = None   # 整份字库读进内存时的副本(有 PSRAM 的板子很小意思: 267KB)
_hzk_path   = ""     # 当前正在用的字库路径(读出错时用来换另一份)
_u2g        = None   # Unicode->GB2312 对照表(U2G.BIN) —— 用路径当"已就绪"标记
_u2g_count  = 0
_u2g_path   = None
_u2g_f      = None   # 打开着的 U2G.BIN
_u2g_page   = 128    # 每组多少条(128 条 = 512 字节, 一次读进来顺序扫)
_u2g_idx    = None   # 页索引: 每页第一条的 cp 列表(约 64 条 * 4B = 256B, 可全放内存)
_u2g_pages  = {}     # 页缓存: 页号 -> bytes(512 字节)
_ui_dots    = {}     # 界面文字的字模: 开机预载, 永不淘汰
_book_dots  = {}     # 正文的字模: 按页预取, 到上限就整体清空


# =====================================================================
#  ⑥ 字模 -> 像素行 查表
#     一个字节 = 8 个像素 = 16 个字节(每像素 2 字节 RGB565)
#     预先算好 256 种可能, 画字时就只剩查表和拼字节, 快很多
# =====================================================================
def _make_rows(fg, bg):
    fh = fg >> 8
    fl = fg & 0xFF
    bh = bg >> 8
    bl = bg & 0xFF
    out = []
    for v in range(256):
        row = bytearray(16)
        for i in range(8):
            j = i << 1
            if v & (0x80 >> i):
                row[j] = fh
                row[j + 1] = fl
            else:
                row[j] = bh
                row[j + 1] = bl
        out.append(bytes(row))
    return out


TH_WB = (WHITE, BLACK, _make_rows(WHITE, BLACK))   # 白字黑底
TH_BW = (BLACK, WHITE, _make_rows(BLACK, WHITE))   # 黑字白底


# =====================================================================
#  ⑥-b 主题状态: 状态栏/提示这类 disp 自己画的东西也要跟随白天/夜间
#      main.py 里改完设置后调 set_theme() 通知这里。
# =====================================================================
_th_norm = TH_BW          # 默认白天: 黑字白底
_th_sel = TH_WB
_s_bg = WHITE             # 状态栏背景
_s_fg = BLACK             # 状态栏文字
_s_bar = BLACK            # 进度条已读部分


def set_theme(night):
    """night=True -> 黑底白字; False -> 白底黑字。"""
    global _th_norm, _th_sel, _s_bg, _s_fg, _s_bar
    if night:
        _th_norm = TH_WB
        _th_sel = TH_BW
        _s_bg = BLACK
        _s_fg = WHITE
        _s_bar = WHITE
    else:
        _th_norm = TH_BW
        _th_sel = TH_WB
        _s_bg = WHITE
        _s_fg = BLACK
        _s_bar = BLACK


def ui_theme(name="norm"):
    """给 main.py 用: 取当前普通/反色主题元组"""
    return _th_sel if name == "sel" else _th_norm


# =====================================================================
#  ⑦ ILI9341 驱动
# =====================================================================
class ILI9341:
    def __init__(self, spi, cs, dc, rst, rot=ROT):
        self.spi = spi
        self.cs = cs
        self.dc = dc
        self.rst = rst
        self.rot = rot
        self.w = SCR_W
        self.h = SCR_H

        self.cs(1)
        self.dc(1)
        self.rst(1)
        time.sleep_ms(5)
        self.rst(0)
        time.sleep_ms(20)
        self.rst(1)
        time.sleep_ms(120)
        self._init_panel()

    def _reg(self, cmd, data=None):
        self.cs(0)
        self.dc(0)
        self.spi.write(bytes([cmd]))
        if data is not None:
            self.dc(1)
            self.spi.write(data)
        self.cs(1)

    def _madctl(self):
        # MX/MY/MV 决定横竖屏; bit3(0x08) 决定 BGR/RGB 颜色顺序
        if self.rot == 0:
            v = 0x40
        elif self.rot == 1:
            v = 0x20
        elif self.rot == 2:
            v = 0x80
        else:
            v = 0xE0
        if TFT_BGR:
            v |= 0x08
        return bytes([v])

    def _init_panel(self):
        r = self._reg
        r(0x01)                                   # 软复位
        time.sleep_ms(120)
        r(0xCF, b'\x00\xC1\x30')
        r(0xED, b'\x64\x03\x12\x81')
        r(0xE8, b'\x85\x00\x78')
        r(0xCB, b'\x39\x2C\x00\x34\x02')
        r(0xF7, b'\x20')
        r(0xEA, b'\x00\x00')
        r(0xC0, b'\x23')                          # 电源控制 1
        r(0xC1, b'\x10')                          # 电源控制 2
        r(0xC5, b'\x3E\x28')                      # VCOM
        r(0xC7, b'\x86')
        r(0x36, self._madctl())                   # 扫描方向
        r(0x3A, b'\x55')                          # 16bit/pixel
        r(0xB1, b'\x00\x18')
        r(0xB6, b'\x08\x82\x27')
        r(0xF2, b'\x00')
        r(0x26, b'\x01')
        r(0xE0, b'\x0F\x31\x2B\x0C\x0E\x08\x4E\xF1\x37\x07\x10\x03\x0E\x09\x00')
        r(0xE1, b'\x00\x0E\x14\x03\x11\x07\x31\xC1\x48\x08\x0F\x0C\x31\x36\x0F')
        r(0x11)                                   # 退出睡眠
        time.sleep_ms(120)
        r(0x29)                                   # 开显示
        time.sleep_ms(20)

    def _begin(self, x0, y0, x1, y1):
        # 设置显存窗口并进入写显存状态; 返回后 cs 仍为低, dc 为高
        cs = self.cs
        dc = self.dc
        spi = self.spi
        cs(0)
        dc(0)
        spi.write(b'\x2A')
        dc(1)
        spi.write(bytes([x0 >> 8, x0 & 0xFF, x1 >> 8, x1 & 0xFF]))
        dc(0)
        spi.write(b'\x2B')
        dc(1)
        spi.write(bytes([y0 >> 8, y0 & 0xFF, y1 >> 8, y1 & 0xFF]))
        dc(0)
        spi.write(b'\x2C')
        dc(1)

    def blit(self, x, y, w, h, buf):
        self._begin(x, y, x + w - 1, y + h - 1)
        self.spi.write(buf)
        self.cs(1)

    def fill_rect(self, x, y, w, h, color):
        if w <= 0 or h <= 0:
            return
        if x < 0:
            w += x
            x = 0
        if y < 0:
            h += y
            y = 0
        if x + w > self.w:
            w = self.w - x
        if y + h > self.h:
            h = self.h - y
        if w <= 0 or h <= 0:
            return
        buf = bytes([color >> 8, color & 0xFF]) * 256
        n = w * h * 2
        self._begin(x, y, x + w - 1, y + h - 1)
        spi = self.spi
        while n > 0:
            if n >= 512:
                spi.write(buf)
                n -= 512
            else:
                spi.write(buf[:n])
                n = 0
        self.cs(1)

    def fill(self, color=0):
        self.fill_rect(0, 0, self.w, self.h, color)

    def draw_asc16(self, x, y, glyph, theme):
        rows = theme[2] if len(theme) > 2 else _make_rows(theme[0], theme[1])
        self.blit(x, y, 8, 16, b''.join([rows[glyph[i]] for i in range(16)]))

    def draw_hzk16(self, x, y, dot, theme):
        rows = theme[2] if len(theme) > 2 else _make_rows(theme[0], theme[1])
        buf = b''.join([rows[dot[i]] + rows[dot[i + 1]] for i in range(0, 32, 2)])
        self.blit(x, y, 16, 16, buf)


# =====================================================================
#  ⑨ 字库读取
# =====================================================================
def _hzk_stat(off):
    """读该偏移起的 512 字节, 返回其中非 0 的字节数; 0 = 这一片是空白区, -1 = 读不到。
       GB2312 的第 10~15 区没有定义, 所以从 A1A1 排起的字库在这里一定是空白。"""
    try:
        _f_hzk.seek(off)
        d = _f_hzk.read(512)
    except Exception:
        return -1
    if len(d) < 512:
        return -1
    n = 0
    for v in d:
        if v:
            n += 1
    return n


def _detect_hzk_layout():
    """判断 HZK16 从哪个区开始, 以及一共有几个区

       HZK16 有几种常见裁剪版:
         282752 字节 = 94 区全表        (A1A1..FEFE)
         267616 字节 = 88 区 + 91 个字模(实测在 94 列布局下寻址正常)
         261696 字节 = 裁到 F7 的 87 区 (A1A1..F7FE)
         216576 字节 = 只有汉字区的 72 区, 从 B0A1 开始(没有一二三区的标点)
         262144 字节 = 被截断成 256KB 的版本

       光看大小分不清"从 A1 起还是从 B0 起", 所以直接看内容:
       A1 起的表, 第 10~15 区(偏移 9 个区)一定全是 0 字节;
       如果那里是汉字点阵, 就说明文件是从 B0A1 起的。
    """
    global _hzk_base, _hzk_rows
    zone = 94 * 32                                  # 一个区 = 3008 字节
    probe = 9 * zone                                # 第 10 区(AA)的起始偏移
    zones = _hzk_size // zone
    aa_ink = _hzk_stat(probe)                       # 第 10~15 区应该空白
    b0_ink = _hzk_stat(16 * zone)                   # 第 16 区(B0) 是汉字, 应该有墨
    if HZK_FORCE_BASE:
        base = HZK_FORCE_BASE
    elif 70 <= zones <= 80 and aa_ink != 0:
        # 只有"汉字区裁剪版"才可能从 B0 起; 87/88/94 区这些明显是 A1 起的表,
        # 不做猜测, 保持和原版一样的 A1 寻址
        base = 0xB0
    else:
        base = 0xA1
    _hzk_base = base
    _hzk_rows = zones
    print("HZK16: %d bytes, base=0x%02X, zones=%d" % (_hzk_size, _hzk_base, _hzk_rows))
    print("HZK16 probe: AA-zone ink=%d (0=空白, 说明是 A1 起), B0-zone ink=%d" % (aa_ink, b0_ink))
    if _hzk_size % zone:
        print("HZK16: tail %d bytes ignored (%d glyphs)" % (_hzk_size % zone, (_hzk_size % zone) // 32))


def _hzk_reopen_other():
    """当前字库文件读出错时, 自动切到另一份(板内 / SD 各一份时)。
       这样即使板内那份上传时坏了, 也能用 SD 上那份继续读, 不至于一个汉字都不显示。"""
    global _f_hzk, _hzk_path
    for p in ("/HZK16", LIB_ROOT + "/HZK16"):
        if p == _hzk_path:
            continue
        try:
            os.stat(p)
            f = open(p, 'rb')
        except Exception:
            continue
        try:
            _f_hzk.close()
        except Exception:
            pass
        _f_hzk = f
        _hzk_path = p
        _book_dots.clear()
        print("!! 字库读取出错, 已自动切换到 %s" % p)
        return True
    return False


def _hzk_read(b1, b2):
    """取一个 16x16 点阵(32 字节): 内存里有整份字库就直接切片, 否则去存储读。
       越界/字库里没有就返回 None。读出错会尝试换另一份字库再读一次。"""
    row = b1 - _hzk_base
    col = b2 - 0xA1
    if row < 0 or row >= _hzk_rows or col < 0 or col >= 94:
        return None
    off = (row * 94 + col) * 32
    if off + 32 > _hzk_size:
        return None
    if _hzk_data is not None:
        return _hzk_data[off:off + 32]      # 内存版: 微秒级, 不碰存储
    try:
        _f_hzk.seek(off)
        d = _f_hzk.read(32)
    except Exception as e:
        print("!! 字库读失败 @%d (%s): %r" % (off, _hzk_path, e))
        if not _hzk_reopen_other():
            return None
        try:
            _f_hzk.seek(off)
            d = _f_hzk.read(32)
        except Exception as e2:
            print("!! 换字库后仍然失败: %r" % (e2,))
            return None
    if len(d) != 32:
        return None
    return d


def _hzk_dot(b1, b2):
    """取一个 16x16 汉字点阵。
       先查内存缓存(界面字开机预载, 正文按页预取), 都没有才去 SD 卡读。
       这一层非常关键: 每读一次 SD 要 ~4ms, 一个满屏正文有 280 多个字,
       不去缓存的话翻一页光查字模就要 1 秒多。"""
    k = (b1 << 8) | b2
    d = _ui_dots.get(k)
    if d is not None:
        return d
    d = _book_dots.get(k)
    if d is not None:
        return d
    d = _hzk_read(b1, b2)
    if d is not None:
        if len(_book_dots) >= BOOK_CACHE_MAX:
            _book_dots.clear()
        _book_dots[k] = d
    return d


def _collect_gb_keys(s, out):
    """把一段 GB2312 字节串里出现的汉字 key 收进 out(字典, 用来去重)"""
    i = 0
    n = len(s)
    while i < n:
        b1 = s[i]
        if b1 >= 0xA1 and i + 1 < n and s[i + 1] >= 0xA1:
            out[(b1 << 8) | s[i + 1]] = 1
            i += 2
        else:
            i += 1


def _preload_ui_glyphs():
    """开机预载所有界面文字的字模: 之后画菜单/状态栏/提示都不用再读 SD。
       先收齐所有 key 再按 key 排序读, 相邻字模常在同一扇区, 能少读很多扇区。"""
    keys = {}
    for s in (GB_INDEX, GB_END, GB_TOP, GB_SAVED, GB_NOBOOK, GB_FAIL,
              GB_LIB, GB_NOOPEN, GB_CONT, GB_DIRBIG, GB_BADNAME,
              GB_SETTINGS, GB_BOOKMARKS, GB_SET_HINT, GB_NOBOOK2,
              GB_BM_HINT, GB_BM_HINT2, GB_BM_HINT0, GB_DELETED):
        _collect_gb_keys(s, keys)
    # 设置界面的项目名/取值文字也要预载, 不然进设置要现读 SD
    for it in SETTINGS:
        _collect_gb_keys(it[1], keys)
    for v in SETTING_LABELS.values():
        for s in v:
            _collect_gb_keys(s, keys)
    for it in MENU:
        _collect_gb_keys(it[0], keys)
    if SPEED_LOG:
        t0 = time.ticks_ms()
    ks = list(keys.keys())
    ks.sort()
    for k in ks:
        d = _hzk_read(k >> 8, k & 0xFF)
        if d is not None:
            _ui_dots[k] = d
    print("UI glyphs cached: %d" % len(_ui_dots))
    if SPEED_LOG:
        print("  [spd] ui glyph reads: %d keys, %dms" % (len(ks), time.ticks_diff(time.ticks_ms(), t0)))


def prefetch_glyphs(f, offset, span):
    """把这一页可能出现的汉字先读进缓存(只在"字库文件还在存储上"时有必要)。
       只是为了快, 不参与排版: 多读少读都不会画错, 只是快慢差别。
       顺序读的好处是相邻字模常落在同一个 512 字节扇区里, 存储几乎不用重复寻道。
       字库已经在内存里时直接返回 —— 那时取字模就是内存切片, 预取纯属浪费。"""
    if _hzk_data is not None:
        return
    try:
        f.seek(offset)
        data = f.read(span)
    except Exception as e:
        # 以前这里静默吞掉, 结果真正的读错误要等到画页时才暴露; 现在直接报出来
        print("!! 预取读失败 @%d: %r" % (offset, e))
        return
    seen = {}
    i = 0
    n = len(data) - 1
    while i < n:
        b1 = data[i]
        if 0xA1 <= b1 <= 0xF7:
            b2 = data[i + 1]
            if 0xA1 <= b2 <= 0xFE:
                k = (b1 << 8) | b2
                if seen.get(k) is None and _ui_dots.get(k) is None and _book_dots.get(k) is None:
                    seen[k] = 1
                i += 2
                continue
        i += 1
    if not seen:
        return
    keys = list(seen.keys())
    keys.sort()
    for k in keys:
        if len(_book_dots) >= BOOK_CACHE_MAX:
            _book_dots.clear()
        d = _hzk_read(k >> 8, k & 0xFF)
        if d is not None:
            _book_dots[k] = d


def draw_asc(x, y, code, theme=TH_WB):
    """画一个半角字符(code 是 0~127 的字节值) —— 正文排版用"""
    if _tft is None:
        return
    off = code * 16
    _tft.draw_asc16(x, y, _asc[off:off + 16], theme)


def draw_hzk(x, y, b1, b2, theme=TH_WB):
    """画一个 16x16 汉字(字库里没有就留空) —— 正文排版用"""
    if _tft is None:
        return
    dot = _hzk_dot(b1, b2)
    if dot is not None:
        _tft.draw_hzk16(x, y, dot, theme)


# =====================================================================
#  ⑭ 画字符串
# =====================================================================
def text_width(s):
    w = 0
    i = 0
    n = len(s)
    while i < n:
        if s[i] < 0x80:
            w += ASCII_W
            i += 1
        else:
            w += CJK_W
            i += 2
    return w


def draw_str(x, y, s, theme):
    """画 ASCII 字符串(str 类型)"""
    tft = _tft
    for ch in s:
        code = ord(ch)
        if code > 0x7F:
            code = 0x3F
        off = code * 16
        tft.draw_asc16(x, y, _asc[off:off + 16], theme)
        x += ASCII_W


# draw_gb_row 内部用局部 list + b''.join, 不需要全局缓冲(省内存)


def draw_gb_row(x, y, s, theme, width=None):
    """画 GB2312 字节串, 整行拼好后一次 SPI 发出去, 返回画完后的 x。

       为什么用 b''.join 而不是切片赋值: MicroPython 里 join 和 list 拼接是
       C 代码实现的, 比 Python 循环里的 buf[o:o+16] = ... 快一个数量级。
       实测: 切片赋值版本一行 24ms, join 版本一行 2ms。

       做法: 每行(16 行)各收集一次 "左半 + 右半" 的字节串到 list,
       最后把 16 行 join 起来发出去。纯 ASCII 补 8 像素宽, 汉字 16 像素。"""
    tft = _tft
    if tft is None:
        return x
    rows = theme[2] if len(theme) > 2 else _make_rows(theme[0], theme[1])
    if width is None:
        width = text_width(s)

    # 这一行里每个字占的"列"(每列 = 一个 8 像素块, 16 字节/行)
    parts = []          # 每个字: (左半 rows 索引列表, 右半 rows 索引列表或 None)
    cx = 0
    i = 0
    n = len(s)
    while i < n and cx + ASCII_W <= width:
        b = s[i]
        if b < 0x80:
            off = b * 16
            if off + 16 > len(_asc):
                off = 0
            parts.append(_asc[off:off + 16])
            cx += ASCII_W
            i += 1
        else:
            dot = None
            if i + 1 < n and 0xA1 <= b <= 0xF7 and 0xA1 <= s[i + 1] <= 0xFE:
                dot = _hzk_dot(b, s[i + 1])
            if dot is not None:
                parts.append(dot)
            else:
                parts.append(b'\x00' * 32)
            cx += CJK_W
            i += 2

    if not parts:
        return x

    # 按行拼: 第 j 行 = 每个字的第 j 行片段, 最后补背景到整列
    ncol = (width + ASCII_W - 1) // ASCII_W     # 向上取整到 8 像素的倍数
    bg = rows[0]
    out = []
    for j in range(16):
        seg = []
        nc = 0
        for p in parts:
            if len(p) == 16:                       # ASCII: 1 列
                seg.append(rows[p[j]])
                nc += 1
            else:                                  # 汉字: 左列 + 右列
                seg.append(rows[p[j << 1]])
                seg.append(rows[p[(j << 1) + 1]])
                nc += 2
        while nc < ncol:
            seg.append(bg)
            nc += 1
        out.append(b''.join(seg))
    # 实际宽度补到 8 的倍数(最多多画 7 像素, 视觉上看不出来)
    w2 = ncol * ASCII_W
    tft.blit(x, y, w2, CHAR_H, b''.join(out))
    return x + width


def draw_gb(x, y, s, theme):
    """画 GB2312 字节串(里面也可以混 ASCII), 返回画完后的 x"""
    tft = _tft
    i = 0
    n = len(s)
    while i < n:
        b = s[i]
        if b < 0x80:
            off = b * 16
            tft.draw_asc16(x, y, _asc[off:off + 16], theme)
            x += ASCII_W
            i += 1
        else:
            dot = None
            if i + 1 < n and 0xA1 <= b <= 0xF7 and 0xA1 <= s[i + 1] <= 0xFE:
                dot = _hzk_dot(b, s[i + 1])
            if dot is not None:
                tft.draw_hzk16(x, y, dot, theme)
            else:
                tft.fill_rect(x, y, CJK_W, CHAR_H, theme[1])
            x += CJK_W
            i += 2
    return x


def draw_status(idx, total, parts, fidx, label):
    """底部一行: [文件夹] 段号/段数 页/本段总页 …… 段内百分比
       文件夹标签放不下时会自动省略, 保证进度条和百分比不被挤掉。"""
    if not SHOW_STATUS:
        return
    tft = _tft
    if tft is None or total <= 0:
        return
    y = STATUS_Y
    tft.fill_rect(0, y, SCR_W, SCR_H - y, _s_bg)

    pct = 100 if total <= 1 else (idx * 100 // (total - 1))
    num = "%d/%d %d/%d" % (fidx + 1, parts, idx + 1, total)
    right = "%d%%" % pct
    rx = SCR_W - ASCII_W * len(right)

    x = 0
    if label is not None:
        # 标签 + 空格 + 页码 + 6px + 至少 24px 进度条 + 6px 右边距
        if text_width(label) + ASCII_W * len(num) + 44 <= rx:
            x = draw_gb(x, y, label, _th_norm) + ASCII_W
    draw_str(x, y, num, _th_norm)
    draw_str(rx, y, right, _th_norm)

    bx = x + ASCII_W * len(num) + 6
    bw = rx - 6 - bx
    if bw >= 8:
        tft.fill_rect(bx, y + 6, bw, 4, GRAY)
        fw = bw * pct // 100
        if fw > 0:
            tft.fill_rect(bx, y + 6, fw, 4, _s_bar)


def status_msg(msg, ms=TOAST_MS):
    """在状态栏临时显示一句提示(画完不恢复, 由调用者重新画状态栏)"""
    if not SHOW_STATUS:
        time.sleep_ms(ms)
        return
    if _tft is None:
        time.sleep_ms(ms)
        return
    y = STATUS_Y
    _tft.fill_rect(0, y, SCR_W, SCR_H - y, _s_bg)
    x = (SCR_W - text_width(msg)) >> 1
    if x < 0:
        x = 0
    draw_gb(x, y, msg, _th_norm)
    time.sleep_ms(ms)


def _make_tft_bus(baud):
    if TFT_BUS == "hw":
        try:
            if SD_BUS == "shared":
                # 屏幕和 SD 共用一条 SPI: 这条总线要带 MISO(读卡用)
                return SPI(TFT_SPI_ID, baudrate=baud, polarity=0, phase=0,
                           sck=Pin(TFT_PIN_SCK), mosi=Pin(TFT_PIN_MOSI),
                           miso=Pin(SD_PIN_MISO))
            return SPI(TFT_SPI_ID, baudrate=baud, polarity=0, phase=0,
                       sck=Pin(TFT_PIN_SCK), mosi=Pin(TFT_PIN_MOSI))
        except Exception as e:
            print("hw spi failed, fallback to soft spi:", repr(e))
    if baud > 1000000:
        baud = 1000000                            # 软件 SPI 别太快
    return SoftSPI(baudrate=baud, polarity=0, phase=0,
                   sck=Pin(TFT_PIN_SCK), mosi=Pin(TFT_PIN_MOSI),
                   miso=Pin(TFT_PIN_MISO))


def boot_msg(msg, extra=""):
    """开机/建索引时的居中提示(只刷中间那一行)

       这个函数在开机早期(设置还没读)会被调用, 也在阅读中建索引时调用。
       用 _s_bg/_th_norm, 没设置过主题时就是默认的白天配色。"""
    if _tft is None:
        return
    y = (SCR_H - CHAR_H) >> 1
    _tft.fill_rect(0, y, SCR_W, CHAR_H, _s_bg)
    x = (SCR_W - text_width(msg) - ASCII_W * len(extra)) >> 1
    if x < 0:
        x = 0
    x = draw_gb(x, y, msg, _th_norm)
    draw_str(x, y, extra, _th_norm)


def fatal(lines):
    for s in lines:
        print("!!", s)
    try:
        if _tft is not None:
            _tft.fill(BLACK)
            y = (SCR_H - CHAR_H * len(lines)) >> 1
            for s in lines:
                draw_str(8, y, s, TH_WB)
                y += CHAR_H
    except Exception:
        pass
    while True:
        time.sleep_ms(500)


def _pick_font(name):
    """字库优先用板子内部 flash 上的("/HZK16"), 没有才用 SD 卡上的("/sd/HZK16")。
       原因: SD 卡每读一个 32 字节字模要等十几毫秒(卡本身的命令延迟),
       而板内 flash 是微秒级 —— 把 HZK16/ASC16 拷到板子上, 翻页能快一个数量级。
       拷贝方法(Thonny): 左侧「文件」面板 → 右键本地 HZK16 → 上传到板子根目录。"""
    for p in ("/" + name, LIB_ROOT + "/" + name):
        try:
            os.stat(p)
            return p
        except Exception:
            pass
    return LIB_ROOT + "/" + name


def load_u2g():
    """准备 Unicode->GB2312 对照表(显示中文文件名要用), 返回是否可用。

       表是 PC 端生成的 U2G.BIN: 每条 4 字节 [cp_hi, cp_lo, gb1, gb2], 按 cp 升序。

       ⚠ 这里**不把整张表读进内存**: 这个固件的 GC 只能分配小块(实测最大连续块
       264 字节), 32KB 的表根本读不进来。改成分页查表:
         * 开机读一张 256 字节的"页索引"(每页第一条的 Unicode), 全放内存
         * 查一个字: 先用索引二分定位到页, 再读那一页(512 字节)顺序扫
       于是一个字 1 次 seek, 画一行文件名通常只碰 1~2 页。"""
    global _u2g, _u2g_count, _u2g_path, _u2g_f, _u2g_idx, _u2g_pages
    if _u2g is not None:
        return True
    for p in ("/U2G.BIN", LIB_ROOT + "/U2G.BIN"):
        try:
            size = os.stat(p)[6]
        except Exception:
            continue
        if size < 8 or size % 4:
            print("U2G: %s 大小不对(%d 字节), 跳过" % (p, size))
            continue
        try:
            f = open(p, 'rb')
        except Exception as e:
            print("U2G: 打不开 %s: %r" % (p, e))
            continue
        count = size // 4
        # 建页索引: 每 _u2g_page 条取第一条的 cp
        idx = []
        try:
            off = 0
            while off < count:
                f.seek(off << 2)
                rec = f.read(4)
                if len(rec) < 4:
                    break
                idx.append((rec[0] << 8) | rec[1])
                off += _u2g_page
        except Exception as e:
            print("U2G: 建索引失败 %s: %r" % (p, e))
            try:
                f.close()
            except Exception:
                pass
            continue
        _u2g_f = f
        _u2g_path = p
        _u2g_count = count
        _u2g_idx = idx
        _u2g_pages = {}
        _u2g = p                 # 用路径当"已就绪"标记
        print("U2G: 中文名对照表 %d 条已就绪 (%s, %dKB, %d 页索引 %dB)"
              % (count, p, size // 1024, len(idx), len(idx) * 4))
        return True
    return False


def u2g_ready():
    """对照表是否可用(没有就当没有中文名显示能力)"""
    return _u2g is not None


def _u2g_page_at(pg):
    """读第 pg 页(512 字节, 含 _u2g_page 条记录), 带缓存"""
    hit = _u2g_pages.get(pg)
    if hit is not None:
        return hit
    if len(_u2g_pages) >= 6:
        _u2g_pages.clear()
    try:
        _u2g_f.seek(pg * _u2g_page * 4)
        hit = _u2g_f.read(_u2g_page * 4)
    except Exception:
        return None
    if not hit:
        return None
    _u2g_pages[pg] = hit
    return hit


def u2g(cp):
    """Unicode 码位 -> (gb1, gb2); 表里没有返回 None。

       两级查找: 页索引二分(纯内存) + 页内顺序扫(1 次读)。"""
    if _u2g is None or cp < 0x80 or cp > 0xFFFF:
        return None
    idx = _u2g_idx
    # 找最后一个 首cp <= cp 的页
    lo = 0
    hi = len(idx) - 1
    pg = 0
    while lo <= hi:
        mid = (lo + hi) >> 1
        if idx[mid] <= cp:
            pg = mid
            lo = mid + 1
        else:
            hi = mid - 1
    page = _u2g_page_at(pg)
    if page is None:
        return None
    n = len(page) // 4
    for i in range(n):
        o = i << 2
        c = (page[o] << 8) | page[o + 1]
        if c == cp:
            return (page[o + 2], page[o + 3])
        if c > cp:
            break
    return None


def _sd_bench(font_path):
    """量存储的真实速度: 顺序读 64KB + 模拟读字模(32 次 32 字节随机读)。

       注意: 字库如果放在板内 flash, 拿它测出来的是 **flash 的速度, 不是 SD 卡的**。
       所以这里优先找一个 SD 卡根目录下的 .txt 来测; 找不到才退回用字库,
       并在输出里标出测的是哪个文件, 免得把"板内 flash 很快"误读成"卡很快"。"""
    if not SPEED_LOG:
        return
    target = font_path
    note = "font"
    try:
        for ent in os.ilistdir(LIB_ROOT):
            nm = ent[0]
            if (ent[1] & 0x4000) == 0 and nm.lower().endswith('.txt'):
                target = LIB_ROOT + "/" + nm
                note = "sd"
                break
    except Exception:
        pass
    label = target.rsplit('/', 1)[-1]
    try:
        size = os.stat(target)[6]
        f = open(target, 'rb')
        try:
            t0 = time.ticks_ms()
            n = 0
            while n < 65536:
                d = f.read(1024)
                if not d:
                    break
                n += len(d)
            ms = time.ticks_diff(time.ticks_ms(), t0)
            if ms < 1:
                ms = 1
            print("  [spd] sd_seq (%s %s): %dKB in %dms = %dKB/s" % (
                note, label, n // 1024, ms, (n * 1000) // (ms * 1024)))
            t0 = time.ticks_ms()
            cnt = 32
            for i in range(cnt):
                f.seek((i * 7919 * 32) % size)
                f.read(32)
            ms = time.ticks_diff(time.ticks_ms(), t0)
            print("  [spd] sd_glyph (%s): %d x 32B random reads, %dms total, %.1fms each" % (
                note, cnt, ms, ms / float(cnt)))
        finally:
            f.close()
    except Exception as e:
        print("  [spd] sd_bench failed:", repr(e))




# =====================================================================
#  对外接口
# =====================================================================
def tft():
    return _tft


def fill(color):
    if _tft is not None:
        _tft.fill(color)


def fill_rect(x, y, w, h, color):
    if _tft is not None:
        _tft.fill_rect(x, y, w, h, color)


def init_lcd(baud=None):
    """建 SPI 总线 + 初始化屏幕 + 清屏; 返回屏幕对象"""
    global _tft, _bus
    if baud is None:
        baud = TFT_BAUD
    spi_tft = _make_tft_bus(baud)
    _bus = spi_tft
    gpio_cs = Pin(TFT_PIN_CS, Pin.OUT, value=1)
    gpio_dc = Pin(TFT_PIN_DC, Pin.OUT, value=1)
    gpio_rst = Pin(TFT_PIN_RST, Pin.OUT, value=1)
    _tft = ILI9341(spi_tft, gpio_cs, gpio_dc, gpio_rst, ROT)
    # 背光: 有的模块背光单独引出一根线(如 S3 的 GPIO21), 不拉高就是黑屏
    if TFT_PIN_BL >= 0:
        try:
            Pin(TFT_PIN_BL, Pin.OUT, value=1)
        except Exception as e:
            print("backlight pin failed:", repr(e))
    _tft.fill(BLACK)
    return _tft


def bus():
    """屏幕用的那条 SPI 总线(SD_BUS="shared" 时 SD 也复用它)"""
    return _bus


def load_fonts():
    """打开字库 + 探测布局 + 预载界面字模。返回 (asc_path, hzk_path)。

       内存够大时(比如 ESP32-S3 N16R8 的 8MB PSRAM)会把**整份 HZK16 读进内存**:
       一个 267KB 的字库换来"取字模 = 内存切片", 不再每次去读 SD/字库文件。
       你那张卡读一次 32 字节要十几毫秒, 一页正文要读几十个字 —— 这一步是翻页
       快慢的分水岭。内存不够就自动退回"按需读文件", 行为不变。"""
    global _asc, _f_hzk, _hzk_size, _hzk_data, _hzk_path
    asc_path = _pick_font("ASC16")
    hzk_path = _pick_font("HZK16")
    _hzk_path = hzk_path
    f = open(asc_path, 'rb')
    try:
        _asc = f.read()
    finally:
        f.close()
    if len(_asc) < 4096:                  # 不够 4096 就补空白字模, 不让它崩
        print("ASC16: only %d bytes, pad to 4096" % len(_asc))
        _asc = _asc + b'\x00' * (4096 - len(_asc))
    _hzk_size = os.stat(hzk_path)[6]

    # 整份字库进内存(留 96KB 给别的用)
    free = gc.mem_free()
    if _hzk_size + 96 * 1024 < free:
        try:
            fh = open(hzk_path, 'rb')
            try:
                data = fh.read()
            finally:
                fh.close()
            if len(data) == _hzk_size:
                _hzk_data = data
                print("HZK16: %dKB loaded into RAM (取字模不再读存储)" % (_hzk_size // 1024))
            else:
                print("HZK16: short read %d/%d, keep file mode" % (len(data), _hzk_size))
        except Exception as e:
            print("HZK16: load into RAM failed, keep file mode:", repr(e))
            _hzk_data = None
    else:
        print("HZK16: %dKB > free RAM %dKB, keep file mode" % (_hzk_size // 1024, free // 1024))

    _f_hzk = open(hzk_path, 'rb')
    _detect_hzk_layout()
    _sd_bench(hzk_path)
    _preload_ui_glyphs()
    return asc_path, hzk_path


def mem_report():
    """开机报告: flash 多大 / 还剩多少内存 / 字库是在内存还是存储上。
       ESP32-S3 N16R8 之类带 PSRAM 的板子, 这里会看到很大的 free RAM,
       并且 HZK16 是 RAM 模式 —— 那就是翻页最快的工作状态。"""
    parts = []
    try:
        import esp
        parts.append("flash %dMB" % (esp.flash_size() // (1024 * 1024)))
    except Exception:
        pass
    parts.append("free RAM %dKB" % (gc.mem_free() // 1024))
    parts.append("HZK16 " + ("in RAM" if _hzk_data is not None else "on storage"))
    print("MEM: " + ", ".join(parts))
