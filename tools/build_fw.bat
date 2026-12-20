@echo off
REM Build MicroPython for ESP32-S3 with viper/native enabled
setlocal

set WS=C:\Users\123wzx\Documents\deepseek-harness\esp32
set TMPDIR=%WS%\.tmp
set TMP=%TMPDIR%
set TEMP=%TMPDIR%
set IDF_PATH=C:\idf-src\esp-idf
set IDF_TOOLS_PATH=%WS%\.espressif
set IDF_PYTHON_ENV_PATH=%WS%\.espressif\python_env
set PYTHON=%WS%\tools\py\python.exe
set MPY_DIR=C:\mpy-src\micropython

REM Add toolchains to PATH
set PATH=%WS%\.espressif\tools\xtensa-esp-elf\esp-13.2.0_20230928\xtensa-esp-elf\bin;%PATH%
set PATH=%WS%\.espressif\tools\cmake\3.24.0\bin;%PATH%
set PATH=%WS%\.espressif\tools\ninja\1.11.1;%PATH%
set PATH=%WS%\.espressif\tools\idf-exe\1.0.3;%PATH%
set PATH=%WS%\.espressif\python_env\idf5.2_py3.12_env\Scripts;%PATH%

cd /d %MPY_DIR%\ports\esp32

set MICROPY_BOARD=ESP32_GENERIC_S3_FAST
set MICROPY_BOARD_VARIANT=SPIRAM_OCT
set BUILD_DIR=build-FAST

echo === Running idf.py build ===
%PYTHON% %IDF_PATH%\tools\idf.py ^
    -B %BUILD_DIR% ^
    -D MICROPY_BOARD=%MICROPY_BOARD% ^
    -D MICROPY_BOARD_VARIANT=%MICROPY_BOARD_VARIANT% ^
    build
