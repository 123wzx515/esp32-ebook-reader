# -*- coding: utf-8 -*-
# =====================================================================
#  test_sdcard.py —— 单独测 SD 卡(不碰屏幕/字库/按键, 但会打印到 REPL)
#
#  怎么用
#    1. 板子上要有: cfg.py、sdcard.py、test_sdcard.py
#    2. Thonny 里打开 test_sdcard.py, 点"运行"(或 Shell 里 import test_sdcard)
#    3. 它会依次做:
#         建 SPI 总线 -> 初始化卡 -> 挂载 -> 列目录 -> 读文件 -> 写文件 -> 测速
#       每一步打印通过/失败, 最后给一段"结论 + 建议"
#
#  看什么
#    * 扇区读延迟(glyph 那行): 正常卡 0.1~1ms; 10ms 以上就是卡本身的问题
#    * 列目录耗时: 你的根目录如果有几千个"删空的条目", 这里会明显变慢
#    * 写文件: 失败的话主程序存进度/索引缓存也会失败
# =====================================================================

import os
import time

import cfg
from machine import Pin, SPI, SoftSPI

try:
    import sdcard
except ImportError:
    sdcard = None


def _make_bus():
    """和主程序完全一致的建总线方式(shared / hw / soft)"""
    if cfg.SD_BUS == "shared":
        try:
            kw = dict(baudrate=400000, polarity=0, phase=0,
                      sck=Pin(cfg.TFT_PIN_SCK), mosi=Pin(cfg.TFT_PIN_MOSI),
                      miso=Pin(cfg.SD_PIN_MISO))
            bus = SPI(cfg.TFT_SPI_ID, **kw)
            print("总线: 与屏幕共用  SPI(%d)  SCK=%d MOSI=%d MISO=%d  初始化 400kHz"
                  % (cfg.TFT_SPI_ID, cfg.TFT_PIN_SCK, cfg.TFT_PIN_MOSI, cfg.SD_PIN_MISO))
            return bus, True
        except Exception as e:
            print("共用 SPI 失败:", repr(e))
    elif cfg.SD_BUS == "hw":
        try:
            bus = SPI(cfg.SD_SPI_ID, baudrate=400000, polarity=0, phase=0,
                      sck=Pin(cfg.SD_PIN_SCK), mosi=Pin(cfg.SD_PIN_MOSI),
                      miso=Pin(cfg.SD_PIN_MISO))
            print("总线: 独立硬件 SPI(%d)  SCK=%d MOSI=%d MISO=%d"
                  % (cfg.SD_SPI_ID, cfg.SD_PIN_SCK, cfg.SD_PIN_MOSI, cfg.SD_PIN_MISO))
            return bus, True
        except Exception as e:
            print("硬件 SPI 失败, 用软件 SPI:", repr(e))
    bus = SoftSPI(baudrate=400000, polarity=0, phase=0,
                  sck=Pin(cfg.SD_PIN_SCK), mosi=Pin(cfg.SD_PIN_MOSI),
                  miso=Pin(cfg.SD_PIN_MISO))
    print("总线: 软件 SPI  SCK=%d MOSI=%d MISO=%d  (慢, 只用来排查)"
          % (cfg.SD_PIN_SCK, cfg.SD_PIN_MOSI, cfg.SD_PIN_MISO))
    return bus, False


def _speed_up(bus, shared_hw):
    """挂载完成后提速(和主程序一致: shared 模式跟屏幕时钟走)"""
    try:
        if shared_hw:
            bus.init(baudrate=cfg.TFT_BAUD, polarity=0, phase=0,
                     sck=Pin(cfg.TFT_PIN_SCK), mosi=Pin(cfg.TFT_PIN_MOSI),
                     miso=Pin(cfg.SD_PIN_MISO))
            return cfg.TFT_BAUD
        bus.init(baudrate=cfg.SD_BAUD)
        return cfg.SD_BAUD
    except Exception as e:
        print("提速失败(继续用 400kHz):", repr(e))
        return 400000


def _bench_read(path):
    """顺序读 64KB + 模拟读字模(32 次 32 字节随机读)"""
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
        seq = n * 1000 // (ms * 1024)
        print("  顺序读: %dKB 用 %dms = %dKB/s" % (n // 1024, ms, seq))

        cnt = 32
        t0 = time.ticks_ms()
        for i in range(cnt):
            f.seek((i * 7919 * 32) % size)
            f.read(32)
        ms2 = time.ticks_diff(time.ticks_ms(), t0)
        per = ms2 / float(cnt)
        print("  小块读: %d 次 x 32字节 共 %dms = 每次 %.1fms (读字模就是这个速度)" % (cnt, ms2, per))
        return seq, per
    finally:
        f.close()


def _find_test_file():
    """找一个能读的 .txt(优先根目录)"""
    try:
        for ent in os.ilistdir(cfg.LIB_ROOT):
            nm = ent[0]
            if nm[:1] != '.' and nm.lower().endswith('.txt'):
                return cfg.LIB_ROOT + "/" + nm
    except Exception as e:
        print("  列目录时出错:", repr(e))
    return None


def _fmt_size(n):
    if n >= 1024 * 1024:
        return "%.1fGB" % (n / 1048576.0 / 1024.0)
    return "%.1fMB" % (n / 1048576.0)


def run():
    print("=" * 50)
    print("SD 卡测试   BOARD=%s  SD_BUS=%s" % (cfg.BOARD, cfg.SD_BUS))
    print("挂载点: %s   状态目录: %s" % (cfg.LIB_ROOT, cfg.STATE_DIR))

    if sdcard is None:
        print("!! 缺少 sdcard.py —— 把它放到板子根目录再试")
        return

    # ---------- 1. 建总线 + 初始化卡 ----------
    bus, shared_hw = _make_bus()
    cs = Pin(cfg.SD_PIN_CS, Pin.OUT, value=1)
    print("初始化卡(CS=GPIO%d)..." % cfg.SD_PIN_CS)
    t0 = time.ticks_ms()
    try:
        sd = sdcard.SDCard(bus, cs)
    except Exception as e:
        print("!! 初始化失败:", repr(e))
        print("   查: MISO(GPIO%d) 有没有接 / 卡插好没 / 3.3V 够不够(卡座旁加 10uF)" % cfg.SD_PIN_MISO)
        return
    ms = time.ticks_diff(time.ticks_ms(), t0)
    sectors = getattr(sd, "sectors", 0)
    cdv = getattr(sd, "cdv", 0)
    print("  初始化成功, %dms" % ms)
    if sectors:
        print("  容量: %s (%d 个 512 字节扇区)" % (_fmt_size(sectors * 512), sectors))
    if cdv:
        print("  寻址方式: %s" % ("按块(SDHC/SDXC)" if cdv == 1 else "按字节(SDSC, <=2GB)"))

    # ---------- 2. 提速 + 挂载 ----------
    baud = _speed_up(bus, shared_hw)
    print("  总线提速到 %d" % baud)
    mounted = False
    try:
        os.mount(os.VfsFat(sd), cfg.LIB_ROOT)
        mounted = True
        print("  挂载成功")
    except OSError as e:
        # 软复位后可能已经挂载过了
        try:
            os.stat(cfg.LIB_ROOT)
            print("  已经挂载过了(软复位), 继续")
            mounted = True
        except Exception:
            print("!! 挂载失败:", repr(e))
            return
    if not mounted:
        return

    # ---------- 3. 空间 ----------
    try:
        st = os.statvfs(cfg.LIB_ROOT)
        total = st[0] * st[2]
        free = st[0] * st[3]
        print("  文件系统: 总 %s, 剩 %s" % (_fmt_size(total), _fmt_size(free)))
    except Exception as e:
        print("  statvfs 不可用:", repr(e))

    # ---------- 4. 列目录 ----------
    t0 = time.ticks_ms()
    n = 0
    try:
        for ent in os.ilistdir(cfg.LIB_ROOT):
            n += 1
    except Exception as e:
        print("!! 列目录出错:", repr(e))
        print("   多半是卡上有解不出来的名字(中文卷标/ANSI 中文名)")
        return
    ms = time.ticks_diff(time.ticks_ms(), t0)
    print("  列目录: %d 条, %dms" % (n, ms))
    if ms > 1500:
        print("    ⚠ 太慢了(正常应该几十毫秒)。根目录里如果堆过几千个删空的条目,")
        print("      最快解法是重新格式化卡(FAT32)再把文件拷回来")
    else:
        print("    时间正常")

    # ---------- 5. 读文件 + 测速 ----------
    path = _find_test_file()
    if path is None:
        print("  没有找到 .txt, 跳过读测试")
        seq = per = None
    else:
        print("  读测试用: %s (%d 字节)" % (path, os.stat(path)[6]))
        f = open(path, "rb")
        try:
            head = f.read(64)
        finally:
            f.close()
        gb = 0
        for b in head:
            if b >= 0xA1:
                gb += 1
        print("  开头 64 字节里 GB2312 双字节占 %d 个 -> %s"
              % (gb, "像 GB2312 正文" if gb > 10 else "可能不是 GB2312(会显示乱码)"))
        seq, per = _bench_read(path)

    # ---------- 6. 写文件 ----------
    tmp = cfg.LIB_ROOT + "/_sdtest.tmp"
    data = b"0123456789abcdef" * 256          # 4KB
    ok = False
    try:
        f = open(tmp, "wb")
        try:
            f.write(data)
            f.flush()
        finally:
            f.close()
        f = open(tmp, "rb")
        try:
            back = f.read()
        finally:
            f.close()
        ok = (back == data)
        os.remove(tmp)
    except Exception as e:
        print("!! 写测试失败:", repr(e))
        print("   卡是只读 / 写保护开关拨到了 lock / 卡坏了")
    print("  写 + 读回校验: %s" % ("通过" if ok else "失败"))

    # ---------- 7. 状态目录 ----------
    try:
        os.mkdir(cfg.STATE_DIR)
    except OSError:
        pass
    try:
        os.stat(cfg.STATE_DIR)
        print("  状态目录 %s: 可用" % cfg.STATE_DIR)
    except Exception as e:
        print("!! 状态目录创建失败:", repr(e))

    # ---------- 结论 ----------
    print("=" * 50)
    print("结论:")
    if per is None:
        print("  * 没找到 txt, 读速度未知")
    elif per < 1.5:
        print("  * 小块读 %.1fms -> 很快, 翻页不会是瓶颈" % per)
    elif per < 5:
        print("  * 小块读 %.1fms -> 偏慢; 把字库放板内 flash 并让它进内存会好很多" % per)
    else:
        print("  * 小块读 %.1fms -> 很慢(正常卡 0.1~1ms)。建议: 换一张卡, 或至少重新格式化" % per)
    if seq:
        print("  * 顺序读 %dKB/s" % seq)
    print("  * 写: %s" % ("OK" if ok else "失败(主程序存进度/索引会出错)"))
    print("  * 若读 OK 但主程序仍报 SD 错, 看那句 '挂载点' 和 cfg.py 里的 LIB_ROOT 是否一致")
    return sd


try:
    run()
except Exception as e:
    print("!! SD 测试出错:", repr(e))
