# -*- coding: utf-8 -*-
# =====================================================================
#  main.py —— 主程序: 书库 / 阅读 / 菜单 / 按键
#
#  文件分工(都要放在板子内部 flash 上):
#    cfg.py    配置: 接线/速度/排版/文案/菜单      <- 改东西基本改这个
#    disp.py   屏幕: ILI9341 驱动 + 字库 + 画字
#    main.py   这个: 书库浏览 / 正文分页 / 翻页 / 菜单 / 按键
#    sdcard.py SD 卡驱动(单独一份, MicroPython 不自带)
#
#  首次运行如果白屏/花屏/乱码, 看 cfg.py 里的接线和速度说明
# =====================================================================

import os
import gc
import time
import array

from machine import Pin, SPI, SoftSPI

from cfg import *
import disp
from disp import (text_width, draw_str, draw_gb, draw_asc, draw_hzk,
                  boot_msg, fatal, status_msg, draw_status, fill, fill_rect,
                  prefetch_glyphs, tft, TH_WB, TH_BW)

try:
    import sdcard            # SD 卡驱动: 必须和 main.py 一起放在板子内部 flash 上
except ImportError:          # 缺了就给个明确提示, 而不是甩一个 traceback
    sdcard = None

try:
    import fatdir            # 原始 FAT 目录解析: 固件读不了的中文名靠它兜底
except ImportError:
    fatdir = None

try:
    import settings          # 阅读设置 + 多书签(纯数据层)
except ImportError:
    settings = None

VER = 29          # 必须和 cfg.py / disp.py / fatdir.py / settings.py 一致


# =====================================================================
#  主题: 白天 = 白底黑字(像纸), 夜间 = 黑底白字(不刺眼)
#    _BG / _FG   背景色 / 前景色(画 rect、清屏时用)
#    _TH_NORM   普通文字主题(和背景同色系)
#    _TH_SEL    反色主题(高亮行、菜单选中态, 和普通相反)
# =====================================================================
_FG = BLACK
_BG = WHITE
_TH_NORM = TH_BW          # 黑字白底
_TH_SEL = TH_WB           # 白字黑底


def _apply_theme():
    """按 settings 里的 night 值切换配色。在 load_fonts 之后、
       第一次画屏之前调用; 用户改设置后要重画当前页也调它。

       night=0 白天: 白底黑字(_BG=白, _FG=黑), 像看纸
       night=1 夜间: 黑底白字(_BG=黑, _FG=白), 暗环境不刺眼"""
    global _FG, _BG, _TH_NORM, _TH_SEL
    night = False
    if settings is not None:
        try:
            night = settings.is_night()
        except Exception:
            night = False
    if night:
        _FG = WHITE          # 黑底上的字是白
        _BG = BLACK
        _TH_NORM = TH_WB     # 白字黑底
        _TH_SEL = TH_BW      # 反色高亮: 黑字白底
    else:
        _FG = BLACK          # 白底上的字是黑
        _BG = WHITE
        _TH_NORM = TH_BW     # 黑字白底
        _TH_SEL = TH_WB      # 反色高亮: 白字黑底
    # 状态栏/开机提示这些是 disp 自己画的, 也要同步通知它
    try:
        disp.set_theme(night)
    except Exception:
        pass


# ---------------------------------------------------------------------
#  行距: 行高 = CHAR_H + gap_px(), 一页行数跟着行高重算。
#  行间距 0 时和原来的紧凑排版完全一样(19 行)。
# ---------------------------------------------------------------------
def gap_px():
    if settings is None:
        return 0
    try:
        return settings.gap_px()
    except Exception:
        return 0


def lines_per_page():
    """一行占多少像素由行间距决定, 一页能放几行也要重算"""
    lh = CHAR_H + gap_px()
    if lh <= 0:
        lh = CHAR_H
    return (SCR_H if not SHOW_STATUS else SCR_H - CHAR_H) // lh


def _check_ver():
    """几份文件的版本必须一致。不一致时直接说清是哪一份旧了,
       免得出现"新 main.py + 旧 disp.py"跑一半才 AttributeError 的情况。"""
    want = getattr(cfg_mod(), "VER", None)
    bad = []
    mods = [("cfg", cfg_mod()), ("disp", disp)]
    if fatdir is not None:
        mods.append(("fatdir", fatdir))
    for nm, mod in mods:
        got = getattr(mod, "VER", None)
        if got != want:
            bad.append("%s.py VER=%s" % (nm, got))
    if VER != want:
        bad.append("main.py VER=%s" % VER)
    if not bad:
        return True
    msg = "need VER=%s, got: %s" % (want, ", ".join(bad))
    print("!! 文件版本不一致:", msg)
    print("!! 请把整个文件夹里的 cfg.py / disp.py / main.py 全部重新上传")
    fatal(["FILE VERSION MISMATCH", msg[:34], "re-upload cfg/disp/main"])
    return False


def cfg_mod():
    import cfg
    return cfg


# ---------------- 阅读/书库的状态 ----------------
_keys       = None
_f_text     = None
_text_size  = 0
_head_hash  = 0
_pages      = None
_cur        = 0
_saved_key  = None
_dir_cache  = {}     # 目录列表会话缓存: path -> (entries, cut, bad)
_names_cache = {}    # _names.txt 清单缓存: path -> {ascii名: 中文显示名(GB2312)}
_names_decoded = {}  # 全路径 -> 显示字节(从 FAT 原始目录项解码出来的中文名)
_sd = None           # 挂载后的 SD 卡对象(原始 FAT 解析要用它的 readblocks)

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


def _file_display(path):
    """当前正文文件的显示名(GB2312 字节)。

       优先级:
         1) 从 FAT 原始目录项解出来的名字(中文名, 卡上是 GBK 短名也能解)
         2) 同一目录的 _names.txt 清单
         3) 退回 _disp_name(只显示 ASCII, 中文折成 ~)"""
    if not path:
        return b"?"
    d = _names_decoded.get(path)
    if d is not None:
        return d
    parent = _parent(path)
    nm = _basename(path)
    if parent:
        got = _read_names(parent).get(nm)
        if got is not None:
            return got
        # 缓存里没有(比如直接从进度跳进这本书, 没经过书库): 现场解析一次这个目录
        if nm and fatdir is not None and _sd is not None:
            try:
                if fatdir.init(_sd):
                    for (shown, n2, isdir) in fatdir.list_dir(parent):
                        if isdir:
                            continue
                        full = _join(parent, n2)
                        _names_decoded[full] = _clip_bytes(shown, LIB_TEXT_W)
                    d = _names_decoded.get(path)
                    if d is not None:
                        return d
            except Exception:
                pass
    return _disp_name(nm)


def _book_label():
    """状态栏左侧的标签: 当前文件的显示名(中文名优先)。

       放不下时会自动省略, 不会挤掉右边的段号/页码/百分比。"""
    if not _path:
        return None
    lab = _file_display(_path)
    if not lab:
        return None
    return _clip_bytes(lab, 12 * ASCII_W)


# =====================================================================
#  ⑩ 正文分页 (同一份代码既用来建索引, 也用来画屏幕, 保证页边界一致)
# =====================================================================
def _walk_page(f, offset, draw):
    """从 f 的 offset 开始排一页 (行数 = TEXT_LINES)。
       draw=True 时顺带画到屏幕上。
       返回: 下一页的起始偏移; -1 表示后面没有内容了(到文件末尾)。

       ⚠ draw=True 时不再"每个字一次 SPI": 那样一页约 285 个字 = 285 次事务,
       实测 1176ms。这里改成先把整行攒成一串字符, 一行只 blit 一次
       (19 次事务), 一般能快到 200ms 以内。

       行距和配色都取自 settings(改设置后不用重启就生效)。"""
    f.seek(offset)
    buf = b''
    buf_abs = offset          # buf[0] 在文件里的绝对偏移
    eof = False
    i = 0
    x = 0
    line = 0
    row = bytearray()         # 当前行攒着的字符(GB2312/ASCII 混排)
    # 行高 = 字高 + 行间距; 行间距是 0 时就是原来的紧凑排版
    lh = CHAR_H + gap_px()
    th = _TH_NORM
    nlines = lines_per_page()

    def _flush(ln):
        # 把攒好的这一行整行画出去(一次 blit)
        # ⚠ MicroPython 的 bytearray 不支持 del b[:] (会让板子崩),
        #   必须用切片赋值来清空
        if draw and row:
            disp.draw_gb_row(0, ln * lh, bytes(row), th, SCR_W)
            row[:] = b''

    flush_row = _flush

    while True:
        if i >= len(buf):
            if eof:
                flush_row(line)
                return -1
            buf_abs += len(buf)
            try:
                buf = f.read(READ_CHUNK)
            except Exception as e:
                # 报出"具体读到文件哪个位置才失败", 不然只知道是第几页
                print("!! 读正文失败: %s 偏移 %d: %r" % (_basename(_path), buf_abs, e))
                raise
            if not buf:
                eof = True
                continue
            i = 0

        b = buf[i]

        if b == 0x0A:                             # 换行
            if line == 0 and x == 0:              # 页首的空行直接吃掉, 别浪费第一行
                i += 1
                continue
            if line + 1 >= nlines:            # 已经是本页最后一行
                flush_row(line)
                return buf_abs + i + 1            # 这页到此为止(把换行吃掉)
            flush_row(line)
            line += 1
            x = 0
            i += 1
            continue

        if b < 0x20:                              # \r 等控制字符: 忽略
            i += 1
            continue

        if b < 0x80:                              # 半角 ASCII
            if x + ASCII_W > SCR_W:
                if line + 1 >= nlines:
                    flush_row(line)
                    return buf_abs + i
                flush_row(line)
                line += 1
                x = 0
            if draw:
                row.append(b)
            x += ASCII_W
            i += 1
            continue

        # ---- 双字节汉字 (GB2312) ----
        if i + 1 >= len(buf):
            if eof:
                flush_row(line)
                return -1                         # 文件最后剩半个汉字, 丢掉
            more = f.read(READ_CHUNK)
            if not more:
                eof = True
                flush_row(line)
                return -1
            buf_abs += i
            buf = buf[i:] + more
            i = 0
            continue

        b2 = buf[i + 1]
        if 0xA1 <= b <= 0xF7 and 0xA1 <= b2 <= 0xFE:
            if x + CJK_W > SCR_W:
                if line + 1 >= nlines:
                    flush_row(line)
                    return buf_abs + i
                flush_row(line)
                line += 1
                x = 0
            if draw:
                row.append(b)
                row.append(b2)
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
    boot_msg(GB_INDEX, " 0%")
    while len(pages) < MAX_PAGES:
        nxt = _walk_page(f, off, False)
        if nxt <= off:
            break
        pages.append(nxt)
        off = nxt
        if (len(pages) & 63) == 0:
            boot_msg(GB_INDEX, " %d%%" % (off * 100 // size))
    return pages


def _sig32(data, salt=0):
    """FNV-1a 校验和, 用来判断"这个文件有没有被换过"。

       ⚠ salt 不是装饰: 分页偏移还取决于行距(每页行数不同),
         同一本书换了行距之后旧索引必须作废, 否则会跳到错的位置。
         把行距当盐拌进校验和, 行距一变校验和对不上, 缓存自动重建。"""
    h = 2166136261
    for b in data:
        h = ((h ^ b) * 16777619) & 0xFFFFFFFF
    for b in b"|gap=%d" % salt:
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
    """文件名转成"能显示的样子", 去掉 .txt 后缀, 返回 GB2312 字节(bytes)。

       板上有 U2G.BIN 对照表时: 中文名也能正常显示
           '第1章 出生.txt'  -> b'\\xb5\\xda1\\xd5\\xc2 \\xb3\\xf6\\xc9\\xfa'
       没有对照表时: 退回老行为, 只留 ASCII, 连续的非 ASCII 折成一个 '~'
           '01西游记.txt'    -> b'01~'"""
    if name.lower().endswith('.txt'):
        name = name[:-4]
    out = bytearray()
    if disp.u2g_ready():
        for ch in name:
            o = ord(ch)
            if o < 0x80:
                if o >= 32:
                    out.append(o)
                continue
            g = disp.u2g(o)
            if g is not None:
                out.append(g[0])
                out.append(g[1])
            elif not out or out[-1] != 0x7E:
                out.append(0x7E)              # 对照表里没有的字, 折成 '~'
        if len(out) == 0:
            out.append(0x7E)
        return bytes(out)
    # ---- 没有对照表: 原来的 ASCII-only 行为 ----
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


def _names_needed(entries):
    """判断是否需要补一份原始 FAT 解析出来的显示名。

       只有"名字是 GBK 字节被硬当成 Unicode 读出来"这种情况才需要:
       特征字符落在 0x80~0xFF(等于把原始字节一个字节当成了一个字符),
       或者已经被折成了 ~。正常的中文名(码位远大于 0xFF)不用管。
       纯 ASCII 目录直接跳过, 不浪费时间。"""
    for nm, isdir in entries:
        if nm[:1] == '~':
            return True
        for ch in nm:
            o = ord(ch)
            if 0x7E < o <= 0xFF:
                return True
    return False


def _raw_fill_names(path, entries, skip):
    """只补显示名, 不动条目列表(条目顺序/类型以固件列的为准)。

       用在: 固件能列目录, 但名字里的 GBK 字节被解成了怪字符, 需要 fatdir
       重新解一遍真正的中文名。

       ⚠ key 的匹配是关键: fatdir 给的短名是 latin-1 存的, 而 entries 里的
       名字是固件给的, 两者可能不同。所以这里"按位置对齐": 同一目录下
       fatdir 和固件列出的顺序一致, 直接用 entries[i] 的名字当 key。"""
    if fatdir is None or _sd is None:
        return
    try:
        if not fatdir.init(_sd):
            return
        raw = fatdir.list_dir(path)
    except Exception:
        return
    if not raw or not entries:
        return
    # 按"名字归一化后相等"配对: 把 fatdir 的 latin-1 短名和固件名字都还原成
    # 原始字节再比, 这样同一个文件一定能配上
    table = {}
    for (shown, nm, isdir) in raw:
        table[_norm_name(nm)] = shown
    for nm, isdir in entries:
        shown = table.get(_norm_name(nm))
        if shown is None:
            continue
        full = _join(path, nm)
        if len(_names_decoded) >= 512:
            _names_decoded.clear()
        _names_decoded[full] = _clip_bytes(shown, LIB_TEXT_W)


def _norm_name(name):
    """把"可能是 latin-1 存的短名"和"固件给的正常名字"归一成同一个 key。

       fatdir: 每个字节 -> 一个字符(0x80..0xFF)
       固件:   要么正常 Unicode, 要么解出来的怪字符
       统统按"取每个字符低 8 位"再转成 bytes 当 key, 两边就能对上。"""
    out = bytearray()
    for ch in name:
        out.append(ord(ch) & 0xFF)
    return bytes(out)


def _raw_listdir_into(path, out, skip):
    """兜底列目录: 绕开固件, 自己读 FAT 目录项(fatdir.py)。

       用途: 卡上有些名字是 GBK 字节存的, 固件的 ilistdir 一碰到就抛 UnicodeError,
       整个目录都列不出来。这里自己读扇区、自己解码名字:
         * GBK 字节能直接当 GB2312 用(和 HZK16 同源, 能显示)
         * 真 UTF-16 名字用 U2G 表转
         * 打开文件用 8.3 短名(纯 ASCII), 固件一定认
       返回 True 表示读到了东西。"""
    if fatdir is None or _sd is None:
        return False
    try:
        if not fatdir.init(_sd):
            return False
        entries = fatdir.list_dir(path)
    except Exception as e:
        print("  (原始 FAT 解析失败: %r)" % (e,))
        return False
    if not entries:
        return False
    n = 0
    for (shown, nm, isdir) in entries:
        low = nm.lower()
        if nm[:1] == '.' or low in skip:
            continue
        if (not isdir) and not low.endswith('.txt'):
            continue
        out.append((nm, isdir))
        full = _join(path, nm)
        if len(_names_decoded) >= 512:
            _names_decoded.clear()
        _names_decoded[full] = _clip_bytes(shown, LIB_TEXT_W)
        n += 1
        if n >= MAX_DIR_ENTRIES:
            break
    print("  -> 原始 FAT 解析成功: %d 条显示名已解出(目录共 %d 条, 文件名用短名打开)"
          % (n, len(entries)))
    return True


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
    skip = ("resume.txt", "book.txt", "_names.txt")   # _names.txt 是清单, 不是书
    if SPEED_LOG:
        t0 = time.ticks_ms()
        n_raw = 0
    if hasattr(os, "ilistdir"):
        try:
            for ent in os.ilistdir(path):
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
            # 固件中途失败: 它已经吐出来的那几条是"半份"结果, 而且往往正是
            # 卡在中文名之前。直接全丢掉, 改由 fatdir 从头完整列一遍,
            # 否则会出现"有的条目重复、中文文件夹不见"这种诡异现象。
            print("listdir %s: 固件读不了这里面的名字 (%r) -> 改为原始 FAT 解析" % (path, e))
            if n_raw:
                print("  (固件只读到 %d 条就断了, 已丢弃)" % n_raw)
            out = []
            if _raw_listdir_into(path, out, skip):
                bad = False
            else:
                bad = True
                print("  -> 原始解析也没成功; 建议用电脑把这些名字改成英文")
        # 不管上面成没成功, 都补一份"原始 FAT 解出来的中文名":
        # 固件能列出目录、但名字里带 GBK 字节时, 显示名还是需要它
        if _names_needed(out):
            _raw_fill_names(path, out, skip)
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
            isdir = (os.stat(_fs(full))[0] & 0x4000) != 0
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
    except Exception:
        pass                       # 没有旧进度文件是很正常的情况, 不用打印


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


def _fs(path):
    """把"内部路径"换成真正能传 open()/os.stat() 的形式。

       背景: 有些卡上的文件名是 GBK 字节存的, 固件的 ilistdir 解不出来, 于是
       fatdir.py 自己读目录项, 把短名按 latin-1 存成 str(每个字节 -> 一个字符)。
       这种字符串直接拿去 open() 会被按 UTF-8 编码, 字节数翻倍 -> 打不开。
       这里检测出"全是 <= 0xFF 的字符且含高位字节"的情况, 手工还原成 bytes。

       正常的中文名(LFN 解出来的真 Unicode)照原样返回 str。"""
    if isinstance(path, bytes):
        return path
    high = False
    for ch in path:
        o = ord(ch)
        if o > 0xFF:
            return path                  # 真 Unicode(中文名), 原样用 str
        if o > 0x7F:
            high = True
    if not high:
        return path                      # 纯 ASCII, 不用变
    out = bytearray()
    for ch in path:
        out.append(ord(ch) & 0xFF)
    return bytes(out)


def _open_file(path):
    """打开一个 txt 并准备好它的分页索引(不负责画正文)。
       注意: 全部准备好之后才提交到全局状态, 中途失败不会破坏当前正在读的书。"""
    global _path, _f_text, _text_size, _head_hash, _pages
    fsp = _fs(path)
    nf = open(fsp, 'rb')
    size = os.stat(fsp)[6]
    if size <= 0:
        nf.close()
        raise ValueError("empty file")
    nf.seek(0)
    sig = nf.read(64)
    if len(sig) < 64:
        sig = sig + b'\x00' * (64 - len(sig))
    if SPEED_LOG:
        t0 = time.ticks_ms()
    h = _sig32(sig, gap_px())         # 行距也是分页结果的一部分, 拌进校验和
    cfile = _cache_file(path)
    pages = _load_index(cfile, size, h)
    hit = pages is not None
    if pages is None:
        disp.tft().fill(_BG)
        pages = _build_index(nf, size)
        slow = _sd_write_slow()          # 写索引缓存也是写卡, 降速更稳
        try:
            _save_index(cfile, pages, size, h)
        except Exception as e:
            print("!! 索引缓存写入失败(下次再重建, 不影响阅读):", repr(e))
        finally:
            if slow:
                _sd_write_restore()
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
    try:
        prefetch_glyphs(_f_text, _pages[idx], 1600)  # 先把这页字模预取(字库在内存时自动跳过)
    except Exception as e:
        print("  !! 预取字模失败(继续画):", repr(e))
    if SPEED_LOG:
        t1 = time.ticks_ms()
    try:
        disp.tft().fill(_BG)
        _walk_page(_f_text, _pages[idx], True)
    except Exception as e:
        print("!! 画这一页失败:", repr(e))
        print("   页码 %d, 偏移 %d" % (idx + 1, _pages[idx]))
        # 共用总线跑太快时偶发的 EIO: 自动把时钟降一档再试一次
        if _relax_bus():
            try:
                disp.tft().fill(_BG)
                _walk_page(_f_text, _pages[idx], True)
                _draw_status_cur(idx)
                print("   (降速后这一页画成功了)")
                return
            except Exception as e2:
                print("   降速后仍然失败:", repr(e2))
        try:
            toast(GB_FAIL)
        except Exception:
            pass
        return
    _draw_status_cur(idx)
    if SPEED_LOG:
        print("  [spd] page %d: prefetch %dms + draw %dms" % (
            idx + 1, time.ticks_diff(t1, t0), time.ticks_diff(time.ticks_ms(), t1)))

    key = (_path, _pages[idx])
    if key != _saved_key:
        _saved_key = key
        _save_progress(_path, _pages[idx])       # 写 SD 失败也不影响继续读
    gc.collect()


def _goto_part(step, at_last):
    """跳到下(step=1)/上(step=-1)一段。CROSS_FOLDER 打开时, 本文件夹读完了
       会接着去下一个/上一个"有 txt 的兄弟文件夹", 像一整本书那样连下去。"""
    global _dir, _files, _fidx
    t = _part_target(step, at_last)
    if t is None:
        toast(GB_END if step > 0 else GB_TOP)
        return
    path, nd, nfiles, nidx = t
    try:
        _open_file(path)
    except Exception as e:
        print("open part failed:", repr(e))
        toast(GB_NOOPEN)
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
        toast(GB_END if step > 0 else GB_TOP)
        return
    show_page(target)


def save_bookmark():
    """在当前位置加一个书签(写 SD, 降速 + 失败只提示)。
       多书签: 同一个位置重复添加会被忽略。"""
    slow = _sd_write_slow()
    try:
        off = _pages[_cur] if _pages else 0
        note = "%d/%d" % (_cur + 1, len(_pages) if _pages else 1)
        ok = settings.add_mark(_path, off, note)
        if not ok:
            ok = True                    # 这个位置已经有书签了, 也算成功
    except Exception as e:
        print("!! 存书签失败:", repr(e))
        ok = False
    finally:
        if slow:
            _sd_write_restore()
    toast(GB_SAVED if ok else GB_FAIL)


def goto_bookmark():
    """跳到"上次存的那个"书签(菜单里第一个书签操作, 保留老习惯);
       完整的书签列表在 bookmarks_screen()。"""
    marks = settings.marks_for(_path)
    if not marks:
        marks = settings.load_marks()
    if not marks:
        toast(GB_NOBOOK)
        return
    path, off = marks[0][0], marks[0][1]
    try:
        if path != _path:
            open_book(path)
        show_page(page_of_offset(off))
    except Exception as e:
        print("bookmark open failed:", repr(e))
        toast(GB_NOOPEN)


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
            # 这一行也要显示中文名(和文件列表里一致), 不能用 _disp_name
            label = GB_CONT + b" " + _file_display(rt[0])
            items.append((_clip_bytes(label, LIB_TEXT_W), K_CONT, rt[0]))
    else:
        items.append((b"..", K_PARENT, None))
    entries, cut, bad = _list_dir(path)
    # 注意: 这里只存名字, 不预先算"显示用字节串"。
    # 一个文件夹几百个文件时, 只有 19 行会显示在屏上, 全算一遍纯属浪费。
    names = _read_names(path)          # 有 _names.txt 时: 文件名 -> 中文显示名(GB2312)
    for nm, isdir in entries:
        d = names.get(nm)
        if d is not None and isdir:
            d = d + b"/"
        items.append((d, K_DIR if isdir else K_FILE, nm))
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


def _read_names(folder):
    """读该文件夹里的 _names.txt 清单, 返回 {asii名: 中文显示名(GB2312 字节)}。

       文件格式(GB2312 编码, 每行一条):
           001=第1章 出生
           002=第2章 相遇
           001-020=前二十章
       为什么需要它: MicroPython 的 FAT 驱动不支持中文文件名(os.ilistdir 会抛
       UnicodeError, 整个目录都列不出来), 所以卡上的文件名必须是 ASCII;
       中文显示名就靠这份清单。工具: tools/rename_ascii.ps1 -Manifest -Apply"""
    hit = _names_cache.get(folder)
    if hit is not None:
        return hit
    out = {}
    try:
        f = open(folder + "/_names.txt", 'rb')
        try:
            data = f.read()
        finally:
            f.close()
        for line in data.split(b'\n'):
            line = line.strip()               # 去掉行尾 \r 和空白
            if not line:
                continue
            i = line.find(b'=')
            if i <= 0:
                continue
            key = line[:i].strip().decode()
            val = line[i + 1:].strip()
            if key and val:
                out[key] = _clip_bytes(val, LIB_TEXT_W)
    except Exception:
        pass
    if len(_names_cache) >= 8:
        _names_cache.clear()
    _names_cache[folder] = out
    return out


def _dir_display(path):
    """目录的显示名: 原始 FAT 解出来的 > 父目录 _names.txt > _disp_name"""
    if not path or path == LIB_ROOT:
        return None
    d = _names_decoded.get(path)
    if d is not None:
        return d
    parent = _parent(path)
    nm = _basename(path)
    if parent:
        d = _read_names(parent).get(nm)
        if d is not None:
            return d
    return _disp_name(nm)


def _item_disp(k):
    """取第 k 项的显示字节串(按需算, 只有要画的那几行才算)"""
    label, kind, nm = _lib_items[k]
    if label is not None:
        return label
    # 1) 原始 FAT 解析出来的中文名  2) _names.txt 清单  3) 按文件名生成
    d = _names_decoded.get(_join(_lib_path, nm))
    if d is None:
        d = _read_names(_lib_path).get(nm)
    if d is not None:
        return d + b"/" if kind == K_DIR else d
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
        disp.tft().fill_rect(x, y0, 3, h, _BG)
        return
    disp.tft().fill_rect(x, y0, 3, h, GRAY)
    th = h * LIB_ROWS // n
    if th < 8:
        th = 8
    span = n - LIB_ROWS
    if span < 1:
        span = 1
    ty = y0 + (h - th) * _lib_top // span
    disp.tft().fill_rect(x, ty, 3, th, _FG)


def _lib_header():
    """只重画标题行(左上目录名 + 右上 位置/总数 + 分隔线)"""
    tft = disp.tft()
    tft.fill_rect(0, 0, SCR_W, CHAR_H - 1, _BG)
    if _lib_path == LIB_ROOT:
        head = b"SD"
    else:
        head = _dir_display(_lib_path)
    draw_gb(4, 0, head, _TH_NORM)
    pos = "%d/%d" % (_lib_sel + 1, len(_lib_items))
    draw_str(SCR_W - ASCII_W * len(pos), 0, pos, _TH_NORM)
    tft.fill_rect(0, CHAR_H - 1, SCR_W, 1, GRAY)


def _lib_row_y(k):
    return CHAR_H + (k - _lib_top) * CHAR_H


def _draw_lib_row(k):
    """只重画列表里的一行(背景 + 文字)。

       优化要点: 用 disp.draw_gb_row() 把整行像素拼好后一次 blit 发出去,
       不再"先 fill_rect 再逐字画"。逐字画一行是 12 次 SPI 事务 + 12 次
       字模查表; 整行一次就只有 1 次事务, 19 行下来省掉几百次事务。
       宽度用 SCR_W-3, 右边留给滚动条的那一条也顺带刷掉, 免得残留 1px。"""
    y = _lib_row_y(k)
    if y < CHAR_H or (y + CHAR_H) > SCR_H:
        return
    if k >= len(_lib_items):
        return
    label = _item_disp(k)             # 显示串按需生成(只算看得见的行)
    # 左边留 6px 内边距; 宽度取 228(6+228=234 <= 237, 不压滚动条)
    # 注: draw_gb_row 会把宽度补齐到 8 的倍数, 228 正好是 8 的倍数就不用补
    tft = disp.tft()
    if k == _lib_sel:
        tft.fill_rect(0, y, 6, CHAR_H, _FG)
        disp.draw_gb_row(6, y, label, _TH_SEL, 228)
    else:
        tft.fill_rect(0, y, 6, CHAR_H, _BG)
        disp.draw_gb_row(6, y, label, _TH_NORM, 228)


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
        disp.tft().fill_rect(0, clear_y, SCR_W, SCR_H - clear_y, _BG)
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
    disp.tft().fill_rect(0, 0, SCR_W, CHAR_H, _BG)
    draw_gb((SCR_W - text_width(msg)) >> 1, 0, msg, _TH_NORM)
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
            label, kind, nm = _lib_items[_lib_sel]      # 注意别用 disp 当变量名(会挡住 disp 模块)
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
def _menu_item_y(k):
    return MENU_Y0 + 6 + CHAR_H + k * CHAR_H


def draw_menu(sel):
    """整块菜单(打开菜单时画一次)"""
    tft = disp.tft()
    boxw = SCR_W - 2 * MENU_X0
    tft.fill_rect(MENU_X0, MENU_Y0, boxw, MENU_H, _FG)

    total = len(_pages)
    parts = len(_files) if _files else 1
    pct = 100 if total <= 1 else (_cur * 100 // (total - 1))
    title = "%d/%d %d/%d %d%%" % (_fidx + 1, parts, _cur + 1, total, pct)
    tx = MENU_X0 + 10
    lab = _book_label()
    if lab is not None and text_width(lab) + ASCII_W * len(title) + 28 <= boxw - 20:
        tx = draw_gb(tx, MENU_Y0 + 6, lab, _TH_SEL) + ASCII_W
    draw_str(tx, MENU_Y0 + 6, title, _TH_SEL)

    for k in range(len(MENU)):
        _draw_menu_item(k, k == sel)


def _draw_menu_item(k, on):
    """只重画菜单里的一行 —— 上下移动时只动两行, 不用整屏重画"""
    tft = disp.tft()
    boxw = SCR_W - 2 * MENU_X0
    y = _menu_item_y(k)
    if on:
        tft.fill_rect(MENU_X0 + 4, y, boxw - 8, CHAR_H, _BG)
        draw_gb(MENU_X0 + 18, y, MENU[k][0], _TH_NORM)
    else:
        tft.fill_rect(MENU_X0 + 4, y, boxw - 8, CHAR_H, _FG)
        draw_gb(MENU_X0 + 18, y, MENU[k][0], _TH_SEL)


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
    elif cmd == CMD_SETTINGS:
        show_page(_cur)
        settings_screen()
    elif cmd == CMD_BOOKMARKS:
        show_page(_cur)
        bookmarks_screen()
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
#  ⑱-b 设置界面
#
#  布局(黑底):
#      ┌─────────────────────────┐
#      │ 设置               1/3  │  标题行
#      ├─────────────────────────┤
#      │ > 行间距          1.3x  │  选中(反色)
#      │   夜间模式         关    │
#      │   按键反转         关    │
#      ├─────────────────────────┤
#      │ 上下=选  OK=改  长按=存 │  提示行
#      └─────────────────────────┘
#
#  操作: 上下选项目; OK 直接把这一项轮转到下一个值(立即生效并保存);
#        再按 OK 继续轮转; 等 8 秒没操作自动关闭。
# =====================================================================
SET_ROW0 = CHAR_H            # 列表第一行的 y
SET_LABEL_X = 8              # 名称左边距
SET_VALUE_R = SCR_W - 8      # 值右对齐的右边距


def _set_row_y(k):
    return SET_ROW0 + k * CHAR_H


def _draw_set_row(k, sel):
    """重画设置列表里的第 k 行"""
    tft = disp.tft()
    key, label, _choices, _dflt = SETTINGS[k]
    y = _set_row_y(k)
    tft.fill_rect(0, y, SCR_W, CHAR_H, _BG)
    if k == sel:
        tft.fill_rect(0, y, SCR_W, CHAR_H, _FG)
        th = _TH_SEL
        draw_str(6, y, ">", th)
    else:
        th = _TH_NORM
    x = draw_gb(SET_LABEL_X + ASCII_W, y, label, th)
    val = settings.label_of(key)
    vx = SET_VALUE_R - text_width(val)
    if vx > x + 4:
        draw_gb(vx, y, val, th)


def _settings_header():
    tft = disp.tft()
    tft.fill_rect(0, 0, SCR_W, CHAR_H - 1, _BG)
    draw_gb(4, 0, GB_SETTINGS, _TH_NORM)
    pos = "%d/%d" % (0, len(SETTINGS))
    draw_str(SCR_W - ASCII_W * len(pos) - 4, 0, pos, _TH_NORM)
    tft.fill_rect(0, CHAR_H - 1, SCR_W, 1, GRAY)


def _settings_footer():
    tft = disp.tft()
    y = SCR_H - CHAR_H
    tft.fill_rect(0, y, SCR_W, CHAR_H, _BG)
    draw_gb(4, y, GB_SET_HINT, _TH_NORM)


def settings_screen():
    """设置界面。改完自动存盘并立即应用(不必重启)。"""
    if settings is None:
        toast(GB_FAIL)
        return
    sel = 0
    _settings_header()
    for k in range(len(SETTINGS)):
        _draw_set_row(k, sel)
    _settings_footer()
    _keys.repeat = (KEY_REPEAT_MS, KEY_REPEAT_MS, 0)
    idle = time.ticks_ms()
    changed = False
    relayout = False          # 改过行距 -> 退出时要重建分页
    while True:
        i = _keys.poll(100)
        if i is None:
            if time.ticks_diff(time.ticks_ms(), idle) >= MENU_IDLE_MS:
                break
            continue
        idle = time.ticks_ms()
        if i == K_UP:
            old = sel
            sel = (sel - 1) % len(SETTINGS)
            _draw_set_row(old, sel)
            _draw_set_row(sel, sel)
        elif i == K_DOWN:
            old = sel
            sel = (sel + 1) % len(SETTINGS)
            _draw_set_row(old, sel)
            _draw_set_row(sel, sel)
        else:
            # OK: 把这一项轮转到下一个值, 立刻生效
            key = SETTINGS[sel][0]
            settings.cycle(key)
            _draw_set_row(sel, sel)
            changed = True
            _apply_theme()
            _keys.swap = settings.is_key_swapped()
            if key == "gap":
                # 行间距改了, 分页偏移全失效。但这里先不重建 ——
                # 重建要清屏+扫全本, 会把设置界面打断。记下来, 退出时再重开。
                relayout = True
    # 退出: 存盘
    if changed:
        slow = _sd_write_slow()
        try:
            settings.save_settings()
        finally:
            if slow:
                _sd_write_restore()
    if relayout:
        _reopen_for_layout()
    show_page(_cur)


def _reopen_for_layout():
    """行间距变了, 一页能放的行数也变了, 原来的分页偏移全不能用。
       这里重新打开当前书(会重建索引), 并尽量停在原来那段文字附近。"""
    global _cur
    if not _path:
        return
    old_off = _pages[_cur] if _pages and _cur < len(_pages) else 0
    try:
        _open_file(_path)
    except Exception as e:
        print("reopen failed:", repr(e))
        return
    _cur = page_of_offset(old_off)


# =====================================================================
#  ⑱-c 书签列表
#
#      ┌─────────────────────────┐
#      │ 书签列表           2/5  │
#      ├─────────────────────────┤
#      │ > 第5页     11-27 20:41 │  选中(反色), 上下选
#      │   第12页    11-27 21:00 │
#      │   ...                   │
#      ├─────────────────────────┤
#      │ 长按OK=删 连点两下=跳转 │
#      └─────────────────────────┘
#
#  操作: 上下选; 连点两下 OK = 跳到那条书签; 长按 OK(>700ms) = 删掉。
#        没有书签时显示"无书签", 按 OK 关闭。
# =====================================================================
BM_ROW0 = CHAR_H
BM_MAX_ROWS = (SCR_H - CHAR_H * 2) // CHAR_H      # 底部留一行提示
BM_LONG_PRESS_MS = 700                           # 长按判定


def _bm_rows():
    return BM_MAX_ROWS if BM_MAX_ROWS > 0 else 1


def _bm_line(m):
    """把一条书签画成一行文字: 备注(左) + 时间(右)

       时间戳的年份还是 2000 说明板子的 RTC 从来没校准过(没联网/没电池),
       这种"时间"没有意义, 干脆不显示, 把整行宽度留给备注。"""
    note = m[2] if m[2] else _basename(m[0])
    when = m[3]
    if not when or when.startswith("2000-"):
        return note, ""
    # 时间只留 "MM-DD HH:MM" 省地方
    if len(when) >= 16:
        when = when[5:16]
    return note, when


def _draw_bm_row(k, sel, marks):
    """重画书签列表第 k 行"""
    tft = disp.tft()
    y = BM_ROW0 + k * CHAR_H
    tft.fill_rect(0, y, SCR_W, CHAR_H, _BG)
    if k >= len(marks):
        return
    note, when = _bm_line(marks[k])
    if k == sel:
        tft.fill_rect(0, y, SCR_W, CHAR_H, _FG)
        th = _TH_SEL
        draw_str(6, y, ">", th)
    else:
        th = _TH_NORM
    # 右边先算好时间宽度, 备注超了就裁
    twn = text_width(when) if when else 0
    maxnote = SCR_W - SET_LABEL_X - ASCII_W - twn - 6
    x = SET_LABEL_X + ASCII_W
    end = draw_gb(x, y, note, th)
    if twn and (SCR_W - 4 - twn) > end + 4:
        draw_gb(SCR_W - 4 - twn, y, when, th)


def _bm_header(total, sel):
    tft = disp.tft()
    tft.fill_rect(0, 0, SCR_W, CHAR_H - 1, _BG)
    draw_gb(4, 0, GB_BOOKMARKS, _TH_NORM)
    pos = "%d/%d" % (sel + 1, total)
    draw_str(SCR_W - ASCII_W * len(pos) - 4, 0, pos, _TH_NORM)
    tft.fill_rect(0, CHAR_H - 1, SCR_W, 1, GRAY)


def _bm_footer(txt, txt2=None):
    tft = disp.tft()
    y = SCR_H - CHAR_H
    tft.fill_rect(0, y, SCR_W, CHAR_H, _BG)
    if txt2 is None:
        draw_gb(4, y, txt, _TH_NORM)
        return
    # 两段提示左右分开画
    x = 4 + draw_gb(4, y, txt, _TH_NORM) + 16
    if x + text_width(txt2) <= SCR_W - 4:
        draw_gb(x, y, txt2, _TH_NORM)


def bookmarks_screen():
    """书签列表。连点两下 OK = 跳转, 长按 OK = 删除。"""
    if settings is None:
        toast(GB_FAIL)
        return
    marks = settings.load_marks(True)
    total = len(marks)
    if total == 0:
        # 没有书签: 提示一下, 按任意键返回
        disp.tft().fill(_BG)
        _bm_header(0, 0)
        draw_gb(8, BM_ROW0, GB_NOBOOK2, _TH_NORM)
        _bm_footer(GB_BM_HINT0)
        _keys.repeat = (0, 0, 0)
        t_end = time.ticks_ms()
        while time.ticks_diff(time.ticks_ms(), t_end) < MENU_IDLE_MS:
            if _keys.poll(100) is not None:
                break
        show_page(_cur)
        return

    sel = 0
    repaint = True
    _keys.repeat = (KEY_REPEAT_MS, KEY_REPEAT_MS, 0)
    idle = time.ticks_ms()
    while True:
        if repaint:
            disp.tft().fill(_BG)
            _bm_header(total, sel)
            for k in range(min(total, _bm_rows())):
                _draw_bm_row(k, sel, marks)
            _bm_footer(GB_BM_HINT, GB_BM_HINT2)
            repaint = False
        i = _keys.poll(100)
        if i is None:
            if time.ticks_diff(time.ticks_ms(), idle) >= MENU_IDLE_MS:
                break
            continue
        idle = time.ticks_ms()
        if i == K_UP:
            old = sel
            sel = (sel - 1) % total
            _draw_bm_row(old, sel, marks)
            _draw_bm_row(sel, sel, marks)
            _bm_header(total, sel)
        elif i == K_DOWN:
            old = sel
            sel = (sel + 1) % total
            _draw_bm_row(old, sel, marks)
            _draw_bm_row(sel, sel, marks)
            _bm_header(total, sel)
        else:
            # OK: 等一小会儿看是"连点两下"还是"长按"
            held = _hold_ok()
            if held == "long":
                slow = _sd_write_slow()
                try:
                    ok = settings.del_mark(sel)
                finally:
                    if slow:
                        _sd_write_restore()
                if ok:
                    marks = settings.load_marks(True)
                    total = len(marks)
                    if total == 0:
                        break
                    if sel >= total:
                        sel = total - 1
                    repaint = True
                    _flash(GB_DELETED)
            else:
                # 短按: 跳过去
                m = marks[sel]
                try:
                    if m[0] != _path:
                        open_book(m[0])
                    show_page(page_of_offset(m[1]))
                except Exception as e:
                    print("goto bookmark failed:", repr(e))
                    toast(GB_NOOPEN)
                return
    show_page(_cur)


def _hold_ok():
    """OK 已经按下; 判断是长按(返回 'long')还是短按(返回 'short')。
       长按时顺便把按住期间的上/下键忽略掉, 免得误触。"""
    t0 = time.ticks_ms()
    while True:
        v = _keys.pins[K_OK].value()
        down = (v == 1) if _keys.ah else (v == 0)
        if not down:
            ms = time.ticks_diff(time.ticks_ms(), t0)
            return "long" if ms >= BM_LONG_PRESS_MS else "short"
        if time.ticks_diff(time.ticks_ms(), t0) >= BM_LONG_PRESS_MS:
            return "long"
        time.sleep_ms(10)


def _flash(txt):
    """在底部提示行闪一下文字(不打断界面循环)"""
    _bm_footer(txt)
    time.sleep_ms(400)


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
        self.swap = False          # 上下键对调(设置里可改, 见 sync_keys())

    def _p(self, i):
        v = self.pins[i].value()
        return (v == 1) if self.ah else (v == 0)

    def _ret(self, i):
        """把物理按键下标换成"逻辑"下标。
           设置里开了「按键反转」时, 上下键对调(OK 不动)。
           做在这一层的好处: 菜单/书库/翻页全都不用各自判断。"""
        if self.swap and (i == K_UP or i == K_DOWN):
            return K_DOWN if i == K_UP else K_UP
        return i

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
                            return self._ret(i)
                    elif self.repeat[i] and time.ticks_diff(time.ticks_ms(), self.t_rep[i]) >= 0:
                        self.t_rep[i] = time.ticks_ms() + self.rate
                        return self._ret(i)
                elif self.down[i]:
                    time.sleep_ms(6)                      # 松开消抖
                    if not self._p(i):
                        self.down[i] = False
            if timeout_ms is not None and time.ticks_diff(time.ticks_ms(), t0) >= timeout_ms:
                return None
            time.sleep_ms(6)


def _spd(label, t0):
    """打一行阶段耗时, 返回新的计时起点(SPEED_LOG 关着时几乎零开销)"""
    if SPEED_LOG:
        now = time.ticks_ms()
        print("  [spd] %s: %dms" % (label, time.ticks_diff(now, t0)))
        return now
    return t0


def _draw_status_cur(idx=None):
    """重画状态栏(参数从当前阅读状态里取)"""
    if idx is None:
        idx = _cur
    draw_status(idx, len(_pages) if _pages else 0,
                len(_files) if _files else 1, _fidx, _book_label())


def toast(msg, ms=TOAST_MS):
    """状态栏显示一句提示, 到时间后恢复读数"""
    status_msg(msg, ms)
    _draw_status_cur()


def _make_sd_bus(spi_tft):
    """按 SD_BUS 建 SD 卡的总线: soft(软件) / hw(独立硬件) / shared(和屏幕共用)"""
    if SD_BUS == "shared":
        if isinstance(spi_tft, SoftSPI):
            print("SD bus: tft is soft spi, SD also soft")
        else:
            try:
                spi_tft.init(baudrate=400000, polarity=0, phase=0,
                             sck=Pin(TFT_PIN_SCK), mosi=Pin(TFT_PIN_MOSI),
                             miso=Pin(SD_PIN_MISO))
            except Exception as e:
                print("shared spi init failed:", repr(e))
            print("SD bus: shared with TFT SPI @400k (init)")
            return spi_tft
    elif SD_BUS == "hw":
        try:
            bus = SPI(SD_SPI_ID, baudrate=400000, polarity=0, phase=0,
                      sck=Pin(SD_PIN_SCK), mosi=Pin(SD_PIN_MOSI),
                      miso=Pin(SD_PIN_MISO))
            print("SD bus: hardware SPI%d @400k (init)" % SD_SPI_ID)
            return bus
        except Exception as e:
            print("sd hw spi failed, fallback to soft:", repr(e))
    bus = SoftSPI(baudrate=400000, polarity=0, phase=0,
                  sck=Pin(SD_PIN_SCK), mosi=Pin(SD_PIN_MOSI),
                  miso=Pin(SD_PIN_MISO))
    print("SD bus: soft SPI @400k (init)")
    return bus


def _speed_up_sd(spi_sd):
    """挂载完成后提速; SD_BUS="shared" 时跟着屏幕时钟走, 不用 SD_BAUD"""
    if SD_BUS == "shared" and not isinstance(spi_sd, SoftSPI):
        try:
            spi_sd.init(baudrate=TFT_BAUD, polarity=0, phase=0,
                        sck=Pin(TFT_PIN_SCK), mosi=Pin(TFT_PIN_MOSI),
                        miso=Pin(SD_PIN_MISO))
            print("SD bus: shared, back to %d baud" % TFT_BAUD)
        except Exception as e:
            print("shared spi speed up failed:", repr(e))
        return
    try:
        spi_sd.init(baudrate=SD_BAUD)
    except Exception as e:
        print("sd speed up failed:", repr(e))


# ------------------ 读写出错时自动降速 ------------------
_bus_reduced = False


def _relax_bus():
    """遇到 EIO: 把共用总线时钟降一档再试(线材/卡在高速下不稳时最有效)。
       只降一次, 之后整个会话都用降速后的时钟, 免得反复出错。"""
    global _bus_reduced
    if _bus_reduced or SD_BUS != "shared":
        return False
    now = TFT_BAUD
    lower = now // 2
    if lower < 1000000:
        lower = 1000000
    if lower >= now:
        return False
    if not _sd_bus_baud(lower):
        return False
    _bus_reduced = True
    print("!! 总线从 %d 降到 %d Hz (读写更稳, 画面会慢一点)" % (now, lower))
    return True


# ------------------ 写 SD 卡: 临时降速 + 失败不影响阅读 ------------------
def _sd_bus_baud(baud):
    """把共用总线的时钟改成 baud(只有 shared 模式需要)"""
    if SD_BUS != "shared":
        return False
    bus = disp.bus()
    if bus is None or isinstance(bus, SoftSPI):
        return False
    try:
        bus.init(baudrate=baud, polarity=0, phase=0,
                 sck=Pin(TFT_PIN_SCK), mosi=Pin(TFT_PIN_MOSI),
                 miso=Pin(SD_PIN_MISO))
        return True
    except Exception as e:
        print("  (改总线时钟失败:", repr(e), ")")
        return False


def _sd_write_slow():
    """写卡前降速: 共用总线跑 20MHz 时, 读一般没事, 写卡容易 EIO"""
    return _sd_bus_baud(SD_WRITE_BAUD)


def _sd_write_restore():
    _sd_bus_baud(TFT_BAUD)


def _save_progress(path, off):
    """保存续读位置。写失败只提示, 绝不把阅读流程弄崩。"""
    slow = _sd_write_slow()
    try:
        _write_pos(RESUME_FILE, path, off)
    except Exception as e:
        print("!! 保存进度失败(不影响阅读):", repr(e))
    finally:
        if slow:
            _sd_write_restore()


def _ensure_state_dir():
    """建状态目录(写操作, 同样降速 + 不致命)"""
    slow = _sd_write_slow()
    try:
        _ensure_dir(STATE_DIR)
    except Exception as e:
        print("!! 建状态目录失败:", repr(e))
    finally:
        if slow:
            _sd_write_restore()


def main():
    """开机: 屏幕 -> SD 卡 -> 字库 -> 按键 -> (书库 -> 阅读) 循环"""
    global _keys, _f_text

    t = time.ticks_ms()
    t_boot = t

    # ---------- 屏幕 ----------
    disp.init_lcd()
    t = _spd("tft init+first fill", t)
    if not _check_ver():          # 三份文件版本不一致 -> 屏幕上直接说清楚, 不再往下跑
        return

    # ---------- SD 卡 ----------
    if sdcard is None:
        fatal(["sdcard.py MISSING",
               "copy sdcard.py to /sdcard.py",
               "(not onto the SD card)"])
        return
    spi_sd = _make_sd_bus(disp.bus())
    cs_sd = Pin(SD_PIN_CS, Pin.OUT, value=1)
    try:
        sd = sdcard.SDCard(spi_sd, cs_sd)
    except Exception as e:
        fatal(["SD CARD ERROR", "check card / wiring", repr(e)[:30]])
        return
    try:
        os.mount(os.VfsFat(sd), LIB_ROOT)
    except OSError:
        pass                              # 软复位后又跑了一次, 已经挂载过了
    # 不能用 os.listdir("/sd") 验证挂载: 卡上有非法 UTF-8 名字会抛 UnicodeError
    try:
        os.stat(LIB_ROOT)
    except Exception as e:
        fatal(["SD NOT MOUNTED", "check card / FAT32", repr(e)[:24]])
        return
    _speed_up_sd(spi_sd)
    global _sd
    _sd = sd                       # 留着给"原始 FAT 解析"用(读不了中文名时兜底)
    if fatdir is not None:
        try:
            fatdir.init(sd)
        except Exception as e:
            print("fatdir 初始化失败(中文名兜底不可用):", repr(e))
    _ensure_state_dir()            # 写操作: 降速 + 失败不致命
    _migrate_old_state()
    t = _spd("sd mount + statedir", t)

    # ---------- 字库 (优先板内 flash, 其次 SD 卡; 内存够就整份进内存) ----------
    try:
        asc_path, hzk_path = disp.load_fonts()
    except Exception as e:
        fatal(["CANNOT OPEN FONT", repr(e)[:30]])
        return
    if SPEED_LOG:
        print("  [spd] ASC16 = %s, HZK16 = %s" % (asc_path, hzk_path))
    disp.load_u2g()               # 有 U2G.BIN 就能显示中文文件名(没有也不影响其它功能)
    disp.mem_report()
    t = _spd("fonts + ui glyphs", t)

    # ---------- 读设置 (配色 / 行距 / 按键方向), 必须在第一次画屏之前 ----------
    if settings is not None:
        try:
            settings.load_settings()
        except Exception as e:
            print("load settings failed (用默认值):", repr(e))
    _apply_theme()
    if SPEED_LOG:
        print("  [spd] settings: night=%s gap=%dpx kswap=%s" % (
            settings.is_night() if settings is not None else False,
            gap_px(),
            settings.is_key_swapped() if settings is not None else False))

    # ---------- 按键 ----------
    pull = Pin.PULL_DOWN if KEYS_ACTIVE_HIGH else Pin.PULL_UP
    _keys = Keys((Pin(KEY_UP_PIN, Pin.IN, pull),
                  Pin(KEY_DOWN_PIN, Pin.IN, pull),
                  Pin(KEY_OK_PIN, Pin.IN, pull)), KEYS_ACTIVE_HIGH)
    _keys.swap = (settings.is_key_swapped() if settings is not None else False)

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
        fatal(["RUNTIME ERROR", repr(e)[:34], "Ctrl-C in REPL"])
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
