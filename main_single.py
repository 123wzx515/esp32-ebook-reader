# -*- coding: utf-8 -*-
# =====================================================================
#  ESP32 电子书阅读器(带书库)  ·  MicroPython
#
#  硬件
#    ESP32 + ILI9341 (240x320, SPI) + SD 卡 (SPI) + 3 个按键
#
#  SD 卡根目录放:
#    text.txt   不必须了, 你可以放任意多个 .txt(或者文件夹里再放 .txt)
#    HZK16      16x16 汉字点阵字库
#    ASC16      8x16 ASCII 点阵字库
#    所有 .txt 必须是 GB2312/GBK 编码 (UTF-8 会显示成乱码)
#
#  按键 (3 个: 上 / 下 / 确认, 都接 3V3, 内部下拉, 按下为高)
#    书库:   上/下 移动(按住连发), 确认 = 进文件夹 / 打开 / 继续阅读
#    阅读:   上 = 上一页, 下 = 下一页, 确认 = 菜单
#            翻到某一段(某个 txt)的最后一页再按下, 会自动接同一文件夹的下一段
#            在第一页按上, 会回到上一段的最后一页
#    菜单:   上/下 移动, 确认 = 执行
#
#  特性
#    - 开机进书库, 第一行是"继续阅读"(接着上次那本那段那页);
#      文件名只显示 ASCII 部分(数字/字母), 中文不显示
#    - 文件夹可以一层层进去, 第一行 `..` 返回上级
#    - 一本大书可以拆成多个 txt 放在同一个文件夹里, 按文件名自然排序
#      (01 < 02 < 10), 读完自动接下一段
#    - 底部状态栏: 段号/段数 + 页/本段总页 + 段内百分比 + 进度条
#    - 每本书的分页索引缓存放在 /sd/.dsidx/ 里, 第二次打开秒开
#    - 书签 (记住是哪个 txt 的第几页)
#
#  首次运行如果白屏/花屏/乱码, 看文件末尾的「排错」一节
# =====================================================================

import os
import gc
import time
import array

from machine import Pin, SPI, SoftSPI

try:
    import sdcard            # SD 卡驱动: 必须和 main.py 一起放在板子内部 flash 上
except ImportError:          # 缺了就给个明确提示, 而不是甩一个 traceback
    sdcard = None


# =====================================================================
#  ① 板子型号 (改这一行就能换板子)
# =====================================================================
#  "esp32" = 经典 ESP32-WROOM(你现在的板子, 引脚是验过的)
#  "s3"    = ESP32-S3 模块
BOARD = "esp32"

if BOARD == "s3":
    # ---------- ESP32-S3 ----------
    # 千万别用: GPIO26~37(内部 flash, 带 PSRAM 的 R8 模块连 33~37 也占)、
    #           GPIO19/20(原生 USB, 你要用它连电脑烧程序)、
    #           GPIO0/3/45/46(strapping 启动脚)
    # 屏幕: SCK/MOSI/DC/RST 和你现在接的一样, 只有 CS 从 19(USB) 换到 10
    TFT_PIN_SCK  = 15
    TFT_PIN_MOSI = 2
    TFT_PIN_MISO = 13     # 屏幕不用读, 这个只是给"共用 SPI"预留
    TFT_PIN_CS   = 10
    TFT_PIN_DC   = 5
    TFT_PIN_RST  = 4
    # SD 卡和屏幕共用 SCK/MOSI(15/2), 只多接 MISO 和 CS 两根
    SD_PIN_SCK  = 15
    SD_PIN_MOSI = 2
    SD_PIN_MISO = 13
    SD_PIN_CS   = 21
    # 按键: 32 在 S3 上是 flash 脚, 换到 6/7/8
    KEY_UP_PIN   = 6
    KEY_DOWN_PIN = 7
    KEY_OK_PIN   = 8
    KEYS_ACTIVE_HIGH = True
    # S3 只有一条通用 SPI(SPI2), 所以 SD 必须和屏幕共用
    TFT_BUS = "hw"
    SD_BUS  = "shared"
else:
    # ---------- 经典 ESP32-WROOM (默认) ----------
    TFT_PIN_SCK  = 15
    TFT_PIN_MOSI = 2
    TFT_PIN_MISO = 0      # 显示屏只用写, 这个脚其实不用接; 只有软件 SPI 才用得到
    TFT_PIN_CS   = 19
    TFT_PIN_DC   = 5
    TFT_PIN_RST  = 4

    SD_PIN_SCK  = 18
    SD_PIN_MOSI = 23
    SD_PIN_MISO = 27
    SD_PIN_CS   = 22

    KEY_UP_PIN   = 32     # 上
    KEY_DOWN_PIN = 25     # 下
    KEY_OK_PIN   = 33     # 确认(就是你原来那颗)
    KEYS_ACTIVE_HIGH = True    # 3 个键都接 3V3, 内部下拉, 按下读高电平

    TFT_BUS = "hw"        # "hw" = 硬件 SPI(快)   "soft" = 软件 SPI(最兼容)
    SD_BUS  = "soft"      # "soft" 软件 SPI / "hw" 独立硬件 SPI(SPI2) / "shared" 和屏幕共用


# =====================================================================
#  ② 速度 (花屏就先调这两个)
# =====================================================================
TFT_BAUD = 10000000      # 硬件 SPI 一般 10M~40M 都行; 杜邦线长就降到 1000000 试
SD_BAUD  = 1000000       # 挂载完成后提到这个速度; 读卡出错就改回 400000 或 100000
                         # (SD_BUS="shared" 时速度跟随 TFT_BAUD, 这一项不生效)


# =====================================================================
#  ③ 屏幕 / 排版
# =====================================================================
ROT     = 0              # 0/1/2/3, 0 是竖屏 240x320
CHAR_H  = 16             # 字高
ASCII_W = 8              # 半角字宽
CJK_W   = 16             # 全角字宽

if ROT in (0, 2):
    SCR_W, SCR_H = 240, 320
else:
    SCR_W, SCR_H = 320, 240

SHOW_STATUS = True                                    # 阅读时底部留 1 行当状态栏
TEXT_LINES  = SCR_H // CHAR_H - (1 if SHOW_STATUS else 0)
STATUS_Y    = TEXT_LINES * CHAR_H

LIB_ROWS = SCR_H // CHAR_H - 1        # 书库: 顶部 1 行标题 + 剩下全给列表
LIB_TEXT_W = SCR_W - 12               # 列表里文字的可用宽度(右边留出滚动条)


# =====================================================================
#  ④ 文件 / 目录 / 时间参数
# =====================================================================
LIB_ROOT   = "/sd"
STATE_DIR  = "/sd/.dsidx"                       # 状态与缓存都放这个隐藏目录里
ASC_FILE   = "/sd/ASC16"
HZK_FILE   = "/sd/HZK16"
RESUME_FILE = STATE_DIR + "/resume"
BOOK_FILE   = STATE_DIR + "/book"

LONG_MS      = 800       # 备用(单键手势已废弃, 3 键用不到)
MENU_IDLE_MS = 8000      # 菜单多久没操作自动关
TOAST_MS     = 600       # 状态栏提示停留时间
READ_CHUNK   = 1024      # 分页扫描时每次读多少字节
MAX_PAGES    = 50000     # 单本索引上限
MAX_DIR_ENTRIES = 800    # 单个文件夹最多列这么多(ESP32 内存有限, 超了会提示)
BOOK_CACHE_MAX = 240     # 正文汉字点阵缓存条数(每条约 56 字节 + 字典开销 ≈ 20KB)
DIR_CACHE_MAX = 6        # 记住最近几个目录的列表(退回上级/再进去就不用重扫)
DIR_CACHE_SIZE = 400     # 超过这么多条的目录不缓存(省内存)
SPEED_LOG = True         # True = 在 REPL 打印各阶段耗时(开机/列目录/画书库/翻页),
                         # 用来定位"卡在哪"; 排查完可以改成 False 少点串口输出
CROSS_FOLDER = True      # True: 读到本文件夹最后一段, 自动进下一个文件夹的第一段
                         # (文件夹当"分段容器"用, 例如 001-020/ 021-040/ …)
                         # 如果卡上并列放着好几本无关的书, 改成 False 免得串书
KEY_REPEAT_MS = 450      # 书库里按住上下键多久开始连发
KEY_REPEAT_RATE = 110    # 连发间隔

# HZK16 寻址起点: 0 = 按文件大小/内容自动判断(推荐)
#     0xA1 = 从 A1A1 起(全表 94 区, 或裁到 F7 的 87 区)
#     0xB0 = 从 B0A1 起(只有 6763 个汉字、没有标点符号的那种裁剪版)
HZK_FORCE_BASE = 0

WHITE = 0xFFFF
BLACK = 0x0000
GRAY  = 0x8410


# =====================================================================
#  ⑤ 界面文字 (GB2312 字节, 不能用 UTF-8)
#     每行后面的注释就是这个字节串对应的汉字, 改文字要同时改字节
# =====================================================================
GB_INDEX  = b"\xcb\xf7\xd2\xfd\xd6\xd0"                    # 索引中
GB_END    = b"\xd2\xd1\xb5\xbd\xc4\xa9\xce\xb2"            # 已到末尾
GB_TOP    = b"\xd2\xd1\xb5\xbd\xbf\xaa\xcd\xb7"            # 已到开头
GB_SAVED  = b"\xd2\xd1\xb4\xe6\xca\xe9\xc7\xa9"            # 已存书签
GB_NOBOOK = b"\xce\xde\xca\xe9\xc7\xa9"                    # 无书签
GB_FAIL   = b"\xb4\xe6\xca\xe9\xc7\xa9\xca\xa7\xb0\xdc"    # 存书签失败
GB_LIB    = b"\xca\xe9\xbf\xe2"                            # 书库
GB_NOOPEN = b"\xb4\xf2\xb2\xbb\xbf\xaa"                    # 打不开
GB_CONT   = b"\xbc\xcc\xd0\xf8\xd4\xc4\xb6\xc1"            # 继续阅读
GB_DIRBIG = b"\xc4\xbf\xc2\xbc\xcc\xab\xb4\xf3"            # 目录太大
GB_BADNAME = b"\xc3\xfb\xd7\xd6\xc2\xd2\xc2\xeb"           # 名字乱码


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
        if self.rot == 0:
            return b'\x48'
        if self.rot == 1:
            return b'\x28'
        if self.rot == 2:
            return b'\x88'
        return b'\xE8'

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
        rows = theme[2]
        self.blit(x, y, 8, 16, b''.join([rows[glyph[i]] for i in range(16)]))

    def draw_hzk16(self, x, y, dot, theme):
        rows = theme[2]
        buf = b''.join([rows[dot[i]] + rows[dot[i + 1]] for i in range(0, 32, 2)])
        self.blit(x, y, 16, 16, buf)


# =====================================================================
#  ⑧ 全局状态
# =====================================================================
_tft        = None
_keys       = None
_f_text     = None
_f_hzk      = None
_asc        = b''
_text_size  = 0
_head_hash  = 0
_pages      = None
_cur        = 0
_saved_key  = None
_hzk_size   = 0
_hzk_base   = 0xA1
_hzk_rows   = 94
_ui_dots    = {}     # 界面文字的字模: 开机预载, 永不淘汰
_book_dots  = {}     # 正文的字模: 按页预取, 到上限就整体清空
_dir_cache  = {}     # 目录列表会话缓存: path -> (entries, cut, bad)

# 当前阅读的这一段(一个 txt)
_path  = ""          # 完整路径
_dir   = LIB_ROOT    # 它所在的目录
_files = []          # 同目录下所有 .txt(自然排序), 用于自动接续
_fidx  = 0           # 当前是第几段

# 书库浏览状态
_lib_path  = LIB_ROOT
_lib_items = []
_lib_sel   = 0
_lib_top   = 0

K_FILE   = 0
K_DIR    = 1
K_PARENT = 2
K_CONT   = 3
K_EMPTY  = 4

K_UP   = 0           # 按键下标
K_DOWN = 1
K_OK   = 2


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


def _hzk_read(b1, b2):
    """直接从 SD 卡读一个 16x16 点阵(32 字节); 越界/没有就返回 None"""
    row = b1 - _hzk_base
    col = b2 - 0xA1
    if row < 0 or row >= _hzk_rows or col < 0 or col >= 94:
        return None
    off = (row * 94 + col) * 32
    if off + 32 > _hzk_size:
        return None
    try:
        _f_hzk.seek(off)
        d = _f_hzk.read(32)
    except Exception:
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
              GB_LIB, GB_NOOPEN, GB_CONT, GB_DIRBIG, GB_BADNAME):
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


def _prefetch_glyphs(offset, span):
    """把这一页可能出现的汉字按"文件里从前往后"的顺序先读进缓存。
       只是为了快, 不参与排版: 多读少读都不会画错, 只是快慢差别。
       顺序读的好处是相邻字模常常落在同一个 512 字节扇区里, SD 几乎不用重复寻道。"""
    try:
        _f_text.seek(offset)
        data = _f_text.read(span)
    except Exception:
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


# =====================================================================
#  ⑩ 正文分页 (同一份代码既用来建索引, 也用来画屏幕, 保证页边界一致)
# =====================================================================
def _walk_page(f, offset, draw):
    """从 f 的 offset 开始排一页 (行数 = TEXT_LINES)。
       draw=True 时顺带画到屏幕上。
       返回: 下一页的起始偏移; -1 表示后面没有内容了(到文件末尾)。"""
    f.seek(offset)
    buf = b''
    buf_abs = offset          # buf[0] 在文件里的绝对偏移
    eof = False
    i = 0
    x = 0
    line = 0
    tft = _tft

    while True:
        if i >= len(buf):
            if eof:
                return -1
            buf_abs += len(buf)
            buf = f.read(READ_CHUNK)
            if not buf:
                eof = True
                continue
            i = 0

        b = buf[i]

        if b == 0x0A:                             # 换行
            if line == 0 and x == 0:              # 页首的空行直接吃掉, 别浪费第一行
                i += 1
                continue
            if line + 1 >= TEXT_LINES:            # 已经是本页最后一行
                return buf_abs + i + 1            # 这页到此为止(把换行吃掉)
            line += 1
            x = 0
            i += 1
            continue

        if b < 0x20:                              # \r 等控制字符: 忽略
            i += 1
            continue

        if b < 0x80:                              # 半角 ASCII
            if x + ASCII_W > SCR_W:
                if line + 1 >= TEXT_LINES:
                    return buf_abs + i
                line += 1
                x = 0
            if draw:
                off = b * 16
                tft.draw_asc16(x, line * CHAR_H, _asc[off:off + 16], TH_WB)
            x += ASCII_W
            i += 1
            continue

        # ---- 双字节汉字 (GB2312) ----
        if i + 1 >= len(buf):
            if eof:
                return -1                         # 文件最后剩半个汉字, 丢掉
            more = f.read(READ_CHUNK)
            if not more:
                eof = True
                return -1
            buf_abs += i
            buf = buf[i:] + more
            i = 0
            continue

        b2 = buf[i + 1]
        if 0xA1 <= b <= 0xF7 and 0xA1 <= b2 <= 0xFE:
            if x + CJK_W > SCR_W:
                if line + 1 >= TEXT_LINES:
                    return buf_abs + i
                line += 1
                x = 0
            if draw:
                dot = _hzk_dot(b, b2)
                if dot is not None:
                    tft.draw_hzk16(x, line * CHAR_H, dot, TH_WB)
            x += CJK_W
            i += 2
        else:
            i += 1                                # 非法字节(多半是 UTF-8 正文), 丢掉


# =====================================================================
#  ⑪ 分页索引缓存 (每本书一个缓存文件, 放在 /sd/.dsidx/ 里)
# =====================================================================
def _build_index(f, size):
    pages = array.array('l', [0])
    off = 0
    _boot_msg(GB_INDEX, " 0%")
    while len(pages) < MAX_PAGES:
        nxt = _walk_page(f, off, False)
        if nxt <= off:
            break
        pages.append(nxt)
        off = nxt
        if (len(pages) & 63) == 0:
            _boot_msg(GB_INDEX, " %d%%" % (off * 100 // size))
    return pages


def _sig32(data):
    """FNV-1a 校验和, 用来判断"这个文件有没有被换过" """
    h = 2166136261
    for b in data:
        h = ((h ^ b) * 16777619) & 0xFFFFFFFF
    return h


def _cache_file(path):
    """每本书一个缓存文件: /sd/.dsidx/<路径哈希>.idx"""
    h = 2166136261
    for ch in path:
        h = ((h ^ ord(ch)) * 16777619) & 0xFFFFFFFF
    return STATE_DIR + "/" + ("%08x.idx" % h)


def _load_index(cfile, size, h):
    """读缓存; 格式是定宽文本, 只要 read() + int() 就能读,
       不依赖 readline()/array.tobytes()/frombytes() 这些老固件可能没有的接口:
           V1 0000230940 3141592653 000493\\n     <- 文件字节数 校验和 页数
           0000000000\\n                          <- 第 0 页偏移
           0000000470\\n                          <- 第 1 页偏移
    """
    try:
        f = open(cfile, 'r')
    except OSError as e:
        # 2 = ENOENT: 这本书还没缓存, 属于正常
        if not e.args or e.args[0] != 2:
            print("open index cache failed:", repr(e))
        return None
    try:
        head = f.read(32)
        if len(head) != 32 or head[:3] != 'V1 ':
            return None
        if int(head[3:13]) != size or int(head[14:24]) != h:
            return None
        count = int(head[25:31])
        if count < 1 or count > MAX_PAGES:
            return None
        pages = array.array('l')
        while True:
            rec = f.read(11)
            if not rec:
                break
            if len(rec) != 11:
                return None
            v = int(rec)
            if pages:
                if v <= pages[len(pages) - 1]:
                    return None
            elif v != 0:
                return None
            pages.append(v)
        if len(pages) != count:
            return None
        return pages
    except Exception as e:
        print("read index cache failed:", repr(e))
        return None
    finally:
        f.close()


def _save_index(cfile, pages, size, h):
    try:
        if len(pages) > 999999:
            return
        tmp = cfile + ".tmp"
        f = open(tmp, 'w')
        try:
            head = "V1 %010d %010d %06d\n" % (size, h, len(pages))
            if len(head) != 32:               # 数字位数超出定宽格式就不写缓存
                return
            f.write(head)
            buf = []
            for v in pages:
                buf.append("%010d\n" % v)
                if len(buf) >= 64:
                    f.write("".join(buf))
                    buf = []
            if buf:
                f.write("".join(buf))
        finally:
            f.close()
        try:
            os.remove(cfile)
        except OSError:
            pass
        os.rename(tmp, cfile)
    except Exception as e:
        print("write index cache failed:", repr(e))


def page_of_offset(off):
    """二分找出 off 落在第几页"""
    lo = 0
    hi = len(_pages) - 1
    while lo < hi:
        mid = (lo + hi + 1) >> 1
        if _pages[mid] <= off:
            lo = mid
        else:
            hi = mid - 1
    return lo


# =====================================================================
#  ⑫ 路径 / 文件名 小工具
# =====================================================================
def _join(d, name):
    if d.endswith('/'):
        return d + name
    return d + '/' + name


def _parent(d):
    if d == "/" or d == "":
        return None
    i = d.rfind('/')
    if i <= 0:
        return "/"
    return d[:i]


def _basename(d):
    if d.endswith('/'):
        d = d[:-1]
    i = d.rfind('/')
    if i < 0:
        return d
    return d[i + 1:]


def _natkey(s):
    """自然排序键(字符串): 把每段数字补零到 10 位, 这样直接比较字符串就等于
       按数值比较 (2.txt 排在 10.txt 前面), 而且只占一个短字符串, 不像
       "列表套元组"那样每个名字吃掉几百字节(目录一大就爆内存)。"""
    # 快路径: 名字里没有数字(纯字母/中文)时, 补零逻辑完全用不上, 直接小写返回。
    # 目录里有几百个文件时, 这一条能省掉大量逐字符拼接。
    has_digit = False
    for c in s:
        if '0' <= c <= '9':
            has_digit = True
            break
    if not has_digit:
        return s.lower()
    out = []
    i = 0
    n = len(s)
    while i < n:
        c = s[i]
        if '0' <= c <= '9':
            j = i
            while j < n and '0' <= s[j] <= '9':
                j += 1
            num = s[i:j]
            if len(num) < 10:
                out.append("0" * (10 - len(num)))
            out.append(num)
            i = j
        else:
            out.append(c.lower())
            i += 1
    return "".join(out)


def _disp_name(name):
    """文件名转成"能显示的样子": 只留 ASCII 可见字符, 连续的非 ASCII 折成一个 '~',
       并去掉 .txt 后缀。例: '01西游记.txt' -> b'01~'  ;  '三体.txt' -> b'~'
       返回 bytes, 交给 draw_gb 画。"""
    if name.lower().endswith('.txt'):
        name = name[:-4]
    out = bytearray()
    tilde = False
    for ch in name:
        o = ord(ch)
        if 32 <= o <= 126:
            out.append(o)
            tilde = False
        elif not tilde:
            out.append(0x7E)                  # '~'
            tilde = True
    if len(out) == 0:
        out.append(0x7E)
    return bytes(out)


def _sort_key(item):
    return (0 if item[1] else 1, _natkey(item[0]))


def _clip_bytes(s, maxw):
    """把显示用的字节串截到不超过 maxw 像素(汉字 16px, ASCII 8px), 截了就补 '~'。
       放得下就原样返回; 真要截时先扣掉结尾 '~' 的 8px, 保证结果一定不超宽。"""
    if text_width(s) <= maxw:
        return s
    limit = maxw - ASCII_W
    w = 0
    i = 0
    n = len(s)
    out = bytearray()
    while i < n:
        b = s[i]
        if b < 0x80:
            cw = ASCII_W
            step = 1
        else:
            cw = CJK_W
            step = 2
        if w + cw > limit:
            out.append(0x7E)
            return bytes(out)
        out.extend(s[i:i + step])
        w += cw
        i += step
    return bytes(out)


def _list_dir(path):
    """列目录: 返回 ([(名字, 是否文件夹)], 是否被截断, 是否有名字解不出来)。

       结果按目录做会话缓存: 同一个目录(比如从子文件夹退回上级)不再重复扫。
       这一点很关键 —— 有些老固件的 ilistdir 是 O(n^2) 的, 一个两百条的目录
       要十几秒, 重复扫一遍就是白等十几秒。

       文件夹在前, 各自按自然序; 只保留文件夹和 .txt;
       隐藏文件(以 . 开头)和上一版留下的 resume.txt / book.txt 都不显示。

       用 os.ilistdir() 而不是 os.listdir()+os.stat(): ilistdir 自带类型,
       一趟扫完就行; 若对每个文件都 stat 一次, FAT 会为每个名字从头找目录项,
       几百个文件就开始明显变慢, 上千个会慢到没法用。

       注意: FAT 里的名字是 UTF-16, 转 UTF-8 时只要有一个条目不是合法 UTF-8
       (最常见是中文卷标、或用 ANSI 写进去的中文名), listdir/ilistdir 会抛
       UnicodeError。这里不把它当致命错误: 已经读到的条目照样返回,
       再用"名字乱码"提示用户去电脑上改名。"""
    hit = _dir_cache.get(path)
    if hit is not None:
        if SPEED_LOG:
            print("  [spd] listdir %s: cached (%d entries, 0ms)" % (path, len(hit[0])))
        return hit
    out = []
    cut = False
    bad = False
    skip = ("resume.txt", "book.txt")
    if SPEED_LOG:
        t0 = time.ticks_ms()
        n_raw = 0
    if hasattr(os, "ilistdir"):
        try:
            for ent in os.ilistdir(path):
                if SPEED_LOG:
                    n_raw += 1
                nm = ent[0]
                low = nm.lower()
                if nm[:1] == '.' or low in skip:
                    continue
                isdir = (ent[1] & 0x4000) != 0
                if isdir:
                    out.append((nm, True))
                elif low.endswith('.txt'):
                    out.append((nm, False))
                if len(out) >= MAX_DIR_ENTRIES:
                    cut = True
                    break
        except Exception as e:
            bad = True
            print("listdir %s: stopped after %d entries (%r)" % (path, len(out), e))
            print("  -> FAT name is not valid UTF-8 (Chinese volume label / ANSI name).")
            print("  -> rename files & folders to ASCII, or set the volume label to English.")
        out.sort(key=_sort_key)
        if SPEED_LOG:
            print("  [spd] listdir %s: raw=%d kept=%d total=%dms" % (
                path, n_raw, len(out), time.ticks_diff(time.ticks_ms(), t0)))
        return _dir_cache_put(path, out, cut, bad)
    # 老固件没有 ilistdir(或上面失败): 退回 listdir + stat, 慢, 只在小目录下可接受
    try:
        names = os.listdir(path)
    except Exception as e:
        bad = True
        print("listdir %s failed (%r)" % (path, e))
        return out, cut, bad
    for nm in names:
        low = nm.lower()
        if nm[:1] == '.' or low in skip:
            continue
        full = _join(path, nm)
        isdir = False
        try:
            isdir = (os.stat(full)[0] & 0x4000) != 0
        except Exception:
            continue
        if isdir:
            out.append((nm, True))
        elif low.endswith('.txt'):
            out.append((nm, False))
        if len(out) >= MAX_DIR_ENTRIES:
            cut = True
            break
    out.sort(key=_sort_key)
    return _dir_cache_put(path, out, cut, bad)


def _dir_cache_put(path, out, cut, bad):
    """把目录列表结果放进会话缓存(太大就不缓存, 免得吃内存)"""
    if len(out) <= DIR_CACHE_SIZE:
        if len(_dir_cache) >= DIR_CACHE_MAX:
            _dir_cache.clear()
        _dir_cache[path] = (out, cut, bad)
    return out, cut, bad


def _ensure_dir(path):
    try:
        os.mkdir(path)
    except OSError:
        pass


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


def _sd_bench(path):
    """量一下 SD 卡的真实速度: 顺序读 64KB + 模拟读字模(32 次 32 字节随机读)。
       换卡/改 SD_BAUD/SD_BUS 之后看这两个数字, 就知道有没有变快。"""
    if not SPEED_LOG:
        return
    try:
        size = os.stat(path)[6]
        f = open(path, 'rb')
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
            print("  [spd] sd_seq: %dKB in %dms = %dKB/s" % (n // 1024, ms, (n * 1000) // (ms * 1024)))
            t0 = time.ticks_ms()
            cnt = 32
            for i in range(cnt):
                f.seek((i * 7919 * 32) % size)
                f.read(32)
            ms = time.ticks_diff(time.ticks_ms(), t0)
            print("  [spd] sd_glyph: %d x 32B random reads, %dms total, %.1fms each" % (
                cnt, ms, ms / float(cnt)))
        finally:
            f.close()
    except Exception as e:
        print("  [spd] sd_bench failed:", repr(e))


def _migrate_old_state():
    """上一版把进度存在 /sd/resume.txt, 内容只有 "文件大小,偏移"(对应 /sd/text.txt)。
       新版如果还没有进度, 就把旧进度翻译过来, 这样你接着上次的位置读。
       只读不删: 旧文件留在卡上不影响使用, 你想删可以自己删。"""
    try:
        if os.stat(RESUME_FILE)[6] > 0:
            return
    except Exception:
        pass
    try:
        f = open(LIB_ROOT + "/resume.txt", 'r')
        try:
            s = f.read()
        finally:
            f.close()
        parts = s.split(',')
        if len(parts) != 2:
            return
        size = int(parts[0])
        off = int(parts[1])
        p = LIB_ROOT + "/text.txt"
        if os.stat(p)[6] != size:
            return
        if _write_pos(RESUME_FILE, p, off):
            print("migrated old resume -> %s @ %d" % (p, off))
    except Exception as e:
        print("no old resume to migrate:", repr(e))


# =====================================================================
#  ⑬ 位置存取 (续读 / 书签): 两行文本 = 文件路径 + 页偏移
# =====================================================================
def _read_pos(fname):
    try:
        f = open(fname, 'r')
        try:
            s = f.read()
        finally:
            f.close()
        lines = s.split('\n')
        if len(lines) < 2:
            return "", 0
        return lines[0], int(lines[1])
    except Exception:
        return "", 0


def _write_pos(fname, path, off):
    try:
        f = open(fname, 'w')
        try:
            f.write(path)
            f.write("\n")
            f.write("%d\n" % off)
        finally:
            f.close()
        return True
    except Exception as e:
        print("write", fname, "failed:", repr(e))
        return False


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


# =====================================================================
#  ⑮ 阅读状态栏 / 提示
# =====================================================================
def _book_label():
    """状态栏左侧的文件夹标签(书直接放在 /sd 下时不显示)"""
    if not _dir or _dir == LIB_ROOT:
        return None
    return _clip_bytes(_disp_name(_basename(_dir)), 10 * ASCII_W)


def draw_status(idx):
    """底部一行: [文件夹] 段号/段数 页/本段总页 …… 段内百分比
       文件夹标签放不下时会自动省略, 保证进度条和百分比不被挤掉。"""
    if not SHOW_STATUS:
        return
    tft = _tft
    total = len(_pages)
    parts = len(_files) if _files else 1
    y = STATUS_Y
    tft.fill_rect(0, y, SCR_W, SCR_H - y, BLACK)

    pct = 100 if total <= 1 else (idx * 100 // (total - 1))
    num = "%d/%d %d/%d" % (_fidx + 1, parts, idx + 1, total)
    right = "%d%%" % pct
    rx = SCR_W - ASCII_W * len(right)

    x = 0
    lab = _book_label()
    if lab is not None:
        # 标签 + 空格 + 页码 + 6px + 至少 24px 进度条 + 6px 右边距
        if text_width(lab) + ASCII_W * len(num) + 44 <= rx:
            x = draw_gb(x, y, lab, TH_WB) + ASCII_W
    draw_str(x, y, num, TH_WB)
    draw_str(rx, y, right, TH_WB)

    bx = x + ASCII_W * len(num) + 6
    bw = rx - 6 - bx
    if bw >= 8:
        tft.fill_rect(bx, y + 6, bw, 4, GRAY)
        fw = bw * pct // 100
        if fw > 0:
            tft.fill_rect(bx, y + 6, fw, 4, WHITE)


def status_msg(msg, ms=TOAST_MS):
    """在状态栏临时显示一句提示, 时间到了恢复读数"""
    if not SHOW_STATUS:
        time.sleep_ms(ms)
        return
    y = STATUS_Y
    _tft.fill_rect(0, y, SCR_W, SCR_H - y, BLACK)
    x = (SCR_W - text_width(msg)) >> 1
    if x < 0:
        x = 0
    draw_gb(x, y, msg, TH_WB)
    time.sleep_ms(ms)
    draw_status(_cur)


# =====================================================================
#  ⑯ 打开书 / 翻页 / 接下一段
# =====================================================================
def _close_text():
    global _f_text
    if _f_text is not None:
        try:
            _f_text.close()
        except Exception:
            pass
        _f_text = None


def _open_file(path):
    """打开一个 txt 并准备好它的分页索引(不负责画正文)。
       注意: 全部准备好之后才提交到全局状态, 中途失败不会破坏当前正在读的书。"""
    global _path, _f_text, _text_size, _head_hash, _pages
    nf = open(path, 'rb')
    size = os.stat(path)[6]
    if size <= 0:
        nf.close()
        raise ValueError("empty file")
    nf.seek(0)
    sig = nf.read(64)
    if len(sig) < 64:
        sig = sig + b'\x00' * (64 - len(sig))
    if SPEED_LOG:
        t0 = time.ticks_ms()
    h = _sig32(sig)
    cfile = _cache_file(path)
    pages = _load_index(cfile, size, h)
    hit = pages is not None
    if pages is None:
        _tft.fill(BLACK)
        pages = _build_index(nf, size)
        _save_index(cfile, pages, size, h)
    if SPEED_LOG:
        print("  [spd] open %s: cache=%s, %d pages, %dms" % (
            _basename(path), "hit" if hit else "MISS(build)", len(pages) if pages else 0,
            time.ticks_diff(time.ticks_ms(), t0)))
    if not pages:
        nf.close()
        raise ValueError("no pages")
    _close_text()
    _f_text = nf
    _path = path
    _text_size = size
    _head_hash = h
    _pages = pages


def _set_part(path):
    """把 path 所在的目录、同目录 txt 列表、段号都准备好"""
    global _dir, _files, _fidx
    d = _parent(path)
    if not d:
        d = LIB_ROOT
    files = []
    for nm, isdir in _list_dir(d)[0]:
        if not isdir:
            files.append(nm)
    if not files:
        files = [_basename(path)]
    try:
        idx = files.index(_basename(path))
    except ValueError:
        idx = 0
    _dir = d
    _files = files
    _fidx = idx


def open_book(path):
    _set_part(path)
    _open_file(path)


def show_page(idx):
    global _cur, _saved_key
    n = len(_pages)
    if n <= 0:
        return
    if idx < 0:
        idx = 0
    elif idx >= n:
        idx = n - 1

    if SPEED_LOG:
        t0 = time.ticks_ms()
    _cur = idx
    _prefetch_glyphs(_pages[idx], 1600)     # 先把这页的字模按顺序读进来, 之后画字不用等 SD
    if SPEED_LOG:
        t1 = time.ticks_ms()
    _tft.fill(BLACK)
    _walk_page(_f_text, _pages[idx], True)
    draw_status(idx)
    if SPEED_LOG:
        print("  [spd] page %d: prefetch %dms + draw %dms" % (
            idx + 1, time.ticks_diff(t1, t0), time.ticks_diff(time.ticks_ms(), t1)))

    key = (_path, _pages[idx])
    if key != _saved_key:
        _saved_key = key
        _write_pos(RESUME_FILE, _path, _pages[idx])
    gc.collect()


def _goto_part(step, at_last):
    """跳到下(step=1)/上(step=-1)一段。CROSS_FOLDER 打开时, 本文件夹读完了
       会接着去下一个/上一个"有 txt 的兄弟文件夹", 像一整本书那样连下去。"""
    global _dir, _files, _fidx
    t = _part_target(step, at_last)
    if t is None:
        status_msg(GB_END if step > 0 else GB_TOP)
        return
    path, nd, nfiles, nidx = t
    try:
        _open_file(path)
    except Exception as e:
        print("open part failed:", repr(e))
        status_msg(GB_NOOPEN)
        return
    _dir = nd
    _files = nfiles
    _fidx = nidx
    if at_last:
        show_page(len(_pages) - 1)
    else:
        show_page(0)


def _sibling_dirs():
    """返回 (父目录, 该父目录下的同级文件夹列表[自然序])"""
    parent = _parent(_dir)
    if not parent:
        parent = LIB_ROOT
    dirs = []
    for nm, isdir in _list_dir(parent)[0]:
        if isdir:
            dirs.append(nm)
    return parent, dirs


def _part_target(step, at_last):
    """算出下/上一段: 返回 (路径, 目录, 该目录的 txt 列表, 段号) 或 None
       只做计算, 不动全局状态(打开失败时不会把当前书搞坏)。"""
    j = _fidx + step
    if 0 <= j < len(_files):
        return (_join(_dir, _files[j]), _dir, _files, j)
    if not CROSS_FOLDER:
        return None
    parent, dirs = _sibling_dirs()
    try:
        cur = dirs.index(_basename(_dir))
    except ValueError:
        return None                     # 当前目录不在父目录里(比如直接在 /sd), 不跨
    i = cur + step
    while 0 <= i < len(dirs):
        nd = _join(parent, dirs[i])
        files = []
        for nm, isdir in _list_dir(nd)[0]:
            if not isdir:
                files.append(nm)
        if files:                       # 跳过空文件夹
            idx = len(files) - 1 if at_last else 0
            return (_join(nd, files[idx]), nd, files, idx)
        i += step
    return None


def next_page():
    if _cur + 1 < len(_pages):
        show_page(_cur + 1)
    else:
        _goto_part(1, False)


def prev_page():
    if _cur > 0:
        show_page(_cur - 1)
    else:
        _goto_part(-1, True)


def jump_percent(step):
    """step = +10 前进 10%, -10 后退 10% (只在当前这一段里跳)"""
    total = len(_pages)
    delta = total * step // 100
    if delta == 0:
        delta = 1 if step > 0 else -1
    target = _cur + delta
    if target < 0:
        target = 0
    elif target >= total:
        target = total - 1
    if target == _cur:
        status_msg(GB_END if step > 0 else GB_TOP)
        return
    show_page(target)


def save_bookmark():
    ok = _write_pos(BOOK_FILE, _path, _pages[_cur])
    status_msg(GB_SAVED if ok else GB_FAIL)


def goto_bookmark():
    path, off = _read_pos(BOOK_FILE)
    if not path or path[0] != '/':
        status_msg(GB_NOBOOK)
        return
    try:
        if path != _path:
            open_book(path)
        show_page(page_of_offset(off))
    except Exception as e:
        print("bookmark open failed:", repr(e))
        status_msg(GB_NOOPEN)


# =====================================================================
#  ⑰ 书库界面
# =====================================================================
def _resume_target():
    """上次读到哪: 返回 (路径, 偏移) 或 None。
       注意: 这里故意不做 os.stat 校验 —— 老固件上 stat 一个多级路径要把
       整个目录从头扫一遍(你日志里那是 8 秒), 每次进书库都白等。
       真打不开时再提示"打不开"就行。"""
    path, off = _read_pos(RESUME_FILE)
    if not path or path[0] != '/':
        return None
    if off < 0:
        off = 0
    return (path, off)


def _lib_load(path, sel):
    global _lib_path, _lib_items, _lib_sel, _lib_top
    if SPEED_LOG:
        t0 = time.ticks_ms()
    _lib_path = path
    items = []
    if path == LIB_ROOT:
        rt = _resume_target()
        if rt is not None:
            disp = GB_CONT + b" " + _disp_name(_basename(rt[0]))
            items.append((_clip_bytes(disp, LIB_TEXT_W), K_CONT, rt[0]))
    else:
        items.append((b"..", K_PARENT, None))
    entries, cut, bad = _list_dir(path)
    # 注意: 这里只存名字, 不预先算"显示用字节串"。
    # 一个文件夹几百个文件时, 只有 19 行会显示在屏上, 全算一遍纯属浪费。
    for nm, isdir in entries:
        items.append((None, K_DIR if isdir else K_FILE, nm))
    if cut:
        # 兜底: 单个目录太大, 只列前 MAX_DIR_ENTRIES 个, 后面用一行提示
        items.append((GB_DIRBIG, K_EMPTY, None))
        print("dir too big, only first %d entries listed:" % MAX_DIR_ENTRIES, path)
    if bad:
        # 有名字解不出来(非法 UTF-8): 已读到的照常列出, 再给一行提示
        items.append((GB_BADNAME, K_EMPTY, None))
    if not items:
        items.append((b"(empty)", K_EMPTY, None))
    _lib_items = items
    if sel < 0 or sel >= len(items):
        sel = 0
    _lib_sel = sel
    _lib_fix_scroll()
    if SPEED_LOG:
        print("  [spd] lib_load %s: %d items, %dms" % (path, len(items), time.ticks_diff(time.ticks_ms(), t0)))


def _item_disp(k):
    """取第 k 项的显示字节串(按需算, 只有要画的那几行才算)"""
    disp, kind, nm = _lib_items[k]
    if disp is not None:
        return disp
    d = _disp_name(nm)
    if kind == K_DIR:
        d = d + b"/"
    return _clip_bytes(d, LIB_TEXT_W)


def _lib_fix_scroll():
    global _lib_top
    n = len(_lib_items)
    if _lib_sel < _lib_top:
        _lib_top = _lib_sel
    elif _lib_sel >= _lib_top + LIB_ROWS:
        _lib_top = _lib_sel - LIB_ROWS + 1
    top_max = n - LIB_ROWS
    if top_max < 0:
        top_max = 0
    if _lib_top > top_max:
        _lib_top = top_max
    if _lib_top < 0:
        _lib_top = 0


def _draw_scrollbar():
    n = len(_lib_items)
    x = SCR_W - 3
    y0 = CHAR_H
    h = LIB_ROWS * CHAR_H
    if n <= LIB_ROWS:
        # 不需要滚动条: 把那一条区域擦掉(行只画到 SCR_W-4, 剩下 3px 没人管)
        _tft.fill_rect(x, y0, 3, h, BLACK)
        return
    _tft.fill_rect(x, y0, 3, h, GRAY)
    th = h * LIB_ROWS // n
    if th < 8:
        th = 8
    span = n - LIB_ROWS
    if span < 1:
        span = 1
    ty = y0 + (h - th) * _lib_top // span
    _tft.fill_rect(x, ty, 3, th, WHITE)


def _lib_header():
    """只重画标题行(左上目录名 + 右上 位置/总数 + 分隔线)"""
    tft = _tft
    tft.fill_rect(0, 0, SCR_W, CHAR_H - 1, BLACK)
    if _lib_path == LIB_ROOT:
        head = b"SD"
    else:
        head = _disp_name(_basename(_lib_path))
    draw_gb(4, 0, head, TH_WB)
    pos = "%d/%d" % (_lib_sel + 1, len(_lib_items))
    draw_str(SCR_W - ASCII_W * len(pos), 0, pos, TH_WB)
    tft.fill_rect(0, CHAR_H - 1, SCR_W, 1, GRAY)


def _lib_row_y(k):
    return CHAR_H + (k - _lib_top) * CHAR_H


def _draw_lib_row(k):
    """只重画列表里的一行(背景 + 文字)。
       宽度用 SCR_W-3: 把右边留给滚动条的那一条也刷掉, 免得残留 1px 竖线。"""
    y = _lib_row_y(k)
    if y < CHAR_H or (y + CHAR_H) > SCR_H:
        return
    if k >= len(_lib_items):
        return
    tft = _tft
    disp = _item_disp(k)              # 显示串按需生成(只算看得见的行)
    if k == _lib_sel:
        tft.fill_rect(0, y, SCR_W - 3, CHAR_H, WHITE)
        draw_gb(6, y, disp, TH_BW)
    else:
        tft.fill_rect(0, y, SCR_W - 3, CHAR_H, BLACK)
        draw_gb(6, y, disp, TH_WB)


def draw_lib_list():
    """只重画列表区(标题行不动), 翻页时用。
       注意: 每一行自己会先把自己的背景刷掉, 所以这里只需要清"没有行覆盖"的
       下方空白区 —— 以前这里先整块填黑(146KB)再逐行填(又146KB), 白刷一遍。"""
    n = len(_lib_items)
    # 有多少行会被画到
    rows = 0
    k = _lib_top
    while k < n and (CHAR_H + (rows + 1) * CHAR_H) <= SCR_H:
        rows += 1
        k += 1
    clear_y = CHAR_H + rows * CHAR_H
    if clear_y < SCR_H:
        _tft.fill_rect(0, clear_y, SCR_W, SCR_H - clear_y, BLACK)
    k = _lib_top
    while k < n:
        y = _lib_row_y(k)
        if (y + CHAR_H) > SCR_H:
            break
        _draw_lib_row(k)
        k += 1
    _draw_scrollbar()


def draw_lib():
    """画整页书库。注意: 标题行 + 列表区合起来正好是整屏, 所以不需要再整屏填黑
       (以前这里 fill(BLACK) 之后 draw_lib_list 又填一遍列表区, 白刷了 150KB)。"""
    if SPEED_LOG:
        t0 = time.ticks_ms()
    _lib_header()
    draw_lib_list()
    if SPEED_LOG:
        print("  [spd] draw_lib: %dms" % time.ticks_diff(time.ticks_ms(), t0))


def _move_lib(step):
    """上下移动高亮。
       在窗口内移动: 只重画"旧行+新行"(约 2 行, 十几毫秒)。
       走到窗口底/顶时: 整页翻一屏(一次跨 LIB_ROWS 项), 而不是一行一行滚。
       为什么这样做: 屏幕没法"整体上移一个像素", 想滚一行就得把整个列表区
       重画一遍(十几万像素, 你这块屏实测 ~700ms); 一行一滚等于每按一次都等 700ms
       却只前进一个。整页翻的话, 194 个文件从 194 次重画变成 11 次。"""
    global _lib_sel, _lib_top
    n = len(_lib_items)
    new_sel = _lib_sel + step
    if new_sel < 0 or new_sel >= n:
        return
    old_sel = _lib_sel
    old_top = _lib_top
    _lib_sel = new_sel
    if new_sel < _lib_top:
        # 往上翻一页: 高亮落在窗口最底行
        _lib_top = new_sel - LIB_ROWS + 1
        if _lib_top < 0:
            _lib_top = 0
    elif new_sel >= _lib_top + LIB_ROWS:
        # 往下翻一页: 高亮落在窗口最顶行
        _lib_top = new_sel
    if _lib_top != old_top:
        _lib_header()
        draw_lib_list()
    else:
        _lib_header()
        _draw_lib_row(old_sel)
        _draw_lib_row(_lib_sel)


def _lib_flash(msg, ms=700):
    """在标题行临时提示一句, 然后重画书库"""
    _tft.fill_rect(0, 0, SCR_W, CHAR_H, BLACK)
    draw_gb((SCR_W - text_width(msg)) >> 1, 0, msg, TH_WB)
    time.sleep_ms(ms)
    draw_lib()


def library(start_dir=None, start_name=None):
    """书库界面。返回 (要打开的文件路径, 要跳到的偏移或 None)
       start_dir/start_name: 从阅读界面回到书库时, 停在刚才那个文件夹、高亮刚才那本"""
    global _lib_sel
    start = LIB_ROOT
    if start_dir:
        try:
            os.stat(start_dir)          # 只用 stat, 不列目录(列目录可能撞上坏名字)
            start = start_dir
        except Exception:
            start = LIB_ROOT
    _lib_load(start, 0)
    if start_name:
        k = 0
        for it in _lib_items:
            if it[2] == start_name:
                _lib_sel = k
                break
            k += 1
        _lib_fix_scroll()
    draw_lib()
    _keys.repeat = (KEY_REPEAT_MS, KEY_REPEAT_MS, 0)
    while True:
        i = _keys.poll(None)
        if i == K_UP:
            if _lib_sel > 0:
                _move_lib(-1)
        elif i == K_DOWN:
            if _lib_sel + 1 < len(_lib_items):
                _move_lib(1)
        else:
            disp, kind, nm = _lib_items[_lib_sel]
            if kind == K_CONT:
                rt = _resume_target()
                if rt is None:
                    _lib_load(LIB_ROOT, 0)
                    draw_lib()
                else:
                    return rt
            elif kind == K_PARENT:
                p = _parent(_lib_path)
                if not p or p == "/":
                    p = LIB_ROOT
                _lib_load(p, 0)
                draw_lib()
            elif kind == K_DIR:
                _lib_load(_join(_lib_path, nm), 0)
                draw_lib()
            elif kind == K_FILE:
                return (_join(_lib_path, nm), None)


# =====================================================================
#  ⑱ 菜单 (上/下 移动, 确认 = 执行)
# =====================================================================
CMD_PREV  = 1
CMD_NEXT  = 2
CMD_MARK  = 3
CMD_GOTO  = 4
CMD_BACK  = 5
CMD_FWD   = 6
CMD_HOME  = 7
CMD_LIB   = 8
CMD_CLOSE = 9

MENU = (
    (b"\xc9\xcf\xd2\xbb\xd2\xb3",             CMD_PREV),    # 上一页
    (b"\xcf\xc2\xd2\xbb\xd2\xb3",             CMD_NEXT),    # 下一页
    (b"\xb4\xe6\xca\xe9\xc7\xa9",             CMD_MARK),    # 存书签
    (b"\xcc\xf8\xb5\xbd\xca\xe9\xc7\xa9",     CMD_GOTO),    # 跳到书签
    (b"\xba\xf3\xcd\xcb10%",                  CMD_BACK),    # 后退10%
    (b"\xc7\xb0\xbd\xf810%",                  CMD_FWD),     # 前进10%
    (b"\xbb\xd8\xb5\xbd\xbf\xaa\xcd\xb7",     CMD_HOME),    # 回到开头
    (b"\xca\xe9\xbf\xe2",                     CMD_LIB),     # 书库
    (b"\xbc\xcc\xd0\xf8\xd4\xc4\xb6\xc1",     CMD_CLOSE),   # 继续阅读
)


MENU_X0 = 12
MENU_H = 12 + CHAR_H * (len(MENU) + 1)      # 上下各留 6px, 标题 1 行 + n 项
MENU_Y0 = (SCR_H - MENU_H) >> 1


def _menu_item_y(k):
    return MENU_Y0 + 6 + CHAR_H + k * CHAR_H


def draw_menu(sel):
    """整块菜单(打开菜单时画一次)"""
    tft = _tft
    boxw = SCR_W - 2 * MENU_X0
    tft.fill_rect(MENU_X0, MENU_Y0, boxw, MENU_H, WHITE)

    total = len(_pages)
    parts = len(_files) if _files else 1
    pct = 100 if total <= 1 else (_cur * 100 // (total - 1))
    title = "%d/%d %d/%d %d%%" % (_fidx + 1, parts, _cur + 1, total, pct)
    tx = MENU_X0 + 10
    lab = _book_label()
    if lab is not None and text_width(lab) + ASCII_W * len(title) + 28 <= boxw - 20:
        tx = draw_gb(tx, MENU_Y0 + 6, lab, TH_BW) + ASCII_W
    draw_str(tx, MENU_Y0 + 6, title, TH_BW)

    for k in range(len(MENU)):
        _draw_menu_item(k, k == sel)


def _draw_menu_item(k, on):
    """只重画菜单里的一行 —— 上下移动时只动两行, 不用整屏重画"""
    tft = _tft
    boxw = SCR_W - 2 * MENU_X0
    y = _menu_item_y(k)
    if on:
        tft.fill_rect(MENU_X0 + 4, y, boxw - 8, CHAR_H, BLACK)
        draw_gb(MENU_X0 + 18, y, MENU[k][0], TH_WB)
    else:
        tft.fill_rect(MENU_X0 + 4, y, boxw - 8, CHAR_H, WHITE)
        draw_gb(MENU_X0 + 18, y, MENU[k][0], TH_BW)


def run_cmd(cmd):
    """返回 True = 继续阅读, False = 回书库"""
    if cmd == CMD_CLOSE:
        show_page(_cur)
    elif cmd == CMD_LIB:
        return False
    elif cmd == CMD_PREV:
        prev_page()
    elif cmd == CMD_NEXT:
        next_page()
    elif cmd == CMD_HOME:
        show_page(0)
    elif cmd == CMD_MARK:
        show_page(_cur)
        save_bookmark()
    elif cmd == CMD_GOTO:
        show_page(_cur)
        goto_bookmark()
    elif cmd == CMD_BACK:
        show_page(_cur)
        jump_percent(-10)
    elif cmd == CMD_FWD:
        show_page(_cur)
        jump_percent(10)
    else:
        show_page(_cur)
    return True


def _menu_move(sel, step):
    """上下移动高亮: 只重画旧行和新行(不整屏重画), 返回新的 sel"""
    n = len(MENU)
    old = sel
    sel += step
    if sel < 0:
        sel = n - 1
    elif sel >= n:
        sel = 0
    if sel != old:
        _draw_menu_item(old, False)
        _draw_menu_item(sel, True)
    return sel


def open_menu():
    """返回 True = 继续阅读, False = 回书库"""
    sel = len(MENU) - 1                   # 默认停在"继续阅读", 一下就能退出
    if SPEED_LOG:
        t0 = time.ticks_ms()
    draw_menu(sel)
    if SPEED_LOG:
        print("menu open: %d ms" % time.ticks_diff(time.ticks_ms(), t0))
    _keys.repeat = (KEY_REPEAT_MS, KEY_REPEAT_MS, 0)
    idle = time.ticks_ms()
    while True:
        i = _keys.poll(100)
        if i is None:
            if time.ticks_diff(time.ticks_ms(), idle) >= MENU_IDLE_MS:
                show_page(_cur)
                return True
            continue
        idle = time.ticks_ms()
        if i == K_UP:
            sel = _menu_move(sel, -1)
        elif i == K_DOWN:
            sel = _menu_move(sel, 1)
        else:
            return run_cmd(MENU[sel][1])


# =====================================================================
#  ⑲ 按键 (3 个: 上/下/确认, 按下即触发; 上/下 可连发)
# =====================================================================
class Keys:
    def __init__(self, pins, active_high=True, repeat=(0, 0, 0), rate=KEY_REPEAT_RATE):
        self.pins = pins
        self.ah = active_high
        self.n = len(pins)
        self.down = [False] * self.n
        self.t_down = [0] * self.n
        self.t_rep = [0] * self.n
        self.repeat = repeat
        self.rate = rate

    def _p(self, i):
        v = self.pins[i].value()
        return (v == 1) if self.ah else (v == 0)

    def poll(self, timeout_ms=None):
        """返回按下的键下标(K_UP/K_DOWN/K_OK); 超时返回 None"""
        t0 = time.ticks_ms()
        while True:
            for i in range(self.n):
                if self._p(i):
                    if not self.down[i]:
                        time.sleep_ms(8)                  # 按下消抖
                        if self._p(i):
                            self.down[i] = True
                            self.t_down[i] = time.ticks_ms()
                            self.t_rep[i] = self.t_down[i] + self.repeat[i]
                            return i
                    elif self.repeat[i] and time.ticks_diff(time.ticks_ms(), self.t_rep[i]) >= 0:
                        self.t_rep[i] = time.ticks_ms() + self.rate
                        return i
                elif self.down[i]:
                    time.sleep_ms(6)                      # 松开消抖
                    if not self._p(i):
                        self.down[i] = False
            if timeout_ms is not None and time.ticks_diff(time.ticks_ms(), t0) >= timeout_ms:
                return None
            time.sleep_ms(6)


# =====================================================================
#  ⑳ 启动
# =====================================================================
def _make_tft_bus(baud):
    if TFT_BUS == "hw":
        try:
            if SD_BUS == "shared":
                # 屏幕和 SD 共用一条 SPI: 这条总线要带 MISO(读卡用)
                return SPI(1, baudrate=baud, polarity=0, phase=0,
                           sck=Pin(TFT_PIN_SCK), mosi=Pin(TFT_PIN_MOSI),
                           miso=Pin(SD_PIN_MISO))
            return SPI(1, baudrate=baud, polarity=0, phase=0,
                       sck=Pin(TFT_PIN_SCK), mosi=Pin(TFT_PIN_MOSI))
        except Exception as e:
            print("hw spi failed, fallback to soft spi:", repr(e))
    if baud > 1000000:
        baud = 1000000                            # 软件 SPI 别太快
    return SoftSPI(baudrate=baud, polarity=0, phase=0,
                   sck=Pin(TFT_PIN_SCK), mosi=Pin(TFT_PIN_MOSI),
                   miso=Pin(TFT_PIN_MISO))


def _boot_msg(msg, extra=""):
    """开机/建索引时的居中提示(只刷中间那一行)"""
    if _tft is None:
        return
    y = (SCR_H - CHAR_H) >> 1
    _tft.fill_rect(0, y, SCR_W, CHAR_H, BLACK)
    x = (SCR_W - text_width(msg) - ASCII_W * len(extra)) >> 1
    if x < 0:
        x = 0
    x = draw_gb(x, y, msg, TH_WB)
    draw_str(x, y, extra, TH_WB)


def _fatal(lines):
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


def _spd(label, t0):
    """打一行阶段耗时, 返回新的计时起点(SPEED_LOG 关着时几乎零开销)"""
    if SPEED_LOG:
        now = time.ticks_ms()
        print("  [spd] %s: %dms" % (label, time.ticks_diff(now, t0)))
        return now
    return t0


def main():
    global _tft, _keys, _f_text, _f_hzk, _asc, _hzk_size

    t = time.ticks_ms()
    t_boot = t

    # ---------- 屏幕 ----------
    spi_tft = _make_tft_bus(TFT_BAUD)
    gpio_cs = Pin(TFT_PIN_CS, Pin.OUT, value=1)
    gpio_dc = Pin(TFT_PIN_DC, Pin.OUT, value=1)
    gpio_rst = Pin(TFT_PIN_RST, Pin.OUT, value=1)
    _tft = ILI9341(spi_tft, gpio_cs, gpio_dc, gpio_rst, ROT)
    _tft.fill(BLACK)
    t = _spd("tft init+first fill", t)

    # ---------- SD 卡 ----------
    if sdcard is None:
        _fatal(["sdcard.py MISSING",
                "copy sdcard.py to /sdcard.py",
                "or /lib/sdcard.py",
                "(not onto the SD card)"])
        return
    spi_sd = None
    if SD_BUS == "shared":
        # 和屏幕共用同一条硬件 SPI: ESP32-C3/S3 只有一条通用 SPI 时用这个。
        # 引脚也跟着屏幕走(SCK/MOSI 共用, MISO 用 SD_PIN_MISO, CS 各自独立)。
        if isinstance(spi_tft, SoftSPI):
            print("SD bus: shared requested but tft is soft spi, using soft")
            spi_sd = SoftSPI(baudrate=400000, polarity=0, phase=0,
                             sck=Pin(SD_PIN_SCK), mosi=Pin(SD_PIN_MOSI),
                             miso=Pin(SD_PIN_MISO))
        else:
            spi_sd = spi_tft
            try:
                spi_sd.init(baudrate=400000, polarity=0, phase=0,
                            sck=Pin(TFT_PIN_SCK), mosi=Pin(TFT_PIN_MOSI),
                            miso=Pin(SD_PIN_MISO))
            except Exception as e:
                print("shared spi init failed:", repr(e))
            print("SD bus: shared with TFT SPI @400k (init)")
    elif SD_BUS == "hw":
        try:
            # 独立硬件 SPI(SPI2), 引脚照样走 GPIO 矩阵
            spi_sd = SPI(2, baudrate=400000, polarity=0, phase=0,
                         sck=Pin(SD_PIN_SCK), mosi=Pin(SD_PIN_MOSI),
                         miso=Pin(SD_PIN_MISO))
            print("SD bus: hardware SPI2 @400k (init)")
        except Exception as e:
            print("sd hw spi failed, fallback to soft:", repr(e))
            spi_sd = None
    if spi_sd is None:
        spi_sd = SoftSPI(baudrate=400000, polarity=0, phase=0,
                         sck=Pin(SD_PIN_SCK), mosi=Pin(SD_PIN_MOSI),
                         miso=Pin(SD_PIN_MISO))
        print("SD bus: soft SPI @400k (init)")
    cs_sd = Pin(SD_PIN_CS, Pin.OUT, value=1)
    try:
        sd = sdcard.SDCard(spi_sd, cs_sd)
    except Exception as e:
        _fatal(["SD CARD ERROR", "check card / wiring", repr(e)[:30]])
        return
    try:
        os.mount(os.VfsFat(sd), LIB_ROOT)
    except OSError:
        pass                              # 软复位后又跑了一次, 已经挂载过了
    # 注意: 这里不能用 os.listdir("/sd") 来验证挂载 —— 卡上只要有一个
    # 解不出来的名字(中文卷标等), listdir 就会抛 UnicodeError, 直接把程序打死。
    # os.stat("/sd") 不需要遍历目录, 只确认挂载点存在。
    try:
        os.stat(LIB_ROOT)
    except Exception as e:
        _fatal(["SD NOT MOUNTED", "check card / FAT32", repr(e)[:24]])
        return
    if SD_BUS == "shared":
        # 共用总线时不能用 SD_BAUD 单独提速(会改到屏幕的时钟), 统一用 TFT_BAUD
        try:
            spi_sd.init(baudrate=TFT_BAUD, polarity=0, phase=0,
                        sck=Pin(TFT_PIN_SCK), mosi=Pin(TFT_PIN_MOSI),
                        miso=Pin(SD_PIN_MISO))
            print("SD bus: shared, back to %d baud" % TFT_BAUD)
        except Exception as e:
            print("shared spi speed up failed:", repr(e))
    else:
        try:
            spi_sd.init(baudrate=SD_BAUD)     # 挂载成功后再提速
        except Exception as e:
            print("sd speed up failed:", repr(e))
    _ensure_dir(STATE_DIR)
    _migrate_old_state()
    t = _spd("sd mount + statedir", t)

    # ---------- 字库 (优先板内 flash, 其次 SD 卡) ----------
    asc_path = _pick_font("ASC16")
    hzk_path = _pick_font("HZK16")
    if SPEED_LOG:
        print("  [spd] ASC16 = %s, HZK16 = %s (板上比 SD 快很多)" % (asc_path, hzk_path))
    try:
        f = open(asc_path, 'rb')
        try:
            _asc = f.read()
        finally:
            f.close()
    except Exception as e:
        _fatal(["CANNOT OPEN ASC16", repr(e)[:30]])
        return
    if len(_asc) < 4096:                  # 不够 4096 就补空白字模, 不让它崩
        print("ASC16: only %d bytes, pad to 4096" % len(_asc))
        _asc = _asc + b'\x00' * (4096 - len(_asc))
    t = _spd("load ASC16", t)

    try:
        _hzk_size = os.stat(hzk_path)[6]
        _f_hzk = open(hzk_path, 'rb')
    except Exception as e:
        _fatal(["CANNOT OPEN HZK16", repr(e)[:30]])
        return
    if _hzk_size < 94 * 32:
        _fatal(["HZK16 TOO SMALL", "%d bytes" % _hzk_size])
        return
    _detect_hzk_layout()
    t = _spd("hzk open + layout probe", t)
    _sd_bench(hzk_path)
    t = _spd("sd bench", t)
    _preload_ui_glyphs()          # 界面文字的字模预先装进内存, 之后菜单/状态栏不再读 SD
    t = _spd("preload UI glyphs", t)

    # ---------- 按键 ----------
    pull = Pin.PULL_DOWN if KEYS_ACTIVE_HIGH else Pin.PULL_UP
    _keys = Keys((Pin(KEY_UP_PIN, Pin.IN, pull),
                  Pin(KEY_DOWN_PIN, Pin.IN, pull),
                  Pin(KEY_OK_PIN, Pin.IN, pull)), KEYS_ACTIVE_HIGH)

    # ---------- 书库 -> 阅读 -> 回书库 ----------
    if SPEED_LOG:
        print("  [spd] boot until library: %dms (total)" % time.ticks_diff(time.ticks_ms(), t_boot))
    last_dir = None
    last_name = None
    while True:
        target = library(last_dir, last_name)
        path = target[0]
        off = target[1]
        try:
            open_book(path)
        except Exception as e:
            print("open book failed:", path, repr(e))
            _lib_flash(GB_NOOPEN)
            continue
        if off is not None and off > 0:
            show_page(page_of_offset(off))
        else:
            show_page(0)
        read_loop()
        last_dir = _dir
        last_name = _basename(_path)


def read_loop():
    """阅读循环; 从菜单里选了"书库"就返回"""
    while True:
        _keys.repeat = (0, 0, 0)          # 阅读时不要连发(菜单里会打开连发)
        i = _keys.poll(None)
        if i == K_UP:
            prev_page()
        elif i == K_DOWN:
            next_page()
        else:
            if not open_menu():
                return


try:
    main()
except Exception as e:
    print("FATAL:", repr(e))
    try:
        _fatal(["RUNTIME ERROR", repr(e)[:34], "Ctrl-C in REPL"])
    except Exception:
        pass


# =====================================================================
#  排错
# ---------------------------------------------------------------------
#  1. 白屏 / 花屏 / 颜色乱: 先降速
#        TFT_BAUD = 1000000
#     还是不行就把 TFT_BUS 改成 "soft" (软件 SPI, 很慢但基本一定能亮)。
#
#  2. 提示 SD CARD ERROR / SD NOT MOUNTED
#        查接线 (SCK18 MOSI23 MISO27 CS22)、卡是否 FAT32、卡要上电前插好。
#        读卡不稳就把 SD_BAUD 改回 400000 或 100000。
#
#  3. 满屏乱码 / 方块 / 汉字位置全错
#        .txt 不是 GB2312 编码。用记事本"另存为"选 ANSI,
#        或在电脑上转:  iconv -f UTF-8 -t GB2312 in.txt > text.txt
#        开机 REPL 会打印 "HZK16: ... base=0x??" 和 "AA-zone ink=??":
#        正常应该是 base=0xA1 且 AA-zone ink=0。如果汉字整体画成了别的字,
#        把 HZK_FORCE_BASE 改成 0xB0 再试。
#
#  4. 报 HZK16 TOO SMALL
#        HZK16 至少要有 1 个区(3008 字节); 常见大小 282752/261696/267616/
#        262144/216576 都支持。ASC16 需要 4096 字节(不够会自动补空白)。
#        文件名大小写要一致。
#
#  5. 书库里看不到文件
#        只显示文件夹和 .txt; 以 . 开头的文件/目录不显示(比如 /sd/.dsidx)。
#        文件名里的中文不显示, 只显示数字/字母部分(01西游记.txt -> 01~)。
#
#  6. 打开一本书要等一会儿
#        第一次打开某个 .txt 要扫一遍建分页索引(屏幕中间显示"索引中 xx%"),
#        几百 KB 大约 2~5 秒; 之后会读 /sd/.dsidx/ 里的缓存, 秒开。
#        换了 txt 内容(大小或前 64 字节变了)会自动重建缓存。
#        想强制重建: 删掉 /sd/.dsidx 整个文件夹。
#
#  7. 按键没反应
#        3 个键都接 3V3 + 内部下拉(按下为高): 上=GPIO32 下=GPIO25 确认=GPIO33。
#        如果你接的是 GND 和 GPIO(按下变低), 把 KEYS_ACTIVE_HIGH 改成 False。
#        只接了确认键也能用: 确认打开菜单, 菜单里选"下一页/上一页"。
#
#  8. 想再快
#        TFT_BAUD 提到 20000000~40000000 (线短才稳);
#        SD_BAUD 提到 4000000; 翻页慢主要是 SD 读字库, 不是画屏。
# =====================================================================
