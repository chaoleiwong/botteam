$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

# Find Python 3
$PyExe = $null
if (Get-Command py -ErrorAction SilentlyContinue) {
    $PyExe = "py"
    $PyArgs = @("-3")
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    $PyExe = "python"
    $PyArgs = @()
} else {
    Write-Error "未找到 Python 3，请先安装 Python 3.10+ (https://www.python.org/downloads/)"
}

Write-Host "[1/4] 创建独立虚拟环境 .venv ..." -ForegroundColor Cyan
if (-not (Test-Path "$Root\.venv\Scripts\python.exe")) {
    & $PyExe @PyArgs -m venv "$Root\.venv"
}

$VenvPy = "$Root\.venv\Scripts\python.exe"
Write-Host "[2/4] 安装依赖 (textual, rich, openpyxl, pypdf) ..." -ForegroundColor Cyan
& $VenvPy -m pip install -q --upgrade pip
& $VenvPy -m pip install -q -r "$Root\requirements.txt"

Write-Host "[3/4] 生成全局命令 botteam.cmd ..." -ForegroundColor Cyan
$BinDir = Join-Path $env:USERPROFILE ".local\bin"
New-Item -ItemType Directory -Force -Path $BinDir | Out-Null
$CmdPath = Join-Path $BinDir "botteam.cmd"
$CmdBody = @"
@echo off
setlocal
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
"$VenvPy" "$Root\botteam.py" %*
"@
Set-Content -Path $CmdPath -Value $CmdBody -Encoding ASCII

# Ensure %USERPROFILE%\.local\bin is in User PATH
$UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
if (-not $UserPath) { $UserPath = "" }
if ($UserPath -notlike "*$BinDir*") {
    $NewPath = if ($UserPath) { "$UserPath;$BinDir" } else { $BinDir }
    [Environment]::SetEnvironmentVariable("Path", $NewPath, "User")
    $env:Path = "$env:Path;$BinDir"
    Write-Host "  已将 $BinDir 加入用户 PATH 环境变量" -ForegroundColor Green
}

Write-Host "[4/4] 运行 botteam doctor 连通性自检 ..." -ForegroundColor Cyan
$env:PYTHONUTF8 = "1"
& $VenvPy "$Root\botteam.py" doctor
Write-Host "`n安装完成！重新打开 PowerShell/Windows Terminal 后直接输入: botteam" -ForegroundColor Green
