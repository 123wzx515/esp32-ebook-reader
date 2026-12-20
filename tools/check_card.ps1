# =====================================================================
#  SD card pre-flight check for the ESP32 reader (READ-ONLY, changes nothing)
#
#  Checks:
#    1. volume label  - MUST be ASCII (a Chinese label breaks os.listdir entirely!)
#    2. file/folder names - MUST be ASCII
#    3. entries per directory - keep <= 800 (ESP32 RAM)
#    4. .txt encoding - must be GB2312/GBK, not UTF-8
#    5. HZK16 / ASC16 presence + size
#
#  USAGE:
#     powershell -ExecutionPolicy Bypass -File check_card.ps1 -Path E:\
#     powershell -ExecutionPolicy Bypass -File check_card.ps1 -Path E:\book
#
#  Keep this file ASCII-only (PowerShell 5.1 reads BOM-less .ps1 as ANSI).
# =====================================================================
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Path,
    [int]$MaxEntries = 800,
    [int]$SampleEncoding = 300
)

$ErrorActionPreference = 'Stop'
$gbk = [System.Text.Encoding]::GetEncoding(936)
$utf8Strict = New-Object System.Text.UTF8Encoding($false, $true)

$root = (Resolve-Path -LiteralPath $Path).Path
$problems = 0
function Bad($msg) { $script:problems++; Write-Output ("  [PROBLEM] " + $msg) }
function Note($msg) { Write-Output ("  [ok] " + $msg) }

Write-Output ("== card check == " + $root)
Write-Output ""

# ---------- 1. volume label ----------
Write-Output "-- 1. volume label --"
try {
    $drive = [System.IO.Path]::GetPathRoot($root)
    $label = $null
    if ($drive -match '^[A-Za-z]:') {
        $letter = $drive.Substring(0, 1)
        $vol = Get-Volume -DriveLetter $letter -ErrorAction Stop
        $label = $vol.FileSystemLabel
        Write-Output ("  drive " + $letter + ": FS=" + $vol.FileSystemType + " label=[" + $label + "]")
        if ($vol.FileSystemType -ne 'FAT32') {
            Write-Output ("  [note] FS is " + $vol.FileSystemType + " - FAT32 is recommended (exFAT works too, FAT16 not)")
        }
    }
    if ($label) {
        $bad = $false
        foreach ($ch in $label.ToCharArray()) {
            $c = [int]$ch
            if ($c -gt 127) { $bad = $true }
        }
        if ($bad) { Bad "volume label is NOT ASCII -> os.listdir('/sd') will fail with UnicodeError. Rename it to e.g. SDCARD (Explorer: right click drive > Properties > label, or format with empty label)." }
        else { Note "volume label is ASCII" }
    } else {
        Note "volume label empty or unknown (fine)"
    }
} catch {
    Write-Output ("  [skip] cannot read volume info here: " + $_.Exception.Message)
}
Write-Output ""

# ---------- 2. names (ASCII only) ----------
Write-Output "-- 2. file / folder names --"
$allDirs = @($root)
$allFiles = @()
try {
    $allDirs += @(Get-ChildItem -LiteralPath $root -Directory -Recurse -ErrorAction Stop |
                  Where-Object { $_.Name -ne '.dsidx' } | ForEach-Object { $_.FullName })
} catch {
    Write-Output ("  [skip] cannot walk folders: " + $_.Exception.Message)
}
$nonAsciiNames = @()
$skippedDirs = @()
foreach ($d in $allDirs) {
    if ($d -ne $root -and ($d -split '\\') -contains '.dsidx') { continue }
    try {
        $items = @(Get-ChildItem -LiteralPath $d -ErrorAction Stop)
    } catch {
        $skippedDirs += $d
        continue
    }
    foreach ($it in $items) {
        $bad = $false
        foreach ($ch in $it.Name.ToCharArray()) {
            $c = [int]$ch
            if ($c -gt 127) { $bad = $true }
        }
        if ($bad) {
            $rel = $it.FullName.Substring($root.Length).TrimStart('\')
            $nonAsciiNames += $rel
        }
        if (-not $it.PSIsContainer) { $allFiles += $it.FullName }
    }
}
if ($skippedDirs.Count -gt 0) {
    Write-Output ("  [warn] " + $skippedDirs.Count + " folder(s) could not be listed from the PC either:")
    $skippedDirs | Select-Object -First 5 | ForEach-Object { Write-Output ("         " + $_) }
}
if ($nonAsciiNames.Count -gt 0) {
    Bad ("" + $nonAsciiNames.Count + " name(s) contain non-ASCII characters (will break listdir). First few:")
    $nonAsciiNames | Select-Object -First 10 | ForEach-Object { Write-Output ("         " + $_) }
    if ($nonAsciiNames.Count -gt 10) { Write-Output ("         ... and " + ($nonAsciiNames.Count - 10) + " more") }
} else {
    Note "all file and folder names are ASCII"
}
Write-Output ""

# ---------- 3. entries per directory ----------
Write-Output ("-- 3. entries per folder (limit " + $MaxEntries + ") --")
$over = 0
foreach ($d in $allDirs) {
    try { $n = @(Get-ChildItem -LiteralPath $d -ErrorAction Stop).Count } catch { continue }
    if ($n -gt $MaxEntries) {
        $rel = $d.Substring($root.Length).TrimStart('\')
        if ($rel -eq '') { $rel = '(root)' }
        Bad ("folder " + $rel + " has " + $n + " entries (> " + $MaxEntries + ") - split it into 001-020/ style sub-folders")
        $over++
    }
}
if ($over -eq 0) { Note "no folder too big" }
Write-Output ""

# ---------- 4. .txt encoding ----------
Write-Output "-- 4. .txt encoding (must be GB2312/GBK) --"
$txts = @($allFiles | Where-Object { $_ -match '(?i)\.txt$' })
Write-Output ("  found " + $txts.Count + " .txt file(s)")
$utf8Files = @()
$checked = 0
foreach ($f in $txts) {
    if ($checked -ge $SampleEncoding) { break }
    $checked++
    try { $bytes = [System.IO.File]::ReadAllBytes($f) } catch { continue }
    if ($bytes.Length -eq 0) { continue }
    $hasHigh = $false
    foreach ($b in $bytes) { if ($b -ge 0x80) { $hasHigh = $true; break } }
    if (-not $hasHigh) { continue }
    $isUtf8 = $true
    try { [void]$utf8Strict.GetString($bytes) } catch { $isUtf8 = $false }
    if (-not $isUtf8) { continue }
    # valid UTF-8: does it look like real UTF-8 Chinese? (GBK bytes almost never do)
    $s = $utf8Strict.GetString($bytes)
    $cjk = 0
    foreach ($ch in $s.ToCharArray()) {
        $c = [int]$ch
        if ($c -ge 0x4E00 -and $c -le 0x9FFF) { $cjk++; if ($cjk -gt 3) { break } }
    }
    if ($cjk -gt 3) {
        $rel = $f.Substring($root.Length).TrimStart('\')
        $utf8Files += $rel
    }
}
if ($checked -lt $txts.Count) { Write-Output ("  (sampled first " + $checked + " files)") }
if ($utf8Files.Count -gt 0) {
    Bad ("" + $utf8Files.Count + " .txt file(s) look like UTF-8 -> will show as garbage. Convert to GB2312/ANSI. First few:")
    $utf8Files | Select-Object -First 10 | ForEach-Object { Write-Output ("         " + $_) }
} else {
    Note "sampled .txt files are GB2312/GBK (or pure ASCII)"
}
Write-Output ""

# ---------- 5. fonts ----------
Write-Output "-- 5. fonts --"
foreach ($pair in @(@('HZK16', 94 * 94 * 32), @('ASC16', 4096))) {
    $name = $pair[0]
    $min = $pair[1]
    $p = Join-Path $root $name
    if (-not (Test-Path -LiteralPath $p)) {
        Bad ("$name not found in " + $root)
        continue
    }
    $sz = (Get-Item -LiteralPath $p).Length
    if ($name -eq 'HZK16') {
        if ($sz -lt 94 * 32) { Bad "$name is $sz bytes (too small)" }
        elseif ($sz % (94 * 32) -eq 0) { Note "$name $sz bytes = $($sz / (94 * 32)) zones" }
        else { Note "$name $sz bytes ($($sz % (94 * 32)) tail bytes, ok)" }
    } else {
        if ($sz -lt $min) { Note "$name $sz bytes (< 4096, will be padded with blanks)" }
        else { Note "$name $sz bytes" }
    }
}

Write-Output ""
if ($problems -eq 0) {
    Write-Output "== RESULT: OK - card looks good, flash the board =="
} else {
    Write-Output ("== RESULT: " + $problems + " problem(s) found, fix them before flashing ==")
}
