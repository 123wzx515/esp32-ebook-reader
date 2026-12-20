# -*- coding: utf-8 -*-
# =====================================================================
#  test_oled.py —— 1.33" OLED (128x64) 点亮测试
#
#  用途: 验证接线对不对、驱动芯片是 SH1106 还是 SSD1306、屏有没有坏点。
#  这个文件是**独立**的, 不依赖 cfg.py / disp.py, 传上板子直接 F5 运行。
#
#  默认接法(经典 ESP32):
#      OLED VCC -> 3V3
#      OLED GND -> GND
#      OLED SCL -> GPIO 21
#      OLED SDA -> GPIO 13
#
#  换引脚/换驱动就改下面这三个常量。
# =====================================================================

# ---------------- 可改的配置 ----------------
SCL_PIN  = 21        # I2C 时钟脚
SDA_PIN  = 13        # I2C 数据脚
I2C_FREQ = 400000    # 花屏/接不通就降到 100000
DRIVER   = "sh1106"  # "sh1106" 或 "ssd1306"; 只亮半屏就换另一个试
ADDR     = 0x3C      # 0x3C 或 0x3D; 设成 None 则自动扫描

W = 128
H = 64


# =====================================================================
#  I2C 扫描: 先把"硬件通不通"这件事查清楚, 再谈显示
# =====================================================================
def scan_i2c(i2c):
    found = []
    for a in range(0x08, 0x78):
        try:
            i2c.readfrom(a, 1)
            found.append(a)
        except Exception:
            pass
    return found


# =====================================================================
#  驱动: SH1106 和 SSD1306 命令大部分相同, 区别在显存寻址
#    SH1106  132 列, 要手动 set page + 列地址(两次), 且列有偏移
#    SSD1306 128 列, 支持 0x21/0x22 设置窗口后连续写
# =====================================================================
class OLED:
    def __init__(self, i2c, addr, driver="sh1106"):
        self.i2c = i2c
        self.addr = addr
        self.driver = driver
        self.buf = bytearray(W * H // 8)      # 整屏显存 1024 字节
        self.init()

    def cmd(self, *cmds):
        self.i2c.writeto(self.addr, bytes([0x00] + list(cmds)))

    def init(self):
        try:
            self.i2c.writeto(0x00, b"")       # 探一下地址在不在
        except Exception:
            pass
        self.cmd(0xAE)                        # 关显示
        if self.driver == "sh1106":
            self.cmd(0xD5, 0x80)              # 时钟分频
            self.cmd(0xA8, 0x3F)              # 多路复用 64
            self.cmd(0xD3, 0x00)              # 显示偏移
            self.cmd(0x40)                    # 起始行 0
            self.cmd(0xAD, 0x8B)              # SH1106 内部 DC-DC 开(SSD1306 没有这条)
            self.cmd(0xA1)                    # 段重映射(左右方向)
            self.cmd(0xC8)                    # 扫描方向(上下方向)
            self.cmd(0xDA, 0x12)              # COM 引脚配置
            self.cmd(0x81, 0xCF)              # 对比度
            self.cmd(0xD9, 0x1F)              # 预充电周期
            self.cmd(0xDB, 0x40)              # VCOMH
            self.cmd(0xA4)                    # 输出跟随显存
            self.cmd(0xA6)                    # 正常显示(非反白)
        else:
            self.cmd(0xD5, 0xF0)
            self.cmd(0xA8, 0x3F)
            self.cmd(0xD3, 0x00)
            self.cmd(0x40)
            self.cmd(0x8D, 0x14)              # 电荷泵开(SSD1306 必须)
            self.cmd(0x20, 0x00)              # 水平寻址模式
            self.cmd(0xA1)
            self.cmd(0xC8)
            self.cmd(0xDA, 0x12)
            self.cmd(0x81, 0xCF)
            self.cmd(0xD9, 0xF1)
            self.cmd(0xDB, 0x40)
            self.cmd(0xA4)
            self.cmd(0xA6)
        self.cmd(0xAF)                        # 开显示

    def show(self):
        """把 buf 整屏刷到屏幕上"""
        b = self.buf
        if self.driver == "sh1106":
            # SH1106: 逐页写, 每页设列地址(132 列, 屏在中间, 偏移 2)
            for page in range(8):
                self.cmd(0xB0 + page, 0x02, 0x10)
                o = page * W
                self.i2c.writeto(self.addr, bytes([0x40]) + b[o:o + W])
        else:
            # SSD1306: 设窗口后一次写完
            self.cmd(0x21, 0, W - 1)
            self.cmd(0x22, 0, 7)
            self.i2c.writeto(self.addr, bytes([0x40]) + b)

    def fill(self, on):
        v = 0xFF if on else 0x00
        for i in range(len(self.buf)):
            self.buf[i] = v

    def pixel(self, x, y, on=1):
        if x < 0 or x >= W or y < 0 or y >= H:
            return
        i = (y >> 3) * W + x
        m = 1 << (y & 7)
        if on:
            self.buf[i] |= m
        else:
            self.buf[i] &= ~m

    def hline(self, x, y, w, on=1):
        for i in range(w):
            self.pixel(x + i, y, on)

    def rect(self, x, y, w, h, on=1):
        for i in range(w):
            self.pixel(x + i, y, on)
            self.pixel(x + i, y + h - 1, on)
        for i in range(h):
            self.pixel(x, y + i, on)
            self.pixel(x + w - 1, y + i, on)

    def fillrect(self, x, y, w, h, on=1):
        for j in range(h):
            for i in range(w):
                self.pixel(x + i, y + j, on)


# =====================================================================
#  8x8 ASCII 字库(只含测试用的那几十个字符, 省内存)
#    每个字 8 字节, 每字节一列, 低位在上
# =====================================================================
FONT8 = {
    ' ': (0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00),
    'O': (0x3C, 0x42, 0x42, 0x42, 0x42, 0x42, 0x3C, 0x00),
    'K': (0x7E, 0x08, 0x08, 0x14, 0x22, 0x41, 0x00, 0x00),
    'L': (0x7E, 0x40, 0x40, 0x40, 0x40, 0x40, 0x40, 0x00),
    'E': (0x7E, 0x48, 0x48, 0x48, 0x48, 0x48, 0x42, 0x00),
    'D': (0x7C, 0x42, 0x42, 0x42, 0x42, 0x42, 0x7C, 0x00),
    'S': (0x3C, 0x42, 0x40, 0x3C, 0x02, 0x42, 0x3C, 0x00),
    'P': (0x7C, 0x42, 0x42, 0x7C, 0x40, 0x40, 0x40, 0x00),
    '3': (0x3C, 0x42, 0x42, 0x1C, 0x02, 0x42, 0x3C, 0x00),
    '2': (0x3C, 0x42, 0x42, 0x0C, 0x30, 0x40, 0x7E, 0x00),
    '0': (0x3C, 0x42, 0x46, 0x4A, 0x52, 0x62, 0x3C, 0x00),
    'A': (0x18, 0x24, 0x42, 0x42, 0x7E, 0x42, 0x42, 0x00),
    'I': (0x3C, 0x18, 0x18, 0x18, 0x18, 0x18, 0x3C, 0x00),
    'N': (0x42, 0x62, 0x52, 0x4A, 0x46, 0x42, 0x42, 0x00),
    'G': (0x3C, 0x42, 0x40, 0x4E, 0x42, 0x42, 0x3C, 0x00),
    'T': (0x7E, 0x18, 0x18, 0x18, 0x18, 0x18, 0x18, 0x00),
    'R': (0x7C, 0x42, 0x42, 0x7C, 0x48, 0x44, 0x42, 0x00),
    '?': (0x3C, 0x42, 0x02, 0x04, 0x08, 0x00, 0x08, 0x00),
    ':': (0x00, 0x00, 0x24, 0x00, 0x00, 0x24, 0x00, 0x00),
    '.': (0x00, 0x00, 0x00, 0x00, 0x00, 0x18, 0x18, 0x00),
    '%': (0x62, 0x64, 0x04, 0x08, 0x10, 0x26, 0x46, 0x00),
    '-': (0x00, 0x00, 0x00, 0x7E, 0x00, 0x00, 0x00, 0x00),
    '/': (0x00, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x00),
}


def text(oled, x, y, s, scale=1):
    """在 (x,y) 画一行 8x8 文字; scale=2 就是放大一倍"""
    cx = x
    for ch in s:
        g = FONT8.get(ch)
        if g is None:
            g = FONT8['?']
        for col in range(8):
            bits = g[col]
            for row in range(8):
                if bits & (1 << row):
                    if scale == 1:
                        oled.pixel(cx + col, y + row, 1)
                    else:
                        oled.fillrect(cx + col * scale, y + row * scale, scale, scale, 1)
        cx += 8 * scale
    return cx


# =====================================================================
#  中文: 板子根目录或 SD 卡上有 HZK16 就能画汉字
# =====================================================================
def find_hzk():
    for p in ("/HZK16", "/sd/HZK16"):
        try:
            import os
            os.stat(p)
            return p
        except Exception:
            pass
    return None


def draw_hz(oled, x, y, gb1, gb2, hzk_file):
    """画一个 16x16 汉字; gb1/gb2 是 GB2312 的两个字节"""
    if hzk_file is None:
        return x
    # 汉字的区号和位号都从 0xA1 开始, 每区 94 个字, 每字 32 字节
    # GB2312 的合法区号是 0xA1~0xF7(区 0~86), 位号 0xA1~0xFE(位 0~93)
    zone = gb1 - 0xA1
    pos = gb2 - 0xA1
    if zone < 0 or zone > 0xF7 - 0xA1 or pos < 0 or pos > 0xFE - 0xA1:
        return x
    off = (zone * 94 + pos) * 32
    try:
        hzk_file.seek(off)
        data = hzk_file.read(32)
    except Exception:
        return x
    if len(data) < 32:
        return x
    # 16x16 点阵: 每行 2 字节, 共 16 行, 高位在左
    for row in range(16):
        hi = data[row * 2]
        lo = data[row * 2 + 1]
        for col in range(8):
            if hi & (0x80 >> col):
                oled.pixel(x + col, y + row, 1)
            if lo & (0x80 >> col):
                oled.pixel(x + 8 + col, y + row, 1)
    return x + 16


# =====================================================================
#  主流程
# =====================================================================
def main():
    from machine import Pin, I2C, SoftI2C
    import time

    print("=" * 46)
    print(" 1.33\" OLED (128x64) test")
    print(" SCL=GPIO%d  SDA=GPIO%d  freq=%d" % (SCL_PIN, SDA_PIN, I2C_FREQ))
    print("=" * 46)

    # ---- 1. 建 I2C 总线 ----
    i2c = None
    try:
        i2c = I2C(0, scl=Pin(SCL_PIN), sda=Pin(SDA_PIN), freq=I2C_FREQ)
        print("hardware I2C ok")
    except Exception as e:
        print("hardware I2C failed (%r), trying SoftI2C" % (e,))
        i2c = SoftI2C(scl=Pin(SCL_PIN), sda=Pin(SDA_PIN), freq=I2C_FREQ)

    # ---- 2. 扫地址 ----
    found = scan_i2c(i2c)
    print("I2C scan -> %s" % (["0x%02X" % a for a in found],))
    if not found:
        print("")
        print("!! no I2C device found")
        print("   检查: VCC=3.3V / GND / SCL=GPIO%d / SDA=GPIO%d" % (SCL_PIN, SDA_PIN))
        print("   SDA 和 SCL 接反了最常见, 对调试试")
        return

    addr = ADDR
    if addr is None or addr not in found:
        # 优先 0x3C/0x3D, 否则用扫到的第一个
        addr = 0x3C if 0x3C in found else (0x3D if 0x3D in found else found[0])
    print("using address 0x%02X" % addr)

    # ---- 3. 初始化 ----
    oled = OLED(i2c, addr, DRIVER)
    print("init as %s" % DRIVER)

    # ---- 4. 全屏点亮(检查坏点) ----
    print("step 1: fill all on (check for dead pixels)")
    oled.fill(1)
    oled.show()
    time.sleep_ms(700)
    oled.fill(0)
    oled.show()
    time.sleep_ms(300)

    # ---- 5. 大字英文 ----
    print("step 2: big text")
    text(oled, 6, 4, "OLED", 3)
    text(oled, 6, 32, "OK 128x64", 1)
    oled.show()
    time.sleep_ms(900)

    # ---- 6. 中文 ----
    hzk_path = find_hzk()
    print("HZK16 -> %s" % hzk_path)
    if hzk_path:
        print("step 3: chinese")
        oled.fill(0)
        hzk = open(hzk_path, "rb")
        try:
            x = 8
            for pair in ((0xC4, 0xE3), (0xBA, 0xC3), (0x20, 0x20),
                         (0x45, 0x53), (0x50, 0x33), (0x32, 0x20)):
                if pair[0] == 0x20:
                    x += 8
                elif pair[0] < 0x80:
                    x = text(oled, x, 24, chr(pair[0]), 1)
                else:
                    x = draw_hz(oled, x, 24, pair[0], pair[1], hzk)
        finally:
            hzk.close()
        oled.show()
        time.sleep_ms(900)
    else:
        print("step 3: skip chinese (no HZK16 found at / or /sd)")

    # ---- 7. 进度条 ----
    print("step 4: progress bar")
    for pct in range(0, 101, 10):
        oled.fill(0)
        text(oled, 0, 0, "Loading %d%%" % pct, 1)
        oled.rect(4, 20, 120, 14, 1)
        inner = 116 * pct // 100
        if inner > 0:
            oled.fillrect(6, 22, inner, 10, 1)
        oled.show()
        time.sleep_ms(120)

    # ---- 8. 棋盘格(查像素对齐) ----
    print("step 5: checkerboard")
    oled.fill(0)
    for y in range(0, H, 8):
        for x in range(0, W, 8):
            if ((x >> 3) + (y >> 3)) & 1:
                oled.fillrect(x, y, 8, 8, 1)
    oled.show()
    time.sleep_ms(1200)

    # ---- 9. 收尾画面 ----
    oled.fill(0)
    text(oled, 16, 8, "128x64 OK", 1)
    text(oled, 8, 24, "ADDR 0x%02X" % addr, 1)
    text(oled, 8, 40, DRIVER.upper(), 1)
    oled.show()

    print("")
    print("=" * 46)
    print(" DONE")
    print(" If the screen stayed black:   try DRIVER='ssd1306'")
    print(" If only top half shows:       it IS sh1106, but column offset off")
    print(" If snow/garbage:              set I2C_FREQ=100000")
    print("=" * 46)


main()
