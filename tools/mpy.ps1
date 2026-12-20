# =====================================================================
#  mpy.ps1 - talk to a MicroPython board over the serial REPL
#
#  No Python / esptool needed: uses .NET System.IO.Ports.
#
#  Usage:
#    # run a snippet, print its output
#    .\tools\mpy.ps1 -Run "import os; print(os.uname())"
#
#    # run a file that lives on this PC (sent inline, small only)
#    .\tools\mpy.ps1 -RunFile .\probe.py
#
#    # upload a local file to the board (hex chunks, works for big files)
#    .\tools\mpy.ps1 -Send .\fatdir.py -Dst /fatdir.py
#
#    # dump whatever the board prints for a moment (watch boot log)
#    .\tools\mpy.ps1 -Watch 3000
#
#  Notes:
#    * Thonny must NOT hold the port. Close its connection first.
#    * 115200 baud is the default for USB-CDC and UART bridges alike.
# =====================================================================
[CmdletBinding()]
param(
    [string]$Port = "COM7",
    [int]$Baud = 115200,
    [string]$Run = "",
    [string]$RunFile = "",
    [string]$Send = "",
    [string]$Dst = "",
    [int]$Watch = 0,
    [switch]$Boot,            # 让板子进 ROM 下载模式(给 esptool 用), 发完命令立刻放掉串口
    [int]$TimeoutMs = 15000,
    [switch]$KeepPort
)

$ErrorActionPreference = 'Stop'
$script:sp = $null

function Open-Port {
    if ($script:sp -and $script:sp.IsOpen) { return }
    $p = New-Object System.IO.Ports.SerialPort $Port, $Baud, 'None', 8, 'One'
    $p.ReadTimeout = 200
    $p.WriteTimeout = 2000
    $p.DtrEnable = $false
    $p.RtsEnable = $false
    $p.Open()
    $script:sp = $p
    Start-Sleep -Milliseconds 120
    try { $p.DiscardInBuffer() } catch { }
}

function Close-Port {
    if ($script:sp -and $script:sp.IsOpen) {
        try { $script:sp.Close() } catch { }
    }
}

function Read-Chunk([int]$ms) {
    # read whatever arrives within $ms, return string
    $sb = New-Object System.Text.StringBuilder
    $deadline = (Get-Date).AddMilliseconds($ms)
    while ((Get-Date) -lt $deadline) {
        $n = $script:sp.BytesToRead
        if ($n -gt 0) {
            $buf = New-Object byte[] $n
            [void]$script:sp.Read($buf, 0, $n)
            foreach ($b in $buf) { [void]$sb.Append([char]$b) }
            $deadline = (Get-Date).AddMilliseconds(150)   # keep draining while data flows
        } else {
            Start-Sleep -Milliseconds 20
        }
    }
    return $sb.ToString()
}

function Send-Text([string]$s) {
    $bytes = [System.Text.Encoding]::GetEncoding(28591).GetBytes($s)
    $script:sp.Write($bytes, 0, $bytes.Length)
}

function Send-Byte([int]$b) {
    $one = New-Object byte[] 1
    $one[0] = [byte]$b
    $script:sp.Write($one, 0, 1)
}

function Sync-Repl {
    # Ctrl-C twice: stop whatever is running, get a clean prompt
    Send-Byte 3
    Start-Sleep -Milliseconds 60
    Send-Byte 3
    [void](Read-Chunk 250)
    Send-Byte 13
    [void](Read-Chunk 250)
}

function Run-Raw([string]$code) {
    # raw REPL: Ctrl-A, code, Ctrl-D -> "OK" + out + 0x04 + err + 0x04
    Send-Byte 1
    $hello = Read-Chunk 400
    if ($hello -notmatch 'raw REPL') {
        # some builds need a newline first
        Send-Byte 13
        $hello += Read-Chunk 300
    }
    Send-Text $code
    Send-Byte 4
    $out = Read-Chunk 800
    $deadline = (Get-Date).AddMilliseconds($TimeoutMs)
    while ((Get-Date) -lt $deadline) {
        $marker = [string][char]4 + [string][char]4
        $i = $out.IndexOf($marker)
        if ($i -ge 0) { break }
        $out += Read-Chunk 250
    }
    Send-Byte 2      # Ctrl-B: leave raw REPL
    [void](Read-Chunk 200)
    return $out
}

function Split-RawResult([string]$raw) {
    $c2 = [string][char]4 + [string][char]4
    $i = $raw.IndexOf($c2)
    if ($i -lt 0) { return @{ ok = $false; out = $raw; err = '(no end marker)' } }
    $body = $raw.Substring(0, $i)
    # body = "OK" + stdout + 0x04 + stderr
    $c1 = [string][char]4
    $j = $body.IndexOf($c1)
    if ($j -lt 0) { return @{ ok = $true; out = $body; err = '' } }
    $head = $body.Substring(0, $j)
    $ok = $head -match '^\s*OK'
    $out = $head
    if ($ok) { while ($out -match '^\s*OK') { $out = $out -replace '^\s*OK', '' } }
    $err = $body.Substring($j + 1)
    return @{ ok = $ok; out = $out; err = $err }
}

function Upload-File([string]$localPath, [string]$remote) {
    $bytes = [System.IO.File]::ReadAllBytes((Resolve-Path -LiteralPath $localPath).Path)
    $hex = -join ($bytes | ForEach-Object { $_.ToString('x2') })
    $total = $bytes.Length
    $chunk = 512           # hex chars per write (256 bytes): small chunks stay stable
    $n = [math]::Ceiling($hex.Length / $chunk)
    Write-Host ("upload {0} -> {1}  ({2} bytes, {3} chunks)" -f $localPath, $remote, $total, $n)

    # 1) truncate the target
    $r = Run-Raw ("open('" + $remote + "','wb').close()`nprint(0)")
    $res = Split-RawResult $r
    if (-not $res.ok) { Write-Host ("  !! truncate failed: " + $res.err); return $false }

    # 2) write each chunk at its exact offset (seek -> idempotent: even if a chunk
    #    gets executed twice, the bytes land in the same place)
    for ($i = 0; $i -lt $n; $i++) {
        $seg = $hex.Substring($i * $chunk, [math]::Min($chunk, $hex.Length - $i * $chunk))
        $off = $i * ($chunk / 2)          # bytes, not hex chars
        $code = "f=open('" + $remote + "','r+b')`n" +
                "f.seek(" + $off + ")`n" +
                "f.write(bytes.fromhex('" + $seg + "'))`n" +
                "f.close()`nprint(1)"
        $r = Run-Raw $code
        $res = Split-RawResult $r
        if (-not $res.ok) {
            Write-Host ("  !! chunk {0}/{1} failed: {2}" -f $i, $n, $res.err)
            Write-Host ("     out tail: " + $res.out.Substring([math]::Max(0, $res.out.Length - 200)))
            return $false
        }
        if (($i % 16) -eq 15) { Write-Host ("  ... {0}/{1}" -f ($i + 1), $n) }
        Start-Sleep -Milliseconds 25      # give USB-CDC a breather
    }

    # 3) verify size
    $r = Run-Raw ("import os`nprint(os.stat('" + $remote + "')[6])")
    $res = Split-RawResult $r
    $got = ($res.out.Trim() -replace "^OK", "")
    Write-Host ("  size on board: {0} (expected {1})" -f $got, $total)
    if ($got -ne [string]$total) { Write-Host "  !! size mismatch"; return $false }
    return $true
}

# ---------------- main ----------------
Open-Port
try {
    if ($Boot) {
        # send the bootloader command and let go of the port at once:
        # once the chip is in ROM download mode the USB-CDC re-enumerates,
        # and holding the handle open wedges the port on Windows.
        Send-Byte 3
        Start-Sleep -Milliseconds 80
        [void](Read-Chunk 150)
        Send-Byte 1
        Start-Sleep -Milliseconds 250
        [void](Read-Chunk 250)
        Send-Text "import machine`nmachine.bootloader()`n"
        Send-Byte 4
        Start-Sleep -Milliseconds 300
        Write-Host "bootloader command sent; releasing port"
        return
    }
    if ($Watch -gt 0) {
        Write-Host ("watching {0} for {1} ms ..." -f $Port, $Watch)
        $s = Read-Chunk $Watch
        Write-Host $s
        return
    }

    if ($Send -ne "") {
        if ($Dst -eq "") { $Dst = "/" + (Split-Path $Send -Leaf) }
        Sync-Repl
        $ok = Upload-File $Send $Dst
        if (-not $ok) { exit 1 }
        return
    }

    $code = $Run
    if ($RunFile -ne "") {
        $code = [System.IO.File]::ReadAllText((Resolve-Path -LiteralPath $RunFile).Path)
        $code = $code -replace "`r`n", "`n"
    }
    if ($code -eq "") {
        # no code: just sync and show the prompt
        Sync-Repl
        Write-Host "(connected; no -Run / -Send given)"
        return
    }

    Sync-Repl
    $raw = Run-Raw ($code + "`n")
    $res = Split-RawResult $raw
    if ($res.out -ne "") { Write-Host $res.out }
    if ($res.err.Trim() -ne "") { Write-Host "---- stderr ----"; Write-Host $res.err }
    if (-not $res.ok) { exit 2 }
}
finally {
    if (-not $KeepPort) { Close-Port }
}
