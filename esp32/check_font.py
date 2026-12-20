# -*- coding: utf-8 -*-
# =====================================================================
#  check_font.py —— 字库完整性检测(板内 flash 和 SD 卡各查一遍)
#
#  为什么需要: 267KB 的 HZK16 用串口上传时可能传坏(中途掉包不会报错),
#  表现就是"有的字能显示, 画到某一页突然 OSError(5) EIO"。
#  这个脚本把整份文件从头读一遍, 报出:
#    * 文件大小对不对(标准 267616 字节; 17 区 174KB 或 88 区 267KB 都算正常)
#    * 能不能完整读下来(读不动就在哪个偏移断的)
#    * 一个简单校验和(和电脑上算的对比就知道有没有传坏)
#
#  用法: 传 check_font.py 到板子, Thonny 里打开运行
# =====================================================================

import os

PATHS = ("/HZK16", "/sd/HZK16", "/ASC16", "/sd/ASC16")


def _sum_file(path, chunk=4096):
    """逐块读, 返回 (字节数, 校验和, 首个出错的偏移或 None)"""
    total = 0
    chk = 0
    bad = None
    try:
        f = open(path, "rb")
    except Exception as e:
        return None, None, ("open 失败: %r" % (e,))
    try:
        while True:
            try:
                d = f.read(chunk)
            except Exception as e:
                bad = (total, repr(e))
                break
            if not d:
                break
            total += len(d)
            chk = (chk + sum(d)) & 0xFFFFFFFF
    finally:
        f.close()
    return total, chk, bad


def run():
    print("=" * 50)
    print("字库完整性检测")
    found = 0
    for p in PATHS:
        try:
            size = os.stat(p)[6]
        except Exception:
            continue
        found += 1
        print("-" * 50)
        print("%s  (%d 字节)" % (p, size))
        total, chk, bad = _sum_file(p)
        if total is None:
            print("  !! %s" % (bad,))
            continue
        print("  读到 %d / %d 字节" % (total, size))
        if bad:
            print("  !! 在偏移 %d 处读失败: %s" % bad)
            print("     这个文件传坏了 —— 重新上传, 或删掉它改用另一份")
        elif total != size:
            print("  !! 读到的字节数和文件大小不一致(文件系统有问题)")
        else:
            print("  完整读取: OK    校验和 = 0x%08X" % chk)
        if p.upper().endswith("/HZK16"):
            if total == 267616:
                print("  大小: 标准 88 区版(含 2912 字节尾巴) <- 正常")
            elif total == 264704:
                print("  大小: 严格 88 区版(无尾巴) <- 正常")
            elif total == 174848 or total == 172544:
                print("  大小: 17 区精简版(只常用字) <- 正常")
            else:
                print("  大小: 不是常见尺寸, 但程序会自适应")
    if not found:
        print("一个都没找到: 板内和 /sd 下都没有 HZK16/ASC16")
    print("=" * 50)
    print("和电脑上的校验和对比(Windows PowerShell):")
    print('  $b=[IO.File]::ReadAllBytes("HZK16"); $s=0;')
    print('  foreach($x in $b){$s=($s+$x)-band 0xFFFFFFFF}; $s')
    print("两边相同 = 上传完整; 不同 = 文件坏了, 重新传")


try:
    run()
except Exception as e:
    print("!! 检测出错:", repr(e))
