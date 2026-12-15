# UDI-1 bench serial helper.
# Sends one whole command line (with newline) in a single write, then reads the reply
# for a few seconds and prints it decoded as UTF-8.
# Usage:  powershell -NoProfile -ExecutionPolicy Bypass -File udi1_serial.ps1 -Cmd p
#         ... -Cmd c20 -Wait 30
param(
    [Parameter(Mandatory = $true)][string]$Cmd,
    [string]$Port = 'COM3',
    [int]$Baud = 115200,
    [double]$Wait = 1.5
)

[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$sp = New-Object System.IO.Ports.SerialPort $Port, $Baud, ([System.IO.Ports.Parity]::None), 8, ([System.IO.Ports.StopBits]::One)
$sp.Handshake = [System.IO.Ports.Handshake]::None
$sp.DtrEnable = $false
$sp.RtsEnable = $false
$sp.ReadTimeout = 100
$sp.Open()
try {
    Start-Sleep -Milliseconds 50
    $sp.DiscardInBuffer()
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($Cmd + "`n")
    $sp.Write($bytes, 0, $bytes.Length)

    $buf = New-Object System.Collections.Generic.List[byte]
    $deadline = (Get-Date).AddSeconds($Wait)
    while ((Get-Date) -lt $deadline) {
        $n = $sp.BytesToRead
        if ($n -gt 0) {
            $chunk = New-Object byte[] $n
            $got = $sp.Read($chunk, 0, $n)
            for ($i = 0; $i -lt $got; $i++) { $buf.Add($chunk[$i]) }
        } else {
            Start-Sleep -Milliseconds 20
        }
    }
    $text = [System.Text.Encoding]::UTF8.GetString($buf.ToArray())
    if ($text.Length -eq 0) { Write-Output '(no reply)' } else { Write-Output $text }
}
finally {
    $sp.Close()
}
