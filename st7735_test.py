# -*- coding: utf-8 -*-
# =====================================================================
#  st7735_test.py —— ST7735S 128x160 TFT 点亮测试 (ESP32 原版, 独立运行)
#
#  不依赖 SD 卡、不依赖项目里的其它模块, 不能和电子书程序同时跑。
#
#  接线(按你给的):
#      TFT GND  -> GND
#      TFT VCC  -> 3V3
#      TFT SCL  -> GPIO 15   (SPI 时钟)
#      TFT SDA  -> GPIO  2   (SPI 数据 MOSI)
#      TFT RES  -> GPIO  4   (复位)
#      TFT DC   -> GPIO  5   (数据/命令选择)
#      TFT CS   -> GPIO 19   (片选)
#      TFT BLK  -> GPIO 21   (背光)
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
CS_PIN   = 19         # 片选      (D19)
BLK_PIN  = 21         # 背光      (D21)
SPI_ID   = 1          # ESP32 原版用 SPI(1)
SPI_FREQ = 20000000   # 20MHz; 花屏就降到 10000000 或 4000000

W = 128
H = 160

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


# =====================================================================
#  ST7735 驱动
# =====================================================================
class ST7735:
    def __init__(self, spi, cs, dc, rst, w=W, h=H):
        self.spi = spi
        self.cs = cs
        self.dc = dc
        self.rst = rst
        self.w = w
        self.h = h
        # ST7735 显存是 132x162, 屏 128x160 在中间, 有偏移
        self.xoff = 0
        self.yoff = 0
        self._init()

    def cmd(self, c):
        self.dc(0)
        self.cs(0)
        self.spi.write(bytes([c]))
        self.cs(1)

    def data(self, d):
        self.dc(1)
        self.cs(0)
        self.spi.write(d if isinstance(d, (bytes, bytearray)) else bytes([d]))
        self.cs(1)

    def _init(self):
        # ---- 硬复位 ----
        self.rst(1)
        time.sleep_ms(20)
        self.rst(0)
        time.sleep_ms(20)
        self.rst(1)
        time.sleep_ms(120)

        # ---- 初始化序列 ----
        self.cmd(0x01)            # SWRESET 软件复位
        time.sleep_ms(150)
        self.cmd(0x11)            # SLPOUT 退出睡眠
        time.sleep_ms(120)

        self.cmd(0xB1)            # FRMCTR1 帧率
        self.data(bytes([0x01, 0x2C, 0x2D]))
        self.cmd(0xB2)            # FRMCTR2
        self.data(bytes([0x01, 0x2C, 0x2D]))
        self.cmd(0xB3)            # FRMCTR3
        self.data(bytes([0x01, 0x2C, 0x2D, 0x01, 0x2C, 0x2D]))

        self.cmd(0xB4)            # INVCTR 反显控制
        self.data(bytes([0x07]))

        self.cmd(0xC0)            # PWCTR1 电源
        self.data(bytes([0xA2, 0x02, 0x84]))
        self.cmd(0xC1)            # PWCTR2
        self.data(bytes([0xC5]))
        self.cmd(0xC2)            # PWCTR3
        self.data(bytes([0x0A, 0x00]))
        self.cmd(0xC3)            # PWCTR4
        self.data(bytes([0x8A, 0x2A]))
        self.cmd(0xC4)            # PWCTR5
        self.data(bytes([0x8A, 0xEE]))

        self.cmd(0xC5)            # VMCTR1 VCOM
        self.data(bytes([0x0E]))

        self.cmd(0x20)            # INVOFF
        self.cmd(0x36)            # MADCTL 扫描方向
        self.data(bytes([0xC8]))  # 横屏/竖屏方向; 显示乱了改 0xA8/0x08/0xC0

        self.cmd(0x3A)            # COLMOD 颜色模式
        self.data(bytes([0x05]))  # 05 = 16bit RGB565

        self.cmd(0x2A)            # CASET 列范围
        self.data(bytes([0x00, 0x00, 0x00, 0x83]))   # 0..131
        self.cmd(0x2B)            # RASET 行范围
        self.data(bytes([0x00, 0x00, 0x00, 0xA1]))   # 0..161

        self.cmd(0xE0)            # GMCTRP1 正极性 Gamma
        self.data(bytes([0x02, 0x1c, 0x07, 0x12, 0x37, 0x32, 0x29, 0x2d,
                         0x29, 0x25, 0x2B, 0x39, 0x00, 0x01, 0x03, 0x10]))
        self.cmd(0xE1)            # GMCTRN1 负极性 Gamma
        self.data(bytes([0x03, 0x1d, 0x07, 0x06, 0x2E, 0x2C, 0x29, 0x2D,
                         0x2E, 0x2E, 0x37, 0x3F, 0x00, 0x00, 0x02, 0x10]))

        self.cmd(0x13)            # NORON 普通显示模式
        time.sleep_ms(10)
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
        # 一行像素 = w 个 16bit 值
        row = bytes([hi, lo]) * w
        total = w * h
        self.dc(1)
        self.cs(0)
        if w == self.w:
            # 整行宽: 直接重复发同一行, 最快
            left = h
            while left > 0:
                self.spi.write(row)
                left -= 1
                total -= w
        else:
            # 窄条: 按行拼块发送, 一块最多 512 个像素
            per = 512 // w if w < 512 else 1
            if per < 1:
                per = 1
            while total > 0:
                n = per if total >= per * w else (total // w)
                if n < 1:
                    n = 1
                self.spi.write(row * n if n > 1 else row)
                total -= n * w
        self.cs(1)

    def fill(self, color):
        self.fill_rect(0, 0, self.w, self.h, color)

    # ---- 画点(慢, 只用于少量绘制) ----
    def blit_rows(self, x, y, w, h, rows):
        """逐行发送已经拼好的像素数据(每行 w*2 字节)"""
        if w <= 0 or h <= 0:
            return
        self._set_window(x, y, x + w - 1, y + h - 1)
        self.dc(1)
        self.cs(0)
        for r in rows:
            self.spi.write(r)
        self.cs(1)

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
    """8x8 字模取点: 第 col 列那一字节的第 row 位"""
    if col < 0 or col > 7 or row < 0 or row > 7:
        return 0
    return (g[col] >> row) & 1


def draw_text(tft, x, y, s, color, bg, scale=1):
    """画一串 8x8 字符。整块拼好后一次发送, 比逐点画快几十倍。

       返回结束的 x 坐标。"""
    n = len(s)
    if n == 0:
        return x
    cw = 8 * scale                 # 每个字符宽
    tw = n * cw
    th = 8 * scale
    # 裁到屏幕内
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
        # 这一行对应字模的第几行
        gy = (py - y) // scale
        buf = bytearray()
        for px in range(x0, x1):
            gx = px - x
            ci = gx // cw                 # 第几个字符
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
    print(" ST7735S 128x160 TFT test")
    print(" SCL=%d SDA=%d RST=%d DC=%d CS=%d BLK=%d"
          % (SCL_PIN, SDA_PIN, RST_PIN, DC_PIN, CS_PIN, BLK_PIN))
    print("=" * 46)

    # ---- 建总线 ----
    spi = SPI(SPI_ID, baudrate=SPI_FREQ, polarity=0, phase=0,
              sck=Pin(SCL_PIN), mosi=Pin(SDA_PIN))
    print("SPI(%d) @ %d Hz" % (SPI_ID, SPI_FREQ))

    cs = Pin(CS_PIN, Pin.OUT, value=1)
    dc = Pin(DC_PIN, Pin.OUT, value=1)
    rst = Pin(RST_PIN, Pin.OUT, value=1)

    # ---- 背光: 先关再开, 用肉眼确认背光脚有效 ----
    blk = Pin(BLK_PIN, Pin.OUT, value=1)
    print("[backlight] off")
    blk(1)          # 大多数模块是低电平亮; 如果这段屏幕反而亮了, 说明是高电平亮
    time.sleep_ms(400)
    print("[backlight] on")
    blk(0)
    time.sleep_ms(200)

    # ---- 初始化 ----
    print("[init] resetting panel...")
    tft = ST7735(spi, cs, dc, rst)
    print("[init] ok")

    # ---- 1. 三原色轮换(查接线/颜色通道) ----
    print("[1/7] red / green / blue")
    for name, c in (("RED", RED), ("GREEN", GREEN), ("BLUE", BLUE)):
        tft.fill(c)
        time.sleep_ms(500)
        print("   " + name)

    # ---- 2. 白/黑 ----
    print("[2/7] white / black")
    tft.fill(WHITE)
    time.sleep_ms(400)
    tft.fill(BLACK)
    time.sleep_ms(200)

    # ---- 3. 边框 + 文字 ----
    print("[3/7] border + text")
    tft.frame(WHITE)
    draw_text(tft, 8, 20, "ST7735S", YELLOW, BLACK)
    draw_text(tft, 8, 34, "128x160", CYAN, BLACK)
    draw_text(tft, 8, 48, "16bit RGB", GREEN, BLACK)
    time.sleep_ms(1000)

    # ---- 4. 色彩梯度条 ----
    print("[4/7] color bars")
    colors = [RED, ORANGE, YELLOW, GREEN, CYAN, BLUE, MAGENTA, GRAY]
    bw = W // len(colors)
    y = 70
    for i, c in enumerate(colors):
        tft.fill_rect(i * bw, y, bw, 30, c)
    tft.fill_rect(W - bw, y, bw, 30, WHITE)
    time.sleep_ms(800)

    # ---- 5. 像素对齐棋盘 ----
    print("[5/7] checkerboard")
    tft.fill(BLACK)
    for yy in range(0, H, 8):
        for xx in range(0, W, 8):
            if ((xx >> 3) + (yy >> 3)) & 1:
                tft.fill_rect(xx, yy, 8, 8, GRAY)
    time.sleep_ms(1000)

    # ---- 6. 逐行刷新测速 ----
    print("[6/7] speed test")
    t0 = time.ticks_ms()
    tft.fill(BLUE)
    t1 = time.ticks_ms()
    print("   full screen fill: %dms" % time.ticks_diff(t1, t0))

    t0 = time.ticks_ms()
    for i in range(10):
        tft.fill_rect(0, i * 16, W, 16, RED if i & 1 else GREEN)
    t1 = time.ticks_ms()
    print("   10 x 16px rows: %dms" % time.ticks_diff(t1, t0))
    time.sleep_ms(500)

    # ---- 7. 收尾 ----
    print("[7/7] done screen")
    tft.fill(BLACK)
    draw_text(tft, 8, 30, "TFT OK", GREEN, BLACK, 2)
    draw_text(tft, 8, 60, "128x160", WHITE, BLACK)
    draw_text(tft, 8, 76, "ST7735S", CYAN, BLACK)
    draw_text(tft, 8, 100, "BLK=GPIO%d" % BLK_PIN, GRAY, BLACK)

    print("")
    print("=" * 46)
    print(" DONE")
    print(" 全黑      -> 背光脚: 把 blk(1)/blk(0) 两行对调")
    print(" 颜色反    -> MADCTL 0xC8 改成 0x08")
    print(" 画面偏移  -> 调 self.xoff / self.yoff")
    print(" 花屏      -> SPI_FREQ 降到 10000000")
    print(" 上下颠倒  -> MADCTL 0xC8 改成 0xA8")
    print("=" * 46)


main()
