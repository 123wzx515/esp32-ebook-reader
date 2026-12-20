# 编译带 viper 的 ESP32-S3 固件 —— 环境搭建笔记

目标：在 Windows 上从源码编译 MicroPython（v1.24.1）给 ESP32-S3 N16R8（16MB flash + 8MB PSRAM），
**额外开启 `@micropython.viper` / `@micropython.native`**（官方固件默认关闭）。

## 为什么值得做

官方固件的 `micropython` 模块里**没有** `viper`/`native`：

```c
// py/mpconfig.h
#ifndef MICROPY_EMIT_INLINE_XTENSA
#define MICROPY_EMIT_INLINE_XTENSA (0)     // 默认关闭
```

它们能把像素拼接循环提速 5-10 倍。用户当前的阅读器翻一页 397ms，其中约 185ms 是纯 Python 计算。

## 一次跑通的步骤

```powershell
# 1. 环境准备（只需一次）
node ..\esp32\_build_setup.md   # 见下方"环境组成"
# 2. 构建
powershell -ExecutionPolicy Bypass -File tools\build_fw.ps1
```

## 环境组成

| 组件 | 位置 | 大小 |
|---|---|---|
| Python 3.12.7 (embed) | `tools\py\` | 12 MB |
| ESP-IDF v5.2.2 源码 | `C:\idf-src\esp-idf` | 337 MB |
| xtensa 工具链 | `.espressif\tools\xtensa-esp-elf\` | 1.2 GB |
| cmake 3.24 / ninja 1.11 | `.espressif\tools\` | 30 MB |
| MicroPython 源码 | `.build\micropython\` | 100+ MB（含子模块） |
| mpy-cross（已编好） | `.build\micropython\mpy-cross\build\mpy-cross.exe` | 0.4 MB |

## 板级配置

`ports\esp32\boards\ESP32_GENERIC_S3_FAST\mpconfigboard.h`（**必须纯 ASCII**）：

```c
#define MICROPY_EMIT_INLINE_XTENSA          (1)   // viper 必需
#define MICROPY_EMIT_INLINE_XTENSA_UNCOMMON_OPCODES (1)
#define MICROPY_GC_INITIAL_HEAP_SIZE        (128 * 1024)
#define MICROPY_PY_FRAMEBUF                 (1)
#undef MICROPY_PY_BTREE
#define MICROPY_PY_BTREE                    (0)   // 子模块拉不下来
```

`sdkconfig.board`（16MB flash + PSRAM）：

```
CONFIG_ESPTOOLPY_FLASHSIZE_16MB=y
CONFIG_PARTITION_TABLE_CUSTOM_FILENAME="partitions-16MiB.csv"
CONFIG_SPIRAM_USE_MALLOC=y
CONFIG_SPIRAM_MALLOC_ALWAYSINTERNAL=16384
```

`manifest.py`（精简冻结集，去掉联网/传感器包）：

```python
freeze("$(PORT_DIR)/modules")
include("$(MPY_DIR)/extmod/asyncio")
```

## 踩过的 10 个坑

| # | 现象 | 原因 | 解决 |
|---|---|---|---|
| 1 | `python` 是商店占位符 | 没装 Python | 下 embed 版解压到 `tools\py\` |
| 2 | `idf_tools.py` 报 `No module named python_version_checker` | 模块在 IDF tools 目录 | 复制到 `site-packages` |
| 3 | pip 装不上包 | pypi 直连超时 | 用 `-i https://pypi.tuna.tsinghua.edu.cn/simple` |
| 4 | `PermissionError: .espressif` | 默认路径不可写 | `IDF_TOOLS_PATH` 指向工作区 |
| 5 | `idf.py` 说 venv 不存在 | embed 版没有 venv 模块 | 不用 idf.py，直接用 cmake+ninja |
| 6 | `espidf.constraints.v5.2.txt doesn't exist` | 约束文件要联网生成 | 手工生成（pip list 的版本） |
| 7 | `idf-component-manager` 接口版本错 | 装的 3.1.2 太新 | 降到 `1.5.2`，`schema` 降到 `0.7.5` |
| 8 | `Failed to create cache directory` | 默认在 AppData | `IDF_COMPONENT_CACHE_PATH` 重定向 |
| 9 | `MICROPY_PY_BTREE submodule not initialised` | berkeley-db 拉不下来 | 改 `esp32_common.cmake` 里 `set(MICROPY_PY_BTREE OFF)` |
| 10 | **`make` is not recognized** | 机器上没有任何 make | **编好 mpy-cross 后设 `MICROPY_MPYCROSS` 环境变量绕过** |

### 第 10 坑的细节（最关键）

`py/mkrules.cmake` 里：

```cmake
set(MICROPY_MPYCROSS $ENV{MICROPY_MPYCROSS})
if(NOT MICROPY_MPYCROSS)
    add_custom_command(OUTPUT ...  COMMAND make -C mpy-cross)   # 就这里需要 make
endif()
```

所以**先手工编出 `mpy-cross.exe`，再用环境变量指过去，就完全不需要 make 了**。

## tinyusb 的两个补丁

`esp_tinyusb` 1.0.3 需要 `CFG_TUD_CDC_EP_BUFSIZE`，但随附的 tinyusb 子模块较旧，没在任何头文件里提供它。两个文件都要补：

```c
// managed_components\espressif__esp_tinyusb\include\tusb_config.h
// managed_components\espressif__esp_tinyusb\usb_descriptors.c
#ifndef CFG_TUD_CDC_EP_BUFSIZE
#define CFG_TUD_CDC_EP_BUFSIZE (64)
#endif
```

⚠️ 改过 `managed_components` 后，组件管理器哈希校验会拦，需删掉 `.component_hash` 文件（`build_fw.ps1` 已自动处理）。

## 子模块

`git clone --recurse-submodules` 拉不全（GitHub 时通时不通），逐个重试：

```powershell
foreach ($p in @('lib/mbedtls','lib/lwip','lib/tinyusb','lib/mynewt-nimble',
                'lib/micropython-lib','lib/libffi','lib/axtls')) {
  for ($i = 0; $i -lt 3; $i++) {
    git submodule update --init --depth 1 $p
    if ($LASTEXITCODE -eq 0) { break }
  }
}
```

## 产物

```
.build\micropython\ports\esp32\build-FAST\firmware.bin        ← 要刷的就是这个
                                        \bootloader\bootloader.bin
                                        \partition_table\partition-table.bin
```

## 刷机流程（已验证）

```powershell
# 1. 板子进下载模式: 按住 BOOT, 点一下 RST, 松开 BOOT
#    或软件方式: machine.bootloader()
# 2. 端口会从 COM7 变成 COM8(进下载模式会重新枚举)
esptool --chip esp32s3 -p COM8 -b 460800 --before no-reset --after no-reset `
        write-flash --erase-all -z 0 firmware.bin
# 3. 刷完断电重启 —— flash 被清空, 要重传 5 个 .py + 字库
```

## 验证 viper 生效

刷完后在 REPL 里：

```python
import micropython
print(hasattr(micropython, 'viper'))    # True 就成了
print(hasattr(micropython, 'native'))
```

## 风险

- 刷坏了能救：长按 BOOT 进下载模式重新刷即可
- USB-CDC 在本机偏娇气，复位/重新枚举时容易把端口搞挂，**需要拔插 USB**
