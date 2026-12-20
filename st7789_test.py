# -*- coding: utf-8 -*-
# =====================================================================
#  st7789_test.py —— ST7789 240x240 IPS TFT 点亮测试 (ESP32 原版, 独立运行)
#
#  不依赖 SD 卡、不依赖项目里的其它模块。
#
#  接线(按你给的, 6 针没有 CS —— CS 模块内部接地, 程序不接):
#      TFT GND  -> GND
#      TFT VCC  -> 3V3
#      TFT SCL  -> GPIO 15   (SPI 时钟)
#      TFT SDA  -> GPIO  2   (SPI 数据 MOSI)
#      TFT RES  -> GPIO  4   (复位)
#      TFT DC   -> GPIO  5   (数据/命令选择)
#      TFT BLK  -> GPIO 19   (背光)
#
#  用法: 传到板子根目录, Thonny 里 F5。
# =====================================================================

from machine import Pin, SPI
import time

# ---------------- 接线(要改就改这里) ----------------
SCL_PIN  = 15         # SPI 时钟  (D15)
SDA_PIN  = 2          # SPI MOSI  (D2)
RST_PIN  = 4          # 复位      (D4)
DC_PIN   = 5          # 数据/命令 (D5)
BLK_PIN  = 19         # 背光      (D19)
SPI_ID   = 1          # ESP32 原版用 SPI(1)
SPI_FREQ = 20000000   # 20MHz; 花屏就降到 10000000 或 4000000

W = 240
H = 240

# ---------------- 颜色(16 位 RGB565) ----------------
BLACK   = 0x0000
WHITE   = 0xFFFF
RED     = 0xF800
GREEN   = 0x07E0
BLUE    = 0x001F
YELLOW  = 0xFFE0
CYAN    = 0x07FF
MAGENTA = 0xF81F
ORANGE  = 0xFD20
GRAY    = 0x8410
DARK    = 0x18E3


# =====================================================================
#  ST7789 驱动 (6 针, 无 CS)
# =====================================================================
class ST7789:
    def __init__(self, spi, dc, rst, w=W, h=H):
        self.spi = spi
        self.dc = dc
        self.rst = rst
        self.w = w
        self.h = h
        # 240x240 方屏没有偏移(240x320 的屏才要 +80/+240)
        self.xoff = 0
        self.yoff = 0
        self._init()

    def cmd(self, c):
        self.dc(0)
        self.spi.write(bytes([c]))

    def data(self, d):
        self.dc(1)
        self.spi.write(d if isinstance(d, (bytes, bytearray)) else bytes([d]))

    def _init(self):
        # ---- 硬复位 ----
        self.rst(1)
        time.sleep_ms(20)
        self.rst(0)
        time.sleep_ms(20)
        self.rst(1)
        time.sleep_ms(120)

        self.cmd(0x01)            # SWRESET
        time.sleep_ms(150)
        self.cmd(0x11)            # SLPOUT 退出睡眠
        time.sleep_ms(120)

        self.cmd(0x3A)            # COLMOD
        self.data(bytes([0x55]))  # 0x55 = 16bit RGB565 (ST7789 用 55, 不是 05!)

        self.cmd(0x36)            # MADCTL
        self.data(bytes([0xC0]))  # 正常方向; 想转 90/180/270 改 B0/00/60

        self.cmd(0x21)            # INVON: IPS 屏通常需要反色, 不然颜色是补色
        self.cmd(0x13)            # NORON 普通模式
        time.sleep_ms(10)

        self.cmd(0x2A)            # CASET 列范围 0..239
        self.data(bytes([0x00, 0x00, 0x00, 0xEF]))
        self.cmd(0x2B)            # RASET 行范围 0..239
        self.data(bytes([0x00, 0x00, 0x00, 0xEF]))

        self.cmd(0x29)            # DISPON 开显示
        time.sleep_ms(100)
        self.fill(BLACK)

    # ---- 窗口 + 填充 ----
    def _set_window(self, x0, y0, x1, y1):
        x0 += self.xoff
        x1 += self.xoff
        y0 += self.yoff
        y1 += self.yoff
        self.cmd(0x2A)
        self.data(bytes([x0 >> 8, x0 & 0xFF, x1 >> 8, x1 & 0xFF]))
        self.cmd(0x2B)
        self.data(bytes([y0 >> 8, y0 & 0xFF, y1 >> 8, y1 & 0xFF]))
        self.cmd(0x2C)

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
        self._set_window(x, y, x + w - 1, y + h - 1)
        hi = color >> 8
        lo = color & 0xFF
        row = bytes([hi, lo]) * w
        total = w * h
        self.dc(1)
        if w == self.w:
            # 整行宽: 重复发同一行
            left = h
            while left > 0:
                self.spi.write(row)
                left -= 1
        else:
            # 窄条: 按行拼块发送, 每块最多 512 像素
            per = 512 // w if w < 512 else 1
            if per < 1:
                per = 1
            while total > 0:
                n = per if total >= per * w else (total // w)
                if n < 1:
                    n = 1
                self.spi.write(row * n if n > 1 else row)
                total -= n * w

    def fill(self, color):
        self.fill_rect(0, 0, self.w, self.h, color)

    def blit_rows(self, x, y, w, h, rows):
        """逐行发送已经拼好的像素数据(每行 w*2 字节)"""
        if w <= 0 or h <= 0:
            return
        self._set_window(x, y, x + w - 1, y + h - 1)
        self.dc(1)
        for r in rows:
            self.spi.write(r)

    def pixel(self, x, y, color):
        if x < 0 or x >= self.w or y < 0 or y >= self.h:
            return
        self._set_window(x, y, x, y)
        self.data(bytes([color >> 8, color & 0xFF]))

    def hline(self, x, y, w, color):
        self.fill_rect(x, y, w, 1, color)

    def vline(self, x, y, h, color):
        self.fill_rect(x, y, 1, h, color)

    def rect(self, x, y, w, h, color):
        self.hline(x, y, w, color)
        self.hline(x, y + h - 1, w, color)
        self.vline(x, y, h, color)
        self.vline(x + w - 1, y, h, color)

    def frame(self, color):
        self.rect(0, 0, self.w, self.h, color)


# =====================================================================
#  8x8 ASCII 字库 (每个字 8 字节, 每字节一列, 低位在上)
# =====================================================================
FONT8 = {
    ' ': (0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00),
    '!': (0x00, 0x00, 0x5F, 0x00, 0x00, 0x00, 0x00, 0x00),
    '%': (0x62, 0x64, 0x04, 0x08, 0x10, 0x26, 0x46, 0x00),
    '(': (0x00, 0x1C, 0x22, 0x41, 0x00, 0x00, 0x00, 0x00),
    ')': (0x00, 0x41, 0x22, 0x1C, 0x00, 0x00, 0x00, 0x00),
    '+': (0x08, 0x08, 0x3E, 0x08, 0x08, 0x00, 0x00, 0x00),
    ',': (0x00, 0x50, 0x30, 0x00, 0x00, 0x00, 0x00, 0x00),
    '-': (0x08, 0x08, 0x08, 0x08, 0x08, 0x00, 0x00, 0x00),
    '.': (0x00, 0x60, 0x60, 0x00, 0x00, 0x00, 0x00, 0x00),
    '/': (0x20, 0x10, 0x08, 0x04, 0x02, 0x00, 0x00, 0x00),
    '0': (0x3E, 0x51, 0x49, 0x45, 0x3E, 0x00, 0x00, 0x00),
    '1': (0x00, 0x42, 0x7F, 0x40, 0x00, 0x00, 0x00, 0x00),
    '2': (0x42, 0x61, 0x51, 0x49, 0x46, 0x00, 0x00, 0x00),
    '3': (0x21, 0x41, 0x45, 0x4B, 0x31, 0x00, 0x00, 0x00),
    '4': (0x18, 0x14, 0x12, 0x7F, 0x10, 0x00, 0x00, 0x00),
    '5': (0x27, 0x45, 0x45, 0x45, 0x39, 0x00, 0x00, 0x00),
    '6': (0x3C, 0x4A, 0x49, 0x49, 0x30, 0x00, 0x00, 0x00),
    '7': (0x01, 0x71, 0x09, 0x05, 0x03, 0x00, 0x00, 0x00),
    '8': (0x36, 0x49, 0x49, 0x49, 0x36, 0x00, 0x00, 0x00),
    '9': (0x06, 0x49, 0x49, 0x29, 0x1E, 0x00, 0x00, 0x00),
    ':': (0x00, 0x36, 0x36, 0x00, 0x00, 0x00, 0x00, 0x00),
    '=': (0x14, 0x14, 0x14, 0x14, 0x14, 0x00, 0x00, 0x00),
    '?': (0x02, 0x01, 0x51, 0x09, 0x06, 0x00, 0x00, 0x00),
    'A': (0x7E, 0x11, 0x11, 0x11, 0x7E, 0x00, 0x00, 0x00),
    'B': (0x7F, 0x49, 0x49, 0x49, 0x36, 0x00, 0x00, 0x00),
    'C': (0x3E, 0x41, 0x41, 0x41, 0x22, 0x00, 0x00, 0x00),
    'D': (0x7F, 0x41, 0x41, 0x22, 0x1C, 0x00, 0x00, 0x00),
    'E': (0x7F, 0x49, 0x49, 0x49, 0x41, 0x00, 0x00, 0x00),
    'F': (0x7F, 0x09, 0x09, 0x09, 0x01, 0x00, 0x00, 0x00),
    'G': (0x3E, 0x41, 0x49, 0x49, 0x7A, 0x00, 0x00, 0x00),
    'H': (0x7F, 0x08, 0x08, 0x08, 0x7F, 0x00, 0x00, 0x00),
    'I': (0x00, 0x41, 0x7F, 0x41, 0x00, 0x00, 0x00, 0x00),
    'J': (0x20, 0x40, 0x41, 0x3F, 0x01, 0x00, 0x00, 0x00),
    'K': (0x7F, 0x08, 0x14, 0x22, 0x41, 0x00, 0x00, 0x00),
    'L': (0x7F, 0x40, 0x40, 0x40, 0x40, 0x00, 0x00, 0x00),
    'M': (0x7F, 0x02, 0x0C, 0x02, 0x7F, 0x00, 0x00, 0x00),
    'N': (0x7F, 0x04, 0x08, 0x10, 0x7F, 0x00, 0x00, 0x00),
    'O': (0x3E, 0x41, 0x41, 0x41, 0x3E, 0x00, 0x00, 0x00),
    'P': (0x7F, 0x09, 0x09, 0x09, 0x06, 0x00, 0x00, 0x00),
    'Q': (0x3E, 0x41, 0x51, 0x21, 0x5E, 0x00, 0x00, 0x00),
    'R': (0x7F, 0x09, 0x19, 0x29, 0x46, 0x00, 0x00, 0x00),
    'S': (0x46, 0x49, 0x49, 0x49, 0x31, 0x00, 0x00, 0x00),
    'T': (0x01, 0x01, 0x7F, 0x01, 0x01, 0x00, 0x00, 0x00),
    'U': (0x3F, 0x40, 0x40, 0x40, 0x3F, 0x00, 0x00, 0x00),
    'V': (0x1F, 0x20, 0x40, 0x20, 0x1F, 0x00, 0x00, 0x00),
    'W': (0x3F, 0x40, 0x38, 0x40, 0x3F, 0x00, 0x00, 0x00),
    'X': (0x63, 0x14, 0x08, 0x14, 0x63, 0x00, 0x00, 0x00),
    'Y': (0x07, 0x08, 0x70, 0x08, 0x07, 0x00, 0x00, 0x00),
    'Z': (0x61, 0x51, 0x49, 0x45, 0x43, 0x00, 0x00, 0x00),
    'a': (0x20, 0x54, 0x54, 0x54, 0x78, 0x00, 0x00, 0x00),
    'b': (0x7F, 0x48, 0x44, 0x44, 0x38, 0x00, 0x00, 0x00),
    'c': (0x38, 0x44, 0x44, 0x44, 0x20, 0x00, 0x00, 0x00),
    'd': (0x38, 0x44, 0x44, 0x48, 0x7F, 0x00, 0x00, 0x00),
    'e': (0x38, 0x54, 0x54, 0x54, 0x18, 0x00, 0x00, 0x00),
    'f': (0x08, 0x7E, 0x09, 0x01, 0x02, 0x00, 0x00, 0x00),
    'g': (0x0C, 0x52, 0x52, 0x52, 0x3E, 0x00, 0x00, 0x00),
    'h': (0x7F, 0x08, 0x04, 0x04, 0x78, 0x00, 0x00, 0x00),
    'i': (0x00, 0x44, 0x7D, 0x40, 0x00, 0x00, 0x00, 0x00),
    'j': (0x20, 0x40, 0x44, 0x3D, 0x00, 0x00, 0x00, 0x00),
    'k': (0x7F, 0x10, 0x28, 0x44, 0x00, 0x00, 0x00, 0x00),
    'l': (0x00, 0x41, 0x7F, 0x40, 0x00, 0x00, 0x00, 0x00),
    'm': (0x7C, 0x04, 0x18, 0x04, 0x78, 0x00, 0x00, 0x00),
    'n': (0x7C, 0x08, 0x04, 0x04, 0x78, 0x00, 0x00, 0x00),
    'o': (0x38, 0x44, 0x44, 0x44, 0x38, 0x00, 0x00, 0x00),
    'p': (0x7C, 0x14, 0x14, 0x14, 0x08, 0x00, 0x00, 0x00),
    'q': (0x08, 0x14, 0x14, 0x18, 0x7C, 0x00, 0x00, 0x00),
    'r': (0x7C, 0x08, 0x04, 0x04, 0x08, 0x00, 0x00, 0x00),
    's': (0x48, 0x54, 0x54, 0x54, 0x20, 0x00, 0x00, 0x00),
    't': (0x04, 0x3F, 0x44, 0x40, 0x20, 0x00, 0x00, 0x00),
    'u': (0x3C, 0x40, 0x40, 0x20, 0x7C, 0x00, 0x00, 0x00),
    'v': (0x1C, 0x20, 0x40, 0x20, 0x1C, 0x00, 0x00, 0x00),
    'w': (0x3C, 0x40, 0x30, 0x40, 0x3C, 0x00, 0x00, 0x00),
    'x': (0x44, 0x28, 0x10, 0x28, 0x44, 0x00, 0x00, 0x00),
    'y': (0x0C, 0x50, 0x50, 0x50, 0x3C, 0x00, 0x00, 0x00),
    'z': (0x44, 0x64, 0x54, 0x4C, 0x44, 0x00, 0x00, 0x00),
}


def _glyph_pixel(g, col, row):
    if col < 0 or col > 7 or row < 0 or row > 7:
        return 0
    return (g[col] >> row) & 1


def draw_text(tft, x, y, s, color, bg, scale=1):
    """画一串 8x8 字符。整块拼好后一次发送, 比逐点画快几十倍。"""
    n = len(s)
    if n == 0:
        return x
    cw = 8 * scale
    tw = n * cw
    th = 8 * scale
    x0 = x if x >= 0 else 0
    y0 = y if y >= 0 else 0
    x1 = x + tw
    y1 = y + th
    if x1 > tft.w:
        x1 = tft.w
    if y1 > tft.h:
        y1 = tft.h
    if x1 <= x0 or y1 <= y0:
        return x + tw

    chi = color >> 8
    clo = color & 0xFF
    bhi = bg >> 8
    blo = bg & 0xFF

    rows = []
    for py in range(y0, y1):
        gy = (py - y) // scale
        buf = bytearray()
        for px in range(x0, x1):
            gx = px - x
            ci = gx // cw
            col = (gx - ci * cw) // scale
            ch = s[ci] if ci < n else ' '
            g = FONT8.get(ch)
            if g is None:
                g = FONT8['?']
            if _glyph_pixel(g, col, gy):
                buf.append(chi)
                buf.append(clo)
            else:
                buf.append(bhi)
                buf.append(blo)
        rows.append(bytes(buf))
    tft.blit_rows(x0, y0, x1 - x0, y1 - y0, rows)
    return x + tw


def text_width(s, scale=1):
    return len(s) * 8 * scale


# =====================================================================
#  测试流程
# =====================================================================
def main():
    print("=" * 46)
    print(" ST7789 240x240 IPS test")
    print(" SCL=%d SDA=%d RST=%d DC=%d BLK=%d (no CS)"
          % (SCL_PIN, SDA_PIN, RST_PIN, DC_PIN, BLK_PIN))
    print("=" * 46)

    spi = SPI(SPI_ID, baudrate=SPI_FREQ, polarity=0, phase=0,
              sck=Pin(SCL_PIN), mosi=Pin(SDA_PIN))
    print("SPI(%d) @ %d Hz" % (SPI_ID, SPI_FREQ))

    dc = Pin(DC_PIN, Pin.OUT, value=1)
    rst = Pin(RST_PIN, Pin.OUT, value=1)

    # ---- 背光 ----
    blk = Pin(BLK_PIN, Pin.OUT, value=1)
    print("[backlight] off")
    blk(1)
    time.sleep_ms(400)
    print("[backlight] on")
    blk(0)
    time.sleep_ms(200)

    print("[init] resetting panel...")
    tft = ST7789(spi, dc, rst)
    print("[init] ok")

    # ---- 1. 三原色 ----
    print("[1/7] red / green / blue")
    for name, c in (("RED", RED), ("GREEN", GREEN), ("BLUE", BLUE)):
        t0 = time.ticks_ms()
        tft.fill(c)
        print("   %s  (%dms)" % (name, time.ticks_diff(time.ticks_ms(), t0)))
        time.sleep_ms(400)

    # ---- 2. 白/黑 ----
    print("[2/7] white / black")
    tft.fill(WHITE)
    time.sleep_ms(400)
    tft.fill(BLACK)
    time.sleep_ms(200)

    # ---- 3. 边框 + 文字 ----
    print("[3/7] border + text")
    tft.frame(WHITE)
    draw_text(tft, 10, 20, "ST7789", YELLOW, BLACK, 2)
    draw_text(tft, 10, 46, "240x240 IPS", CYAN, BLACK)
    draw_text(tft, 10, 60, "16bit RGB565", GREEN, BLACK)
    draw_text(tft, 10, 74, "no CS (6pin)", GRAY, BLACK)
    time.sleep_ms(1000)

    # ---- 4. 色彩梯度条 ----
    print("[4/7] color bars")
    colors = [RED, ORANGE, YELLOW, GREEN, CYAN, BLUE, MAGENTA, GRAY]
    bw = W // len(colors)
    y = 100
    for i, c in enumerate(colors):
        tft.fill_rect(i * bw, y, bw, 40, c)
    tft.fill_rect(W - bw, y, bw, 40, WHITE)
    time.sleep_ms(800)

    # ---- 5. 棋盘格 ----
    print("[5/7] checkerboard")
    tft.fill(BLACK)
    for yy in range(0, H, 16):
        for xx in range(0, W, 16):
            if ((xx >> 4) + (yy >> 4)) & 1:
                tft.fill_rect(xx, yy, 16, 16, GRAY)
    time.sleep_ms(1000)

    # ---- 6. 测速 ----
    print("[6/7] speed test")
    t0 = time.ticks_ms()
    tft.fill(BLUE)
    t1 = time.ticks_ms()
    print("   full screen fill: %dms" % time.ticks_diff(t1, t0))

    t0 = time.ticks_ms()
    for i in range(10):
        tft.fill_rect(0, i * 24, W, 24, RED if i & 1 else GREEN)
    t1 = time.ticks_ms()
    print("   10 x 24px bands: %dms" % time.ticks_diff(t1, t0))

    # ---- 7. 收尾 ----
    print("[7/7] done screen")
    tft.fill(BLACK)
    draw_text(tft, 50, 40, "TFT OK", GREEN, BLACK, 2)
    draw_text(tft, 30, 90, "240x240", WHITE, BLACK, 2)
    draw_text(tft, 30, 130, "ST7789", CYAN, BLACK, 2)
    draw_text(tft, 30, 170, "IPS 6pin", GRAY, BLACK)
    draw_text(tft, 30, 190, "BLK=GPIO%d" % BLK_PIN, GRAY, BLACK)

    print("")
    print("=" * 46)
    print(" DONE")
    print(" 全黑     -> blk(1)/blk(0) 对调 (背光可能是高电平亮)")
    print(" 颜色反   -> 去掉 self.cmd(0x21) 那行 (INVON)")
    print(" 画面偏移 -> 调 self.xoff / self.yoff")
    print(" 花屏     -> SPI_FREQ 降到 10000000")
    print("=" * 46)


main()
