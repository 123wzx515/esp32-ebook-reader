# -*- coding: utf-8 -*-
# =====================================================================
#  test_read_stress.py —— 压力测试: 在 20M / 10M / 5M 下反复读 SD 卡, 看哪个速度 0 错误
#
#  为什么写这个: 你的日志里"第 1 页必崩 OSError(5)=EIO, 第 2 页能画" 这种症状,
#  加上 sd_seq 在 1000KB/s 和 460KB/s 之间跳, 多半是共用总线在 20MHz 下超了
#  这套接线的稳定边界。字库已确认完整, 所以把"速度"这一个变量单独测出来。
#
#  用法: 传 test_read_stress.py 到板子, Thonny 里运行
#  (需要 cfg.py、sdcard.py、SD 卡已插好)
# =====================================================================

import os
import time

import cfg
from machine import Pin, SPI, SoftSPI

try:
    import sdcard
except ImportError:
    sdcard = None

READ_N = 40          # 每个速度下: 读正文多少次
GLYPH_N = 40         # 每个速度下: 模拟读字模多少次
BAUDS = (20000000, 10000000, 5000000, 2000000)


def _make_bus(baud=400000):
    try:
        return SPI(cfg.TFT_SPI_ID, baudrate=baud, polarity=0, phase=0,
                   sck=Pin(cfg.TFT_PIN_SCK), mosi=Pin(cfg.TFT_PIN_MOSI),
                   miso=Pin(cfg.SD_PIN_MISO)), True
    except Exception as e:
        print("硬件 SPI 不可用, 用软件 SPI:", repr(e))
        return SoftSPI(baudrate=min(baud, 1000000), polarity=0, phase=0,
                       sck=Pin(cfg.SD_PIN_SCK), mosi=Pin(cfg.SD_PIN_MOSI),
                       miso=Pin(cfg.SD_PIN_MISO)), False


def _set_baud(bus, baud):
    try:
        bus.init(baudrate=baud, polarity=0, phase=0,
                 sck=Pin(cfg.TFT_PIN_SCK), mosi=Pin(cfg.TFT_PIN_MOSI),
                 miso=Pin(cfg.SD_PIN_MISO))
        return True
    except Exception as e:
        print("  改速失败:", repr(e))
        return False


def _find_txt(root, depth=0):
    """找一个 txt(优先子目录里的, 越真实越好)"""
    found = None
    try:
        for ent in os.ilistdir(root):
            nm = ent[0]
            if nm[:1] == '.':
                continue
            full = root + "/" + nm
            if (ent[1] & 0x4000):
                if depth < 3:
                    r = _find_txt(full, depth + 1)
                    if r:
                        return r
            elif nm.lower().endswith('.txt'):
                found = full
    except Exception as e:
        print("  列目录出错:", repr(e))
    return found


def _stress_read(path, bus, baud):
    """在指定频率下反复读正文 + 模拟读字模, 返回 (错误数, 正文毫秒, 字模毫秒)"""
    size = os.stat(path)[6]
    errs = 0
    # 1) 读正文: 从 0 开始, 每次 seek + read(1024)
    t0 = time.ticks_ms()
    try:
        f = open(path, 'rb')
    except Exception as e:
        print("  打开文件失败:", repr(e))
        return (READ_N + GLYPH_N, 0, 0)
    try:
        for i in range(READ_N):
            try:
                f.seek((i * 1024) % size if size > 2048 else 0)
                f.read(1024)
            except Exception as e:
                errs += 1
                if errs <= 3:
                    print("   读正文失败 @%d: %r" % ((i * 1024) % size, e))
    finally:
        try:
            f.close()
        except Exception:
            pass
    ms_text = time.ticks_diff(time.ticks_ms(), t0)

    # 2) 读字模(32 字节随机读, 和画一页很像)
    t0 = time.ticks_ms()
    try:
        f = open(path, 'rb')
    except Exception:
        return (errs + GLYPH_N, ms_text, 0)
    try:
        step = size // GLYPH_N if size >= GLYPH_N * 32 else 32
        for i in range(GLYPH_N):
            try:
                f.seek((i * step) % max(1, size - 32))
                f.read(32)
            except Exception as e:
                errs += 1
                if errs <= 6:
                    print("   读小块失败: %r" % (e,))
    finally:
        try:
            f.close()
        except Exception:
            pass
    ms_glyph = time.ticks_diff(time.ticks_ms(), t0)
    return (errs, ms_text, ms_glyph)


def _stress_write(bus):
    """模拟"存进度": 写一个小文件再删掉, 返回错误数"""
    errs = 0
    p = cfg.LIB_ROOT + "/_stress.tmp"
    for i in range(3):
        try:
            f = open(p, 'w')
            try:
                f.write("path=%s\npage=%d\n" % (cfg.LIB_ROOT + "/x.txt", i))
            finally:
                f.close()
            f = open(p, 'r')
            try:
                f.read()
            finally:
                f.close()
        except Exception as e:
            errs += 1
            print("   写失败:", repr(e))
    try:
        os.remove(p)
    except Exception:
        pass
    return errs


def run():
    print("=" * 52)
    if sdcard is None:
        print("!! 缺 sdcard.py")
        return
    bus, hw = _make_bus(400000)
    print("总线: SPI(%d) %s" % (cfg.TFT_SPI_ID, "硬件" if hw else "软件"))
    cs = Pin(cfg.SD_PIN_CS, Pin.OUT, value=1)
    try:
        sd = sdcard.SDCard(bus, cs)
        os.mount(os.VfsFat(sd), cfg.LIB_ROOT)
    except OSError:
        try:
            os.stat(cfg.LIB_ROOT)
        except Exception as e:
            print("!! 挂载失败:", repr(e))
            return
    except Exception as e:
        print("!! 初始化失败:", repr(e))
        return
    print("已挂载", cfg.LIB_ROOT)

    path = _find_txt(cfg.LIB_ROOT)
    if path is None:
        print("!! 卡上没有 .txt, 没法测读正文")
        return
    print("测试文件: %s (%d 字节)" % (path, os.stat(path)[6]))
    print("=" * 52)

    results = []
    for baud in BAUDS:
        if not _set_baud(bus, baud):
            continue
        print("--- %d MHz ---" % (baud // 1000000))
        errs, ms_text, ms_glyph = _stress_read(path, bus, baud)
        werrs = _stress_write(bus)
        print("  读正文 %d 次: %d 错误, %dms (每次 %.1fms)" % (
            READ_N, errs if errs >= 0 else 0, ms_text, ms_text / float(READ_N)))
        print("  读小块 %d 次: %dms" % (GLYPH_N, ms_glyph))
        print("  写进度 3 次: %d 错误" % werrs)
        results.append((baud, errs, werrs, ms_text, ms_glyph))

    print("=" * 52)
    print("结论:")
    best = None
    for (baud, e, we, mt, mg) in results:
        ok = (e == 0 and we == 0)
        print("  %2d MHz: 读错误 %2d, 写错误 %d  %s" % (
            baud // 1000000, e, we, "OK" if ok else "!! 不稳"))
        if ok and best is None:
            best = baud
    print("")
    if best is None:
        print("  所有速度都不稳 -> 查接线(杜邦线过长/接触不良)、换张卡、卡座加 10uF")
    else:
        print("  最稳的最高频率: %d MHz" % (best // 1000000))
        if best < cfg.TFT_BAUD:
            print("  建议: 把 cfg.py 里的 TFT_BAUD 改成 %d" % best)
        else:
            print("  当前 cfg.py 的 TFT_BAUD 就是合适的")


try:
    run()
except Exception as e:
    print("!! 测试出错:", repr(e))
