param(
    [switch]$Clean,
    [switch]$Reconfigure,
    [switch]$MpyCrossOnly
)

$ErrorActionPreference = 'Stop'

# =====================================================================
# Build a MicroPython ESP32-S3 (N16R8) firmware with viper + native
# enabled, for the board in ports/esp32/boards/ESP32_GENERIC_S3_FAST.
#
# Why this script drives cmake/ninja directly instead of `idf.py`:
#   - there is no IDF python venv here, so idf.py refuses to run.
#   - there is no standalone gcc/make on PATH. mpy-cross is built once with
#     the MinGW shipped inside Dev-C++ (D:\Dev-Cpp\MinGW64), and CMake is
#     pointed at the result via MICROPY_MPYCROSS, so its
#     `make -C mpy-cross` custom command is skipped entirely.
#
# Usage:
#   .\tools\build_fw.ps1                 # configure if needed + build
#   .\tools\build_fw.ps1 -Reconfigure    # force a cmake re-configure
#   .\tools\build_fw.ps1 -Clean          # wipe build dir and rebuild all
#   .\tools\build_fw.ps1 -MpyCrossOnly   # just (re)build mpy-cross
# =====================================================================


$WS    = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$ESP   = "$WS\.espressif"
$IDF   = "C:\idf-src\esp-idf"
$MPY   = "$WS\.build\micropython"
$BUILD = "$MPY\ports\esp32\build-FAST"

# Host toolchain: MinGW bundled with Dev-C++ (gcc + mingw32-make).
$MINGW_BIN = "D:\Dev-Cpp\MinGW64\bin"
$MAKE      = "$MINGW_BIN\mingw32-make.exe"
$HOST_GCC  = "$MINGW_BIN\gcc.exe"

# Short, ASCII-only, space-free root used for the mpy-cross build: the MinGW
# CRT's open() fails with EACCES on paths containing non-ASCII characters,
# and make recipes break on paths with spaces.
$SHORT = "C:\mkc"

# --- environment -----------------------------------------------------
$env:TMP  = "$WS\.tmp"
$env:TEMP = $env:TMP
$env:IDF_PATH = $IDF
$env:IDF_TOOLS_PATH = $ESP
$env:PYTHONIOENCODING = "utf-8"
# skip pip version constraint checks (deps are managed by hand)
$env:IDF_PYTHON_CHECK_CONSTRAINTS = "no"
# component manager cache (default lives in AppData, which is not writable)
$env:IDF_COMPONENT_CACHE_PATH = "$WS\.build\idf_cache"
$env:IDF_COMPONENT_STORAGE_URL = "https://components-file.espressif.com"
# Prebuilt mpy-cross: makes py/mkrules.cmake skip `make -C mpy-cross`.
$env:MICROPY_MPYCROSS = "$MPY\mpy-cross\build\mpy-cross.exe"

# --- espressif toolchain on PATH -------------------------------------
$gccBin   = (Get-ChildItem "$ESP\tools\xtensa-esp-elf" -Recurse -Filter "xtensa-esp32s3-elf-gcc.exe" | Select-Object -First 1).DirectoryName
$CMAKE    = (Get-ChildItem "$ESP\tools\cmake" -Recurse -Filter "cmake.exe" | Select-Object -First 1).FullName
$cmakeBin = Split-Path -Parent $CMAKE
$ninjaExe = (Get-ChildItem "$ESP\tools\ninja" -Recurse -Filter "ninja.exe" | Select-Object -First 1).FullName
$ninjaBin = Split-Path -Parent $ninjaExe
$pyBin    = "$WS\tools\py"
$env:PATH = "$pyBin;$gccBin;$cmakeBin;$ninjaBin;$env:PATH"

function Step($n, $text) {
    Write-Host ""
    Write-Host "=== $n $text ===" -ForegroundColor Cyan
}

# ---------------------------------------------------------------------
# Prepare the ASCII tool root used by the mpy-cross build.
# ---------------------------------------------------------------------
function Prepare-ShortRoot {
    New-Item -ItemType Directory -Force -Path "$SHORT\py", "$SHORT\ws" | Out-Null
    Copy-Item "$WS\tools\py\python.exe" "$SHORT\py\python.exe" -Force
    # The embeddable python needs its extension modules (.pyd) too:
    # makeqstrdefs.py imports multiprocessing, which needs _socket.
    Copy-Item "$WS\tools\py\*.dll" "$SHORT\py\" -Force -ErrorAction SilentlyContinue
    Copy-Item "$WS\tools\py\*.pyd" "$SHORT\py\" -Force -ErrorAction SilentlyContinue
    Copy-Item "$WS\tools\py\python3*.dll", "$WS\tools\py\python312.zip", "$WS\tools\py\python312._pth" `
        "$SHORT\py\" -Force -ErrorAction SilentlyContinue
    # MicroPython's Makefiles invoke `python3`.
    Copy-Item "$SHORT\py\python.exe" "$SHORT\py\python3.exe" -Force
}

# ---------------------------------------------------------------------
# Build mpy-cross on the host.
# ---------------------------------------------------------------------
function Build-MpyCross {
    Step "1/4" "Build mpy-cross (host compiler: Dev-C++ MinGW)"

    if ((Test-Path "$MPY\mpy-cross\build\mpy-cross.exe") -and -not $Clean) {
        Write-Host "  already built, skipping (pass -Clean to rebuild)"
        return
    }
    if (-not (Test-Path $MAKE))    { throw "mingw32-make not found: $MAKE (is Dev-C++ installed?)" }
    if (-not (Test-Path $HOST_GCC)) { throw "host gcc not found: $HOST_GCC" }

    Prepare-ShortRoot

    # make runs recipes through the first sh.exe on PATH. Git ships one at
    # <Git>\bin\sh.exe plus the coreutils (mkdir/touch/sed/cat) in
    # <Git>\usr\bin; without it make falls back to cmd.exe and mangles paths.
    # Use forward slashes: these are consumed by sh, not by cmd.
    $gitBin = "C:/Program Files/Git/bin"
    $gitUsr = "C:/Program Files/Git/usr/bin"
    if (-not (Test-Path "$gitBin/sh.exe")) { throw "sh.exe not found in $gitBin" }
    $recipePath = "$gitBin;$gitUsr;D:/Dev-Cpp/MinGW64/bin;C:/mkc/py;C:/Windows/System32"

    $env:PATH = "$MINGW_BIN;$pyBin;$env:PATH"
    & $MAKE -C "$MPY\mpy-cross" `
        PYTHON="C:/mkc/py/python3.exe" `
        CC="D:/Dev-Cpp/MinGW64/bin/gcc.exe" `
        PATH="$recipePath" `
        -j8
    if ($LASTEXITCODE -ne 0) { throw "mpy-cross build failed" }

    $mc = "$MPY\mpy-cross\build\mpy-cross.exe"
    if (-not (Test-Path $mc)) { throw "mpy-cross.exe was not produced" }

    # Self-test: must emit an xtensawin (viper) module to a file.
    $probe    = "$SHORT\ws\probe.py"
    $probeOut = "$SHORT\ws\probe.mpy"
    @'
@micropython.viper
def f(x: int) -> int:
    return x * 2
'@ | Set-Content -Path $probe -Encoding ascii
    Remove-Item $probeOut -Force -ErrorAction SilentlyContinue
    # NOTE: run from an ASCII path, not from the workspace path.
    Copy-Item $mc "$SHORT\mpy-cross.exe" -Force
    & "$SHORT\mpy-cross.exe" -march=xtensawin -o $probeOut $probe
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $probeOut)) { throw "mpy-cross self-test failed" }
    Write-Host "  mpy-cross OK: $mc"
}

# ---------------------------------------------------------------------
# cmake configure
# ---------------------------------------------------------------------
function Configure-Build {
    Step "2/4" "Configure (cmake)"
    # Note: IDF_COMPONENT_MANAGER must stay ENABLED. `managed_components`
    # (esp_tinyusb, espressif__mdns) is only discovered/registered when the
    # component manager runs.
    Remove-Item Env:\IDF_COMPONENT_MANAGER -ErrorAction SilentlyContinue
    & $CMAKE -S "$MPY\ports\esp32" -B $BUILD -G Ninja `
        -D CMAKE_TOOLCHAIN_FILE="$IDF\tools\cmake\toolchain-esp32s3.cmake" `
        -D MICROPY_BOARD=ESP32_GENERIC_S3_FAST `
        -D MICROPY_BOARD_VARIANT=SPIRAM_OCT `
        -D IDF_PATH="$IDF" `
        -D IDF_TARGET=esp32s3 `
        -D CMAKE_BUILD_TYPE=Release
    if ($LASTEXITCODE -ne 0) { throw "cmake configure failed" }
}

# ---------------------------------------------------------------------
# ninja build
# ---------------------------------------------------------------------
function Compile-Build {
    Step "3/4" "Build (ninja)"
    & $ninjaExe -C $BUILD
    if ($LASTEXITCODE -ne 0) { throw "ninja build failed" }
}

# ---------------------------------------------------------------------
# report + verify
# ---------------------------------------------------------------------
function Report-Result {
    Step "4/4" "Artifacts"

    $files = @(
        "$BUILD\micropython.bin",
        "$BUILD\bootloader\bootloader.bin",
        "$BUILD\partition_table\partition-table.bin"
    )
    foreach ($f in $files) {
        if (Test-Path $f) {
            $i = Get-Item $f
            Write-Host ("  {0,-22} {1,10:N0} bytes  ({2:N1} KB)" -f $i.Name, $i.Length, ($i.Length / 1KB))
        } else {
            Write-Host "  MISSING $f" -ForegroundColor Red
        }
    }
    # Full merged image, when the port produces one.
    $merged = Get-ChildItem $BUILD -Filter "firmware*.bin" -ErrorAction SilentlyContinue |
        Where-Object { $_.DirectoryName -eq $BUILD }
    foreach ($m in $merged) {
        Write-Host ("  {0,-22} {1,10:N0} bytes  ({2:N1} KB)" -f $m.Name, $m.Length, ($m.Length / 1KB))
    }

    Write-Host ""
    Write-Host "-- sdkconfig --"
    Select-String -Path "$BUILD\sdkconfig" -Pattern `
        '^CONFIG_SPIRAM=y|CONFIG_SPIRAM_FETCH_INSTRUCTIONS|CONFIG_SPIRAM_RODATA|^CONFIG_ESPTOOLPY_FLASHSIZE=|PARTITION_TABLE_CUSTOM_FILENAME' |
        ForEach-Object { Write-Host "   $($_.Line)" }

    # Prove viper/native are really linked in (this is the point of the build).
    $nm = (Get-ChildItem "$ESP\tools\xtensa-esp-elf" -Recurse -Filter "xtensa-esp32s3-elf-nm.exe" |
        Select-Object -First 1).FullName
    $elf = "$BUILD\micropython.elf"
    if ((Test-Path $nm) -and (Test-Path $elf)) {
        Write-Host ""
        Write-Host "-- viper / native emitters present in ELF --"
        $syms = & $nm $elf 2>$null
        foreach ($pat in @('emit_inline_xtensa_method_table', 'emit_native_xtensawin_method_table')) {
            $hit = $syms | Select-String $pat | Select-Object -First 1
            if ($hit) { Write-Host "   OK  $pat" -ForegroundColor Green }
            else      { Write-Host "   MISSING  $pat" -ForegroundColor Red }
        }
    }
}

# ---------------------------------------------------------------------
if ($Clean -and (Test-Path $BUILD)) {
    Write-Host "Removing $BUILD"
    Remove-Item $BUILD -Recurse -Force
}

Build-MpyCross
if ($MpyCrossOnly) { return }

if ($Clean -or $Reconfigure -or -not (Test-Path "$BUILD\build.ninja")) {
    Configure-Build
}
Compile-Build
Report-Result
