# 用 Windows 自带的 .NET Framework 4 编译器把调试台编译成 UDI1调试台.exe，不用装任何软件。
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path $csc)) { $csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe' }
& $csc /nologo /target:winexe /codepage:65001 /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.Management.dll '/out:UDI1调试台.exe' UDI1Console.cs
if ($LASTEXITCODE -eq 0) { Write-Host '编译完成：UDI1调试台.exe' } else { Write-Host '编译失败' ; exit 1 }
