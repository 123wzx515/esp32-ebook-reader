# -*- coding: utf-8 -*-
# =====================================================================
#  test_display.py —— 单独测屏幕(不碰 SD 卡 / 字库 / 按键)
#
#  怎么用
#    1. 把 cfg.py、disp.py、test_display.py 传到板子上
#    2. Thonny 里打开 test_display.py, 点"运行"(或 Shell 里输入 import test_display)
#    3. 屏幕会依次刷: 纯色 -> 边框四角 -> 彩条 -> 棋盘格 -> 文字 -> 测速
#       每次换画面 REPL 都会打印一行, 照着看就知道哪一步有问题
#
#  怎么判断结果(REPL 会打印同样的提示)
#    全黑什么也没有      -> 背光没接(现在的配置是背光直接接 3V3)/ RST 没接 / 屏幕没供电
#    有背光但全白        -> 初始化没成功(SPI 的 SCK/MOSI 接反或没接、CS/DC 接错)
#    颜色不对(红显蓝)    -> 面板是 RGB 不是 BGR, 需要改 _madctl
#    四角标记不在角上    -> ROT(横竖屏)不对, 或者屏幕不是 240x320
#    只有一半 / 有竖条   -> 接线太长/接触不良, 把 TFT_BAUD 降到 1000000 再试
#    文字是方块          -> ASC16 字库没放对位置(只影响文字测试)
# =====================================================================

import time

import cfg
from cfg import WHITE, BLACK          # 面板底色/字色沿用配置里的定义
from machine import Pin, SPI, SoftSPI

from disp import ILI9341, TH_WB

# 测试用的其它颜色(只在本文件里用)
RED     = 0xF800
GREEN   = 0x07E0
BLUE    = 0x001F
YELLOW  = 0xFFE0
CYAN    = 0x07FF
MAGENTA = 0xF81F


def _make_bus():
    """和正式程序一样的方式建 SPI 总线"""
    if cfg.TFT_BUS == "hw":
        try:
            kw = dict(baudrate=cfg.TFT_BAUD, polarity=0, phase=0,
                      sck=Pin(cfg.TFT_PIN_SCK), mosi=Pin(cfg.TFT_PIN_MOSI))
            if cfg.SD_BUS == "shared":
                kw["miso"] = Pin(cfg.SD_PIN_MISO)      # 共用总线时要带 MISO
            bus = SPI(cfg.TFT_SPI_ID, **kw)
            print("SPI: hardware SPI(%d) @%d" % (cfg.TFT_SPI_ID, cfg.TFT_BAUD))
            return bus
        except Exception as e:
            print("硬件 SPI 失败, 退回软件 SPI:", repr(e))
    baud = cfg.TFT_BAUD
    if baud > 1000000:
        baud = 1000000
    print("SPI: software @%d (慢, 但兼容)" % baud)
    return SoftSPI(baudrate=baud, polarity=0, phase=0,
                   sck=Pin(cfg.TFT_PIN_SCK), mosi=Pin(cfg.TFT_PIN_MOSI),
                   miso=Pin(cfg.TFT_PIN_MISO))


def _corner_marks(tft):
    """四角标记 + 边框 + 中心十字: 看方向/整屏是否都能画到"""
    w, h = cfg.SCR_W, cfg.SCR_H
    tft.fill(BLACK)
    tft.fill_rect(0, 0, w, 2, WHITE)                  # 上边
    tft.fill_rect(0, h - 2, w, 2, WHITE)              # 下边
    tft.fill_rect(0, 0, 2, h, WHITE)                  # 左边
    tft.fill_rect(w - 2, 0, 2, h, WHITE)              # 右边
    s = 24
    tft.fill_rect(0, 0, s, s, RED)                    # 左上 红
    tft.fill_rect(w - s, 0, s, s, GREEN)              # 右上 绿
    tft.fill_rect(0, h - s, s, s, BLUE)               # 左下 蓝
    tft.fill_rect(w - s, h - s, s, s, YELLOW)         # 右下 黄
    tft.fill_rect(w // 2 - 1, 0, 2, h, CYAN)          # 竖中线
    tft.fill_rect(0, h // 2 - 1, w, 2, CYAN)          # 横中线


def _color_bars(tft):
    """8 条竖彩条: 看颜色顺序和各段是否均匀"""
    w, h = cfg.SCR_W, cfg.SCR_H
    colors = (RED, GREEN, BLUE, WHITE, YELLOW, CYAN, MAGENTA, BLACK)
    bw = w // len(colors)
    for i, c in enumerate(colors):
        tft.fill_rect(i * bw, 0, bw, h, c)


def _checker(tft, size=16):
    """棋盘格: 看有没有错位/撕裂/某块不刷新"""
    w, h = cfg.SCR_W, cfg.SCR_H
    tft.fill(BLACK)
    y = 0
    row = 0
    while y < h:
        x = 0
        while x < w:
            if (row + (x // size)) & 1:
                tft.fill_rect(x, y, size, size, WHITE)
            x += size
        y += size
        row += 1


def _text_test(tft):
    """有 ASC16 就画几行字(只测 ASCII 字模; 找不到就跳过)"""
    for path in ("/ASC16", "/sd/ASC16"):
        try:
            f = open(path, "rb")
        except Exception:
            continue
        try:
            asc = f.read()
        finally:
            f.close()
        print("文字测试: 用 %s (%d 字节)" % (path, len(asc)))
        if len(asc) < 4096:
            asc = asc + b'\x00' * (4096 - len(asc))
        tft.fill(BLACK)
        lines = ("ILI9341 240x320 OK", "BOARD = %s" % cfg.BOARD,
                 "SPI id = %d @%d" % (cfg.TFT_SPI_ID, cfg.TFT_BAUD),
                 "SCK=%d MOSI=%d CS=%d" % (cfg.TFT_PIN_SCK, cfg.TFT_PIN_MOSI, cfg.TFT_PIN_CS),
                 "DC=%d RST=%d ROT=%d" % (cfg.TFT_PIN_DC, cfg.TFT_PIN_RST, cfg.ROT),
                 "0123456789 ABCDEFGHIJ",
                 "abcdefghijklmnopqrst",
                 "!\"#$%&'()*+,-./:;<=>?",
                 "THE QUICK BROWN FOX 42")
        y = 8
        for s in lines:
            x = 8
            for ch in s:
                code = ord(ch)
                if code > 0x7F:
                    code = 0x3F
                off = code * 16
                # 第三个参数是"黑白查表"(TH_WB = 白字黑底), 不能传 None
                tft.draw_asc16(x, y, asc[off:off + 16], TH_WB)
                x += cfg.ASCII_W
            y += cfg.CHAR_H
        return True
    print("文字测试: 跳过(板内和 SD 根目录都没找到 ASC16)")
    return False


def _speed_test(tft):
    """量刷屏速度: 满屏填色几次, 算 KB/s"""
    w, h = cfg.SCR_W, cfg.SCR_H
    n = 3
    t0 = time.ticks_ms()
    for i in range(n):
        tft.fill(BLACK if i % 2 == 0 else WHITE)
    ms = time.ticks_diff(time.ticks_ms(), t0)
    if ms < 1:
        ms = 1
    px = w * h * 2 * n                    # 每像素 2 字节
    kbs = px * 1000 // (ms * 1024)
    print("速度: 刷 %d 次满屏 %dms (单次 %dms, 约 %dKB/s)" % (n, ms, ms // n, kbs))
    return kbs


def run():
    print("=" * 46)
    print("屏幕测试  BOARD=%s  %dx%d  ROT=%d" % (cfg.BOARD, cfg.SCR_W, cfg.SCR_H, cfg.ROT))
    print("引脚: SCK=%d MOSI=%d CS=%d DC=%d RST=%d 背光=%s" % (
        cfg.TFT_PIN_SCK, cfg.TFT_PIN_MOSI, cfg.TFT_PIN_CS, cfg.TFT_PIN_DC, cfg.TFT_PIN_RST,
        "GPIO%d" % cfg.TFT_PIN_BL if cfg.TFT_PIN_BL >= 0 else "不控制(接3V3)"))
    if cfg.TFT_PIN_BL >= 0:
        try:
            Pin(cfg.TFT_PIN_BL, Pin.OUT, value=1)
            print("背光已拉高 (GPIO%d)" % cfg.TFT_PIN_BL)
        except Exception as e:
            print("背光拉高失败:", repr(e))

    bus = _make_bus()
    cs = Pin(cfg.TFT_PIN_CS, Pin.OUT, value=1)
    dc = Pin(cfg.TFT_PIN_DC, Pin.OUT, value=1)
    rst = Pin(cfg.TFT_PIN_RST, Pin.OUT, value=1)
    print("初始化屏幕...")
    tft = ILI9341(bus, cs, dc, rst, cfg.ROT)
    print("初始化完成 (如果一直全黑: 查背光/供电/RST)")

    # 1) 纯色
    for name, color in (("WHITE", WHITE), ("RED", RED), ("GREEN", GREEN),
                        ("BLUE", BLUE), ("BLACK", BLACK)):
        tft.fill(color)
        print("  纯色:", name, "(RED 显示成蓝色 -> 颜色顺序反了)")
        time.sleep_ms(600)

    # 2) 边框 + 四角 + 中线
    _corner_marks(tft)
    print("  边框/四角: 左上红 右上绿 左下蓝 右下黄; 不在角上 -> ROT 或分辨率不对")
    time.sleep_ms(1200)

    # 3) 彩条
    _color_bars(tft)
    print("  彩条: 红绿蓝白黄青紫黑, 8 条应该一样宽")
    time.sleep_ms(1200)

    # 4) 棋盘格
    _checker(tft)
    print("  棋盘格: 每格 16x16, 有竖条/缺块 -> 降 TFT_BAUD 或查线")
    time.sleep_ms(1200)

    # 5) 文字(这一步失败也不该影响后面的测速)
    try:
        _text_test(tft)
    except Exception as e:
        print("  文字测试失败(不影响其它步骤):", repr(e))
    time.sleep_ms(1500)

    # 6) 速度
    kbs = _speed_test(tft)

    # 收尾: 留在棋盘格上
    _checker(tft)
    print("=" * 46)
    print("完成。速度约 %dKB/s" % kbs)
    print("  >300KB/s : 正常(10MHz 以上)")
    print("  100~300  : 偏慢, 可把 TFT_BAUD 提到 20000000/40000000")
    print("  <100     : 多半退回了软件 SPI(看上面那行 SPI: 打印的是哪个)")
    return tft


try:
    run()
except Exception as e:
    print("!! 屏幕测试出错:", repr(e))
    print("   查: 屏幕供电 3.3V / GND 共地 / SCK-MOSI 有没有接反 / CS-DC-RST 是否对得上 cfg.py")
