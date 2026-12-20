# =====================================================================
#  Rename novel .txt files to pure ASCII names (for the ESP32 reader)
#
#    001_<chinese>.txt   ->  001.txt
#    002_<chinese>.txt   ->  002.txt
#
#  Optional: group files into 001-020/ style sub-folders
#  Optional: convert UTF-8 .txt files to GB2312
#
#  USAGE (dry-run by default, changes nothing):
#     powershell -ExecutionPolicy Bypass -File rename_ascii.ps1 -Path E:\
#  When the list looks right, add -Apply:
#     powershell -ExecutionPolicy Bypass -File rename_ascii.ps1 -Path E:\ -Apply
#  Group 20 files per folder:
#     powershell -ExecutionPolicy Bypass -File rename_ascii.ps1 -Path E:\book -Group 20 -Apply
#  Also recurse into sub-folders and fix UTF-8 encoded files:
#     powershell -ExecutionPolicy Bypass -File rename_ascii.ps1 -Path E:\ -Recurse -FixEncoding -Apply
#
#  NOTE: keep this file ASCII-only. Windows PowerShell 5.1 reads .ps1 as
#  ANSI when there is no BOM, so non-ASCII text here would break parsing.
# =====================================================================
[CmdletBinding()]
param(
    [string]$Path = ".",
    [switch]$Recurse,
    [int]$PrefixWidth = 3,      # 3 -> 001.txt
    [int]$Group = 0,            # 0 = no grouping; 20 = 20 files per 001-020/ folder
    [switch]$FixEncoding,       # convert UTF-8 .txt to GB2312
    [switch]$Manifest,          # also write _names.txt (GB2312) so the device can show Chinese names
    [switch]$Apply              # without it: dry run
)

$ErrorActionPreference = 'Stop'
$gbk = [System.Text.Encoding]::GetEncoding(936)
$utf8Strict = New-Object System.Text.UTF8Encoding($false, $true)

function Get-Fmt([int]$width) { return '{0:d' + $width + '}' }

function Test-IsUtf8([byte[]]$bytes) {
    try { [void]$utf8Strict.GetString($bytes); return $true } catch { return $false }
}

function Test-HasCjk([string]$s) {
    foreach ($ch in $s.ToCharArray()) {
        $c = [int]$ch
        if ($c -ge 0x4E00 -and $c -le 0x9FFF) { return $true }
    }
    return $false
}

# ---- _names.txt: one mapping per line "ascii-name=chinese display name" ----
# Written in GB2312 (code page 936) because the font on the device is GB2312 based.
function Read-Manifest([string]$dirPath) {
    $p = Join-Path $dirPath '_names.txt'
    $map = @{}
    if (-not (Test-Path -LiteralPath $p)) { return $map }
    try {
        $txt = $gbk.GetString([System.IO.File]::ReadAllBytes($p))
    } catch { return $map }
    foreach ($line in ($txt -split "`r?`n")) {
        if ($line.Trim().Length -eq 0) { continue }
        $i = $line.IndexOf('=')
        if ($i -le 0) { continue }
        $map[$line.Substring(0, $i).Trim()] = $line.Substring($i + 1).Trim()
    }
    return $map
}

function Save-Manifest([string]$dirPath, $map, [switch]$doWrite) {
    $lines = @()
    foreach ($k in ($map.Keys | Sort-Object)) { $lines += ($k + '=' + $map[$k]) }
    $text = ($lines -join "`r`n") + "`r`n"
    $p = Join-Path $dirPath '_names.txt'
    Write-Output ("  [MANIFEST] {0}: {1} entries" -f $p, $lines.Count)
    if ($doWrite) { [System.IO.File]::WriteAllText($p, $text, $gbk) }
}

$root = (Resolve-Path -LiteralPath $Path).Path
$dirs = @($root)
if ($Recurse) {
    foreach ($d in Get-ChildItem -LiteralPath $root -Directory -Recurse) { $dirs += $d.FullName }
}

if ($Apply) { $mode = 'APPLY' } else { $mode = 'DRY-RUN' }
Write-Output "== $mode ==  root: $root"
$nRename = 0
$nGroup = 0
$nEnc = 0
$nSkip = 0
$nConflict = 0

foreach ($dir in $dirs) {
    $files = @(Get-ChildItem -LiteralPath $dir -File -Filter *.txt | Where-Object { -not $_.Name.StartsWith('.') })
    if ($files.Count -eq 0) { continue }

    # ---- 1. read the leading number of every file name ----
    $plan = @()
    $maxNum = 0
    foreach ($f in $files) {
        $m = [regex]::Match($f.Name, '^(\d+)')
        if ($m.Success) { $n = [int]$m.Groups[1].Value } else { $n = 0 }
        if ($n -gt $maxNum) { $maxNum = $n }
        $plan += [pscustomobject]@{ File = $f; Num = $n }
    }
    # files without a number get the next free numbers
    $next = $maxNum + 1
    foreach ($p in $plan) {
        if ($p.Num -eq 0) { $p.Num = $next; $next++ }
    }

    # ---- 2. build target names, detect conflicts ----
    $taken = @{}
    foreach ($f in $files) { $taken[$f.Name.ToLower()] = $true }
    $renames = @()
    foreach ($p in $plan) {
        $target = ((Get-Fmt $PrefixWidth) -f $p.Num) + '.txt'
        if ($p.File.Name -eq $target) { $nSkip++; continue }
        if ($taken.ContainsKey($target.ToLower())) {
            Write-Output ("  [CONFLICT] {0}  ->  {1}  (already exists, skipped)" -f $p.File.Name, $target)
            $nConflict++
            continue
        }
        $taken[$target.ToLower()] = $true
        $renames += [pscustomobject]@{ File = $p.File; Target = $target }
    }

    # ---- 3. encoding fix (optional) ----
    if ($FixEncoding) {
        foreach ($p in $plan) {
            $bytes = [System.IO.File]::ReadAllBytes($p.File.FullName)
            $hasHigh = $false
            foreach ($b in $bytes) { if ($b -ge 0x80) { $hasHigh = $true; break } }
            if (-not $hasHigh) { continue }
            if (-not (Test-IsUtf8 $bytes)) { continue }
            $txt = $utf8Strict.GetString($bytes)
            if (-not (Test-HasCjk $txt)) { continue }
            $out = $gbk.GetBytes($txt)
            Write-Output ("  [ENCODING] {0}: UTF-8 ({1}B) -> GB2312 ({2}B)" -f $p.File.Name, $bytes.Length, $out.Length)
            if ($Apply) { [System.IO.File]::WriteAllBytes($p.File.FullName, $out) }
            $nEnc++
        }
    }

    # ---- 4. rename ----
    $man = $null
    if ($Manifest) { $man = Read-Manifest $dir }
    foreach ($r in $renames) {
        Write-Output ("  [RENAME] {0}  ->  {1}" -f $r.File.Name, $r.Target)
        if ($Apply) { Rename-Item -LiteralPath $r.File.FullName -NewName $r.Target }
        if ($Manifest) {
            $shown = $r.File.BaseName
            # only record names that actually contain CJK (pure ASCII names show themselves)
            if (Test-HasCjk $shown) { $man[$r.Target] = $shown }
        }
        $nRename++
    }
    if ($Manifest -and $man.Count -gt 0) { Save-Manifest $dir $man -doWrite:$Apply }

    # ---- 5. group into NNN-MMM/ folders (optional) ----
    if ($Group -gt 0) {
        $after = @(Get-ChildItem -LiteralPath $dir -File -Filter *.txt | Where-Object { -not $_.Name.StartsWith('.') })
        foreach ($f in $after) {
            $m = [regex]::Match($f.Name, '^(\d+)')
            if (-not $m.Success) { continue }
            $n = [int]$m.Groups[1].Value
            $gStart = [int]([math]::Floor(($n - 1) / $Group)) * $Group + 1
            $gEnd = $gStart + $Group - 1
            $folder = ((Get-Fmt $PrefixWidth) -f $gStart) + '-' + ((Get-Fmt $PrefixWidth) -f $gEnd)
            $sub = Join-Path $dir $folder
            Write-Output ("  [GROUP] {0}  ->  {1}\" -f $f.Name, $folder)
            if ($Apply) {
                if (-not (Test-Path -LiteralPath $sub)) { [void][System.IO.Directory]::CreateDirectory($sub) }
                Move-Item -LiteralPath $f.FullName -Destination (Join-Path $sub $f.Name)
            }
            $nGroup++
        }
    }
}

Write-Output ""
Write-Output ("Total: renamed {0}, grouped {1}, re-encoded {2}, already-ok {3}, conflicts {4}" -f $nRename, $nGroup, $nEnc, $nSkip, $nConflict)
if (-not $Apply) { Write-Output "DRY-RUN: nothing changed. Add -Apply to really do it." }
if ($Manifest) {
    Write-Output ""
    Write-Output "Manifest mode: _names.txt is written in GB2312 in every folder that had CJK names."
    Write-Output "The device shows those names instead of the ASCII file names."
}
