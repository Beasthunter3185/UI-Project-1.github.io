# Builds dist\CommandCenter.exe with the C# compiler that is part of Windows. Installs nothing.
$ErrorActionPreference = "Stop"
$csc = Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319\csc.exe"
$dist = Join-Path $PSScriptRoot "..\..\dist"
New-Item -ItemType Directory -Force $dist | Out-Null
$out = Join-Path (Resolve-Path $dist) "CommandCenter.exe"
& $csc /nologo /target:winexe /platform:anycpu /optimize+ /warnaserror+ "/out:$out" "/win32icon:$PSScriptRoot\app.ico" `
    /r:System.dll /r:System.Drawing.dll /r:System.Windows.Forms.dll "$PSScriptRoot\CommandCenter.cs"
if ($LASTEXITCODE -ne 0) { throw "the compiler reported errors" }
Write-Output "Built $out"
