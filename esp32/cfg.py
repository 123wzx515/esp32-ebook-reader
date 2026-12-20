# -*- coding: utf-8 -*-
# =====================================================================
#  这个文件夹是【经典 ESP32-WROOM】专用 —— 别把别的文件夹的 cfg.py 混进来
#
#  cfg.py —— 配置: 板子型号 / 接线 / 速度 / 排版 / 文案 / 菜单
#
#  改东西基本都改这个文件。其它文件不要动。
#  (这个文件只放常量, 不放逻辑, 也不 import 任何东西)
# =====================================================================

# =====================================================================
#  文件版本号
# =====================================================================
#  cfg.py / disp.py / main.py 三个必须一致。不一致时开机会直接提示
#  "FILE VERSION MISMATCH", 并告诉你是哪一份旧了 —— 免得像"新 main.py 配
#  旧 disp.py"那样, 跑一半才报 AttributeError。
#  每次我发新版都会把这个数字加一。
VER = 29

# =====================================================================
#  ① 板子型号 + 接线 + 速度 (改这一节就够了)
# =====================================================================
#  "esp32" = 经典 ESP32-WROOM (你原来那块, 已跑通)
#  "s3"    = ESP32-S3 模块    (引脚按你实测能点亮的测试脚本填的)
BOARD = "esp32"

if BOARD == "s3":
    # ---------- ESP32-S3 ----------
    # 实测通过: SPI(2) @20MHz, sck=12 mosi=11 cs=10 dc=9 rst=8 背光=21
    # 千万别用: GPIO26~37(内部 flash; R8 模块连 33~37 也占)、
    #           GPIO19/20(原生 USB, 用它连电脑烧程序)、
    #           GPIO0/3/45/46(strapping 启动脚)
    TFT_PIN_SCK  = 12
    TFT_PIN_MOSI = 11
    TFT_PIN_MISO = 13     # 屏幕不读; 给"和 SD 共用 SPI"预留
    TFT_PIN_CS   = 10
    TFT_PIN_DC   = 9
    TFT_PIN_RST  = 8
    TFT_PIN_BL   = -1     # 背光: 直接接 3V3 常亮, 程序不控制(-1 = 不占用任何 GPIO)
    TFT_SPI_ID   = 2      # S3 上通用 SPI 是 SPI(2); 用 SPI(1) 会失败
    # SD 卡和屏幕共用 SCK/MOSI(12/11), 只多接 MISO 和 CS
    SD_PIN_SCK   = 12
    SD_PIN_MOSI  = 11
    SD_PIN_MISO  = 13
    SD_PIN_CS    = 14
    SD_SPI_ID    = 2
    # 按键(接 3V3, 内部下拉, 按下为高); 8~12 已被屏幕占用, 21 现在空着可备用
    KEY_UP_PIN   = 4
    KEY_DOWN_PIN = 5
    KEY_OK_PIN   = 6
    KEYS_ACTIVE_HIGH = True
    TFT_BUS  = "hw"
    SD_BUS   = "shared"   # S3 只有一条通用 SPI, SD 必须和屏幕共用
    # 40MHz: 实测可工作, 纯传输 99ms -> 61ms。
    # 如果画面出现花屏/错位/竖条, 改成 30000000 或 20000000 再试;
    # 运行时偶发 EIO 时 disp.py 会自动降速一档并打印提示。
    TFT_BAUD = 40000000
    SD_BAUD  = 4000000    # shared 模式下不生效(跟随 TFT_BAUD)
else:
    # ---------- 经典 ESP32-WROOM ----------
    TFT_PIN_SCK  = 15
    TFT_PIN_MOSI = 2
    TFT_PIN_MISO = 0      # 屏幕只用写; 只有软件 SPI 才用得到
    TFT_PIN_CS   = 19
    TFT_PIN_DC   = 5
    TFT_PIN_RST  = 4
    TFT_PIN_BL   = -1     # 背光直接接 3V3
    TFT_SPI_ID   = 1
    SD_PIN_SCK   = 18
    SD_PIN_MOSI  = 23
    SD_PIN_MISO  = 27
    SD_PIN_CS    = 22
    SD_SPI_ID    = 2
    KEY_UP_PIN   = 32     # 上
    KEY_DOWN_PIN = 25     # 下
    KEY_OK_PIN   = 33     # 确认(就是你原来那颗)
    KEYS_ACTIVE_HIGH = True
    TFT_BUS  = "hw"       # "hw" 硬件 SPI / "soft" 软件 SPI
    SD_BUS   = "soft"     # "soft" 软件 / "hw" 独立硬件 / "shared" 和屏幕共用
    TFT_BAUD = 10000000   # 花屏就把这里降到 1000000 试
    SD_BAUD  = 1000000


# =====================================================================
#  ③ 屏幕 / 排版
# =====================================================================
ROT     = 0              # 0/1/2/3, 0 是竖屏 240x320
TFT_BGR = True           # 面板颜色顺序: True = BGR(大多数 ILI9341 模块)
                         # 如果屏幕"红色显示成蓝色", 把这里改成 False
CHAR_H  = 16             # 字高
ASCII_W = 8              # 半角字宽
CJK_W   = 16             # 全角字宽

if ROT in (0, 2):
    SCR_W, SCR_H = 240, 320
else:
    SCR_W, SCR_H = 320, 240

SHOW_STATUS = True                                    # 阅读时底部留 1 行当状态栏
TEXT_LINES  = SCR_H // CHAR_H - (1 if SHOW_STATUS else 0)
STATUS_Y    = TEXT_LINES * CHAR_H

LIB_ROWS = SCR_H // CHAR_H - 1        # 书库: 顶部 1 行标题 + 剩下全给列表
LIB_TEXT_W = SCR_W - 12               # 列表里文字的可用宽度(右边留出滚动条)


# =====================================================================
#  ④ 文件 / 目录 / 时间参数
# =====================================================================
LIB_ROOT   = "/sd"
STATE_DIR  = "/sd/.dsidx"                       # 状态与缓存都放这个隐藏目录里
ASC_FILE   = "/sd/ASC16"
HZK_FILE   = "/sd/HZK16"
RESUME_FILE = STATE_DIR + "/resume"
BOOK_FILE   = STATE_DIR + "/book"

LONG_MS      = 800       # 备用(单键手势已废弃, 3 键用不到)
MENU_IDLE_MS = 8000      # 菜单多久没操作自动关
TOAST_MS     = 600       # 状态栏提示停留时间
READ_CHUNK   = 1024      # 分页扫描时每次读多少字节
MAX_PAGES    = 50000     # 单本索引上限
MAX_DIR_ENTRIES = 800    # 单个文件夹最多列这么多(ESP32 内存有限, 超了会提示)
BOOK_CACHE_MAX = 240     # 正文汉字点阵缓存条数(每条约 56 字节 + 字典开销 ≈ 20KB)
DIR_CACHE_MAX = 6        # 记住最近几个目录的列表(退回上级/再进去就不用重扫)
# 写 SD 卡时临时把总线降到这个速度(SD_BUS="shared" 时生效)。
# 共用总线跑 20MHz 时"读"通常没事, 但"写"(存进度/存索引)容易 OSError(5) EIO,
# 降速写就稳了。如果你写卡一直正常, 可以调到 20000000 省那点时间。
SD_WRITE_BAUD = 4000000
DIR_CACHE_SIZE = 400     # 超过这么多条的目录不缓存(省内存)
SPEED_LOG = True         # True = 在 REPL 打印各阶段耗时(开机/列目录/画书库/翻页),
                         # 用来定位"卡在哪"; 排查完可以改成 False 少点串口输出
CROSS_FOLDER = True      # True: 读到本文件夹最后一段, 自动进下一个文件夹的第一段
                         # (文件夹当"分段容器"用, 例如 001-020/ 021-040/ …)
                         # 如果卡上并列放着好几本无关的书, 改成 False 免得串书
KEY_REPEAT_MS = 450      # 书库里按住上下键多久开始连发
KEY_REPEAT_RATE = 110    # 连发间隔

# HZK16 寻址起点: 0 = 按文件大小/内容自动判断(推荐)
#     0xA1 = 从 A1A1 起(全表 94 区, 或裁到 F7 的 87 区)
#     0xB0 = 从 B0A1 起(只有 6763 个汉字、没有标点符号的那种裁剪版)
HZK_FORCE_BASE = 0

WHITE = 0xFFFF
BLACK = 0x0000
GRAY  = 0x8410


# =====================================================================
#  ⑤ 界面文字 (GB2312 字节, 不能用 UTF-8)
#     每行后面的注释就是这个字节串对应的汉字, 改文字要同时改字节
# =====================================================================
GB_INDEX  = b"\xcb\xf7\xd2\xfd\xd6\xd0"                    # 索引中
GB_END    = b"\xd2\xd1\xb5\xbd\xc4\xa9\xce\xb2"            # 已到末尾
GB_TOP    = b"\xd2\xd1\xb5\xbd\xbf\xaa\xcd\xb7"            # 已到开头
GB_SAVED  = b"\xd2\xd1\xb4\xe6\xca\xe9\xc7\xa9"            # 已存书签
GB_NOBOOK = b"\xce\xde\xca\xe9\xc7\xa9"                    # 无书签
GB_FAIL   = b"\xb4\xe6\xca\xe9\xc7\xa9\xca\xa7\xb0\xdc"    # 存书签失败
GB_LIB    = b"\xca\xe9\xbf\xe2"                            # 书库
GB_NOOPEN = b"\xb4\xf2\xb2\xbb\xbf\xaa"                    # 打不开
GB_CONT   = b"\xbc\xcc\xd0\xf8\xd4\xc4\xb6\xc1"            # 继续阅读
GB_DIRBIG = b"\xc4\xbf\xc2\xbc\xcc\xab\xb4\xf3"            # 目录太大
GB_BADNAME = b"\xc3\xfb\xd7\xd6\xc2\xd2\xc2\xeb"           # 名字乱码
GB_SETTINGS = b"\xc9\xe8\xd6\xc3"                          # 设置
GB_BOOKMARKS = b"\xca\xe9\xc7\xa9\xc1\xd0\xb1\xed"         # 书签列表
GB_SET_HINT = b"\xc9\xcf\xcf\xc2\xd1\xa1\xd4\xf1\x4f\x4b\xd0\xde\xb8\xc4"   # 上下选择OK修改
GB_NOBOOK2 = b"\xce\xde\xca\xe9\xc7\xa9\xb0\xb4\x4f\x4b"   # 无书签按OK
GB_BM_HINT = b"\xc9\xbe\xb3\xfd\x3a\xb3\xa4\xb0\xb4"      # 删除:长按
GB_BM_HINT2 = b"\xcc\xf8\xd7\xaa\x3a\xc1\xbd\xcf\xc2"      # 跳转:两下
GB_BM_HINT0 = b"\xc1\xac\xb5\xe3\xc1\xbd\xcf\xc2\xcc\xf8\xd7\xaa"   # 连点两下跳转
GB_DELETED = b"\xd2\xd1\xc9\xbe\xb3\xfd"                   # 已删除



# =====================================================================
#  ⑥ 书库/按键 用的常量
# =====================================================================
K_FILE   = 0
K_DIR    = 1
K_PARENT = 2
K_CONT   = 3
K_EMPTY  = 4

K_UP   = 0           # 按键下标
K_DOWN = 1
K_OK   = 2



# =====================================================================
#  ⑦ 菜单项 (改文案/顺序就改这里)
# =====================================================================
CMD_PREV  = 1
CMD_NEXT  = 2
CMD_MARK  = 3
CMD_GOTO  = 4
CMD_BACK  = 5
CMD_FWD   = 6
CMD_HOME  = 7
CMD_LIB   = 8
CMD_CLOSE = 9
CMD_SETTINGS = 10      # 打开设置界面
CMD_BOOKMARKS = 11     # 打开书签列表

MENU = (
    (b"\xc9\xcf\xd2\xbb\xd2\xb3",             CMD_PREV),    # 上一页
    (b"\xcf\xc2\xd2\xbb\xd2\xb3",             CMD_NEXT),    # 下一页
    (b"\xb4\xe6\xca\xe9\xc7\xa9",             CMD_MARK),    # 存书签
    (b"\xca\xe9\xc7\xa9\xc1\xd0\xb1\xed",     CMD_BOOKMARKS),  # 书签列表
    (b"\xba\xf3\xcd\xcb10%",                  CMD_BACK),    # 后退10%
    (b"\xc7\xb0\xbd\xf810%",                  CMD_FWD),     # 前进10%
    (b"\xbb\xd8\xb5\xbd\xbf\xaa\xcd\xb7",     CMD_HOME),    # 回到开头
    (b"\xc9\xe8\xd6\xc3",                     CMD_SETTINGS),  # 设置
    (b"\xca\xe9\xbf\xe2",                     CMD_LIB),     # 书库
    (b"\xbc\xcc\xd0\xf8\xd4\xc4\xb6\xc1",     CMD_CLOSE),   # 继续阅读
)


MENU_X0 = 12
MENU_H = 12 + CHAR_H * (len(MENU) + 1)      # 上下各留 6px, 标题 1 行 + n 项
MENU_Y0 = (SCR_H - MENU_H) >> 1


# =====================================================================
#  ⑧ 阅读设置 (设置界面可改, 存 /settings.txt, 开机读回来)
#
#  SETTINGS 每一项: (键名, 显示名, (可选值..., ), 默认下标)
#  「可选值」里放的是"存进文件的值", 显示时用 SETTING_LABELS 查文字。
# =====================================================================
SETTINGS = (
    # 行间距: 0=紧凑(19行) 1=舒适(16行) 2=宽松(13行)
    ("gap",   b"\xd0\xd0\xbc\xe4\xbe\xe0",              (0, 1, 2), 0),
    # 夜间模式: 0=白天(白底黑字) 1=夜间(黑底白字)
    ("night", b"\xd2\xb9\xbc\xe4\xc4\xa3\xca\xbd",      (0, 1), 0),
    # 按键反转: 0=正常 1=上下键对调
    ("kswap", b"\xb0\xb4\xbc\xfe\xb7\xb4\xd7\xaa",      (0, 1), 0),
)

# 每个设置项在各自取值下显示的文字(和 SETTINGS 的元组一一对应)
SETTING_LABELS = {
    "gap":   (b"1.0x", b"1.3x", b"1.6x"),
    "night": (b"\xb0\xd7\xcc\xec", b"\xba\xda\xd2\xb9"),          # 白天 / 黑夜
    "kswap": (b"\xb9\xd8", b"\xbf\xaa",),
}

# 行间距档位对应的额外像素(加在 CHAR_H 上)
GAP_PX = (0, 5, 10)

SETTINGS_FILE = LIB_ROOT + "/settings.txt"


