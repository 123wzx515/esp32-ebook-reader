# -*- coding: utf-8 -*-
# =====================================================================
#  test_names.py —— 检测中文文件名到底能不能用(先挂载 SD 卡再测)
#
#  为什么会这样: MicroPython 的 FAT 驱动只支持 ASCII/CP437 文件名,
#                卡上出现中文名时 os.ilistdir() 会抛 UnicodeError;
#                而板内 LittleFS 支持 UTF-8 名字, 中文名没问题。
#  这个脚本把两种存储分开测, 并给出明确结论。
#
#  用法: 传 test_names.py 到板子, Thonny 里运行
# =====================================================================

import os

try:
    import sdcard
except ImportError:
    sdcard = None

import cfg
from machine import Pin, SPI, SoftSPI


def _mount_sd():
    """按 cfg 的接法挂载 SD 卡(和主程序一致)"""
    try:
        os.stat(cfg.LIB_ROOT)
        print("SD: 已经挂载过了")
        return True
    except Exception:
        pass
    if sdcard is None:
        print("SD: 缺 sdcard.py, 跳过 SD 测试")
        return False
    try:
        if cfg.SD_BUS == "shared":
            bus = SPI(cfg.TFT_SPI_ID, baudrate=400000, polarity=0, phase=0,
                      sck=Pin(cfg.TFT_PIN_SCK), mosi=Pin(cfg.TFT_PIN_MOSI),
                      miso=Pin(cfg.SD_PIN_MISO))
        elif cfg.SD_BUS == "hw":
            bus = SPI(cfg.SD_SPI_ID, baudrate=400000, polarity=0, phase=0,
                      sck=Pin(cfg.SD_PIN_SCK), mosi=Pin(cfg.SD_PIN_MOSI),
                      miso=Pin(cfg.SD_PIN_MISO))
        else:
            bus = SoftSPI(baudrate=400000, polarity=0, phase=0,
                          sck=Pin(cfg.SD_PIN_SCK), mosi=Pin(cfg.SD_PIN_MOSI),
                          miso=Pin(cfg.SD_PIN_MISO))
        sd = sdcard.SDCard(bus, Pin(cfg.SD_PIN_CS, Pin.OUT, value=1))
        os.mount(os.VfsFat(sd), cfg.LIB_ROOT)
        print("SD: 挂载成功")
        return True
    except Exception as e:
        print("SD: 挂载失败 ->", repr(e))
        return False


def _try_cjk(where, tag):
    """在指定位置建一个中文名文件, 再列出来, 最后删掉
       返回 (能创建, 能列出, 错误)"""
    path = where + "/测试" + tag + ".txt"
    can_create = False
    can_list = False
    err = None
    try:
        f = open(path, "w")
        try:
            f.write("x")
        finally:
            f.close()
        can_create = True
    except Exception as e:
        err = e
        return (False, False, err)
    try:
        for ent in os.ilistdir(where):
            nm = ent[0]
            if nm.startswith("测试"):
                can_list = True
                break
    except Exception as e:
        err = e
    try:
        os.remove(path)
    except Exception:
        pass
    return (can_create, can_list, err)


def run():
    print("=" * 52)
    try:
        u = os.uname()
        print("固件: %s 版本 %s" % (u[0], u[2]))
    except Exception:
        pass
    sd_ok = _mount_sd()

    # 1) 板内 LittleFS(根目录)
    print("-" * 52)
    print("① 板内 flash (LittleFS):")
    c, l, e = _try_cjk("/", "内")
    print("   创建中文名: %s" % ("OK" if c else "失败 -> %r" % (e,)))
    print("   列出中文名: %s" % ("OK" if l else "失败 -> %r" % (e,)))

    # 2) SD 卡(FAT)
    if sd_ok:
        print("② SD 卡 (FAT):")
        c2, l2, e2 = _try_cjk(cfg.LIB_ROOT, "卡")
        print("   创建中文名: %s" % ("OK" if c2 else "失败 -> %r" % (e2,)))
        print("   列出中文名: %s" % ("OK" if l2 else "失败 -> %r" % (e2,)))
        # 3) 现有文件夹逐个数
        print("-" * 52)
        print("③ 现有目录(有中文名的目录会整段列不出来):")
        dirs = [cfg.LIB_ROOT]
        try:
            for ent in os.ilistdir(cfg.LIB_ROOT):
                if ent[1] & 0x4000:
                    dirs.append(cfg.LIB_ROOT + "/" + ent[0])
        except Exception as e:
            print("   /sd 本身列不全:", repr(e))
        for d in dirs:
            try:
                n = 0
                for _ in os.ilistdir(d):
                    n += 1
                print("   %-30s %d 条  OK" % (d, n))
            except Exception as e:
                print("   %-30s !! %r" % (d, e))
    else:
        c2 = l2 = None

    # 结论
    print("=" * 52)
    print("结论:")
    if c2 is None:
        print("  SD 没挂上, 只测了板内 flash")
    elif c2 and l2:
        print("  这个固件能处理中文名(FAT 也支持) -> 书库可以直接显示中文")
        print("  如果书库还是列不出来, 把日志发我")
    else:
        print("  SD 卡(FAT) **不支持中文文件名** —— 这是 MicroPython 的固件限制,")
        print("  换版本也解决不了(FAT 驱动只认 ASCII/CP437)。")
        print("")
        print("  可行的办法(任选):")
        print("   A. 文件名保持英文数字, 用 _names.txt 清单显示中文(我可以生成这个清单)")
        print("   B. 书放板内 flash(LittleFS 支持中文名), 但 16MB 放不了太多书")


try:
    run()
except Exception as e:
    print("!! 测试出错:", repr(e))
