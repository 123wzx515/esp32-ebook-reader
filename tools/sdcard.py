# sdcard.py —— SD 卡 SPI 驱动 (MicroPython)
#
# 放哪里: 板子内部 flash 的根目录(和 main.py 同级), 或 /lib/ 下, 文件名必须是 sdcard.py
#         *** 不能放在 SD 卡里 *** —— 因为要先有它才能挂载 SD 卡
#
# 用法(和官方 micropython-lib 的 sdcard.py 一样):
#     import sdcard, os
#     sd = sdcard.SDCard(spi, cs_pin)
#     os.mount(os.VfsFat(sd), "/sd")
#
# 说明: 这是官方驱动 drivers/sdcard/sdcard.py 的精简等价版,
#       只实现 VfsFat 需要的 readblocks/writeblocks(以及内部分块读写),
#       兼容 readblocks(block, buf) 和 readblocks(block, buf, offset) 两种调用。
#       如果它初始化失败, 请换回你旧项目里那份 sdcard.py(和固件版本最匹配)。
#
# 协议: SPI mode 0, 初始化 100kHz -> 正常 1.32MHz(可用 baudrate 参数改)

import time

_CMD_TIMEOUT = 100

_R1_IDLE_STATE = 0x01
_R1_ILLEGAL_COMMAND = 0x04
_TOKEN_READ = 0xFE
_TOKEN_START_MULTI = 0xFC
_TOKEN_STOP_TRAN = 0xFD


class SDCard:
    def __init__(self, spi, cs, baudrate=1320000):
        self.spi = spi
        self.cs = cs
        self.baudrate = baudrate

        self.cmdbuf = bytearray(6)
        self.dummybuf = bytearray(512)
        self.tokenbuf = bytearray(1)
        for i in range(512):
            self.dummybuf[i] = 0xFF
        self.dummybuf_memoryview = memoryview(self.dummybuf)

        self.sectors = 0
        self.cdv = 1                  # 1 = 按块寻址(SDHC/SDXC), 512 = 按字节寻址(SDSC)

        self.init_card(baudrate)

    # ---------------- 底层 ----------------
    def init_spi(self, baudrate):
        try:
            master = self.spi.MASTER        # pyboard 之类需要显式 mode
        except AttributeError:
            # ESP32/ESP8266: 不需要 mode
            self.spi.init(baudrate=baudrate, phase=0, polarity=0)
        else:
            self.spi.init(mode=master, baudrate=baudrate, phase=0, polarity=0)

    def cmd(self, cmd, arg, crc, final=0, release=True, skip1=False):
        """发一条命令, 返回 R1 响应; -1 表示超时"""
        cs = self.cs
        spi = self.spi
        cs(0)
        buf = self.cmdbuf
        buf[0] = 0x40 | cmd
        buf[1] = (arg >> 24) & 0xFF
        buf[2] = (arg >> 16) & 0xFF
        buf[3] = (arg >> 8) & 0xFF
        buf[4] = arg & 0xFF
        buf[5] = crc
        spi.write(buf)
        if skip1:
            spi.readinto(self.tokenbuf, 0xFF)
        # 等 R1 (最高位为 0 表示有效)
        for _ in range(_CMD_TIMEOUT):
            spi.readinto(self.tokenbuf, 0xFF)
            response = self.tokenbuf[0]
            if not (response & 0x80):
                for _ in range(final):
                    spi.write(b'\xff')
                if release:
                    cs(1)
                    spi.write(b'\xff')
                return response
        cs(1)
        spi.write(b'\xff')
        return -1

    def readinto(self, buf):
        """读一个数据块(token 之后的 512 字节)"""
        # 等数据 token
        for _ in range(_CMD_TIMEOUT):
            self.spi.readinto(self.tokenbuf, 0xFF)
            if self.tokenbuf[0] == _TOKEN_READ:
                break
        else:
            self.cs(1)
            raise OSError("timeout waiting for read token")
        self.spi.readinto(buf)
        # 读掉 2 字节 CRC
        self.spi.readinto(self.tokenbuf, 0xFF)
        self.spi.readinto(self.tokenbuf, 0xFF)

    def _write_block_data(self, token, mv):
        """发数据 token + 数据 + CRC, 然后读数据响应并等卡忙完(标准 SD 时序)"""
        spi = self.spi
        spi.write(bytes([token]))
        spi.write(mv)
        spi.write(b'\xff\xff')                 # CRC 占位(SPI 模式下卡不校验)
        # 1) 数据响应 token: 不是 0xFF 就是响应
        for _ in range(_CMD_TIMEOUT):
            spi.readinto(self.tokenbuf, 0xFF)
            r = self.tokenbuf[0]
            if r != 0xFF:
                break
        # 2) 等卡忙完: 卡把 MISO 拉低(0x00), 恢复 0xFF 表示写完
        for _ in range(_CMD_TIMEOUT):
            spi.readinto(self.tokenbuf, 0xFF)
            if self.tokenbuf[0] == 0xFF:
                return
        self.cs(1)
        raise OSError("timeout waiting for write to finish")

    # ---------------- 初始化 ----------------
    def init_card(self, baudrate):
        # CS 拉高, 低速
        try:
            self.cs.init(self.cs.OUT, value=1)
        except Exception:
            self.cs(1)
        self.init_spi(100000)

        # 先给至少 74 个时钟, CS 高
        for _ in range(10):
            self.spi.write(b'\xff')

        # CMD0: 复位(最多试 5 次), 期望 R1_IDLE_STATE
        ok = False
        for _ in range(5):
            if self.cmd(0, 0, 0x95) == _R1_IDLE_STATE:
                ok = True
                break
        if not ok:
            raise OSError("no SD card")

        # CMD8: 判断版本
        r = self.cmd(8, 0x01AA, 0x87, 4)
        if r == _R1_IDLE_STATE:
            self.init_card_v2()
        elif r == (_R1_IDLE_STATE | _R1_ILLEGAL_COMMAND):
            self.init_card_v1()
        else:
            raise OSError("couldn't determine SD card version")

        # CMD9: 读 CSD, 算容量
        if self.cmd(9, 0, 0, 0, False) != 0:
            raise OSError("no response from SD card")
        csd = bytearray(16)
        self.readinto(csd)
        if csd[0] & 0xC0 == 0x40:               # CSD 2.0
            self.sectors = ((csd[8] << 8 | csd[9]) + 1) * 1024
        elif csd[0] & 0xC0 == 0x00:             # CSD 1.0 (<=2GB)
            c_size = (csd[6] & 0x03) << 10 | csd[7] << 2 | csd[8] >> 6
            c_size_mult = (csd[9] & 0x03) << 1 | csd[10] >> 7
            read_bl_len = csd[5] & 0x0F
            capacity = c_size + 1
            capacity *= 1 << (c_size_mult + 2)
            capacity *= 1 << read_bl_len
            self.sectors = capacity // 512
        else:
            raise OSError("SD card CSD format not supported")

        # CMD16: 数据块固定 512 字节
        if self.cmd(16, 512, 0) != 0:
            raise OSError("can't set 512 block size")

        # 初始化完成, 提速
        self.init_spi(baudrate)

    def init_card_v1(self):
        for _ in range(_CMD_TIMEOUT):
            time.sleep_ms(50)
            self.cmd(55, 0, 0)
            if self.cmd(41, 0, 0) == 0:
                self.cdv = 512              # 按字节寻址
                return
        raise OSError("timeout waiting for v1 card")

    def init_card_v2(self):
        for _ in range(_CMD_TIMEOUT):
            time.sleep_ms(50)
            self.cmd(58, 0, 0, 4)
            self.cmd(55, 0, 0)
            if self.cmd(41, 0x40000000, 0) == 0:
                self.cmd(58, 0, 0, -4)      # 4 字节响应, 负值表示保留首字节
                ocr = self.tokenbuf[0]
                if not (ocr & 0x40):
                    self.cdv = 512          # SDSC: 按字节寻址
                else:
                    self.cdv = 1            # SDHC/SDXC: 按块寻址
                return
        raise OSError("timeout waiting for v2 card")

    # ---------------- 块读写 ----------------
    def readblocks(self, block_num, buf, offset=0):
        nblocks = len(buf) // 512
        mv = memoryview(buf)
        if nblocks < 1 or len(buf) % 512 != 0:
            raise ValueError("buffer must be a multiple of 512 bytes")
        if nblocks == 1:
            # CMD17: 读单块
            if self.cmd(17, block_num * self.cdv, 0) != 0:
                raise OSError("readblocks: CMD17 failed")
            self.readinto(buf)
        else:
            # CMD18: 读多块
            if self.cmd(18, block_num * self.cdv, 0) != 0:
                raise OSError("readblocks: CMD18 failed")
            for i in range(nblocks):
                self.readinto(mv[i * 512:(i + 1) * 512])
            # CMD12: 停止传输
            self.cmd(12, 0, 0xFF, release=True, skip1=True)

    def writeblocks(self, block_num, buf, offset=0):
        nblocks = len(buf) // 512
        mv = memoryview(buf)
        if nblocks < 1 or len(buf) % 512 != 0:
            raise ValueError("buffer must be a multiple of 512 bytes")
        if nblocks == 1:
            # CMD24: 写单块
            if self.cmd(24, block_num * self.cdv, 0) != 0:
                raise OSError("writeblocks: CMD24 failed")
            self._write_block_data(_TOKEN_READ, mv)
            # 结束: CS 拉高 + 一个时钟
            self.cs(1)
            self.spi.write(b'\xff')
        else:
            # CMD25: 写多块
            if self.cmd(25, block_num * self.cdv, 0) != 0:
                raise OSError("writeblocks: CMD25 failed")
            for i in range(nblocks):
                self._write_block_data(_TOKEN_START_MULTI, mv[i * 512:(i + 1) * 512])
            # CMD12: 停止多块写
            self.cmd(12, 0, 0xFF, release=True, skip1=True)
            # 卡写完之后会忙一阵, 给它时间并清掉尾字节
            for _ in range(_CMD_TIMEOUT):
                self.spi.readinto(self.tokenbuf, 0xFF)
                if self.tokenbuf[0] == 0xFF:
                    break
            self.cs(1)
            self.spi.write(b'\xff')
