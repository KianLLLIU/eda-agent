<#
.SYNOPSIS
    构建 EDA Agent 便携版 exe + Inno Setup 安装包 + 完整交付 zip。

.DESCRIPTION
    步骤：
      1. PyInstaller 打包 dist/EDA-Agent.exe
      2. 定位 ISCC.exe；找不到时尝试 winget 安装 Inno Setup
      3. 编译 installer/EDA-Agent.iss -> dist/installer/EDA-Agent-Setup-vX.Y.Z.exe
      4. 打完整交付包 zip

    用法：
      powershell -ExecutionPolicy Bypass -File scripts\build_installer.ps1
      powershell -ExecutionPolicy Bypass -File scripts\build_installer.ps1 -SkipExe

.NOTES
    本机没有 Inno Setup 且 winget 不可用时，脚本会以退出码 2 结束并打印安装指引；
    便携版 exe 仍会正常产出，不影响使用。
#>
param(
    [switch]$SkipExe,
    [string]$Python = ""
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

if (-not $Python) {
    if ($env:EDA_AGENT_PYTHON) { $Python = $env:EDA_AGENT_PYTHON }
    elseif (Test-Path "C:\Users\Kevin L\.workbuddy\binaries\python\envs\default\Scripts\python.exe") {
        $Python = "C:\Users\Kevin L\.workbuddy\binaries\python\envs\default\Scripts\python.exe"
    } else { $Python = "python" }
}
Write-Host "[1/4] Python: $Python"

if (-not $SkipExe) {
    Write-Host "[2/4] Building portable exe with PyInstaller..."
    & $Python -m PyInstaller --clean -y packaging/eda_agent_desktop.spec
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit code $LASTEXITCODE" }
    if (-not (Test-Path "dist/EDA-Agent.exe")) { throw "dist/EDA-Agent.exe not found" }
} else {
    Write-Host "[2/4] Skip exe build"
    if (-not (Test-Path "dist/EDA-Agent.exe")) { throw "dist/EDA-Agent.exe missing; run without -SkipExe" }
}

function Find-Iscc {
    $candidates = @(
        "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
        "C:\Program Files\Inno Setup 6\ISCC.exe",
        "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
        "$env:LOCALAPPDATA\Programs\Inno Setup 5\ISCC.exe"
    )
    foreach ($c in $candidates) { if (Test-Path $c) { return $c } }
    $cmd = Get-Command ISCC.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return $null
}

$iscc = Find-Iscc
if (-not $iscc) {
    Write-Host "[3/4] ISCC.exe not found, trying winget..."
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        winget install --id JRSoftware.InnoSetup -e --silent `
            --accept-package-agreements --accept-source-agreements | Out-Host
        $iscc = Find-Iscc
    }
}

if (-not $iscc) {
    Write-Host "[3/4] Inno Setup is unavailable." -ForegroundColor Yellow
    Write-Host "      Portable exe is ready at dist\EDA-Agent.exe"
    Write-Host "      To build the installer, install Inno Setup 6:"
    Write-Host "        winget install --id JRSoftware.InnoSetup -e"
    Write-Host "      then re-run: powershell -ExecutionPolicy Bypass -File scripts\build_installer.ps1 -SkipExe"
    exit 2
}

Write-Host "[3/4] Compiling installer with $iscc"
New-Item -ItemType Directory -Force -Path "dist/installer" | Out-Null
& $iscc "installer/EDA-Agent.iss"
if ($LASTEXITCODE -ne 0) { throw "ISCC failed with exit code $LASTEXITCODE" }

Write-Host "[4/4] Packaging delivery zip..."
$version = (Select-String -Path "backend/config.py" -Pattern 'APP_VERSION = "([^"]+)"').Matches[0].Groups[1].Value
$zip = "dist/EDA-Agent-v$version-完整交付包.zip"
if (Test-Path $zip) { Remove-Item $zip -Force }
$items = @("dist/EDA-Agent.exe", "README.md")
if (Test-Path "docs/EDA-Agent-v$version-使用说明.txt") { $items += "docs/EDA-Agent-v$version-使用说明.txt" }
if (Test-Path "docs/设计质量评分系统说明-v3.0.md") { $items += "docs/设计质量评分系统说明-v3.0.md" }
if (Test-Path "dist/installer") { $items += (Get-ChildItem "dist/installer/*.exe" | ForEach-Object FullName) }
Compress-Archive -Path $items -DestinationPath $zip -Force

Write-Host "DONE"
Get-ChildItem "dist/EDA-Agent.exe", "dist/installer/*.exe", $zip -ErrorAction SilentlyContinue |
    Select-Object Name, @{N = "MB"; E = { [math]::Round($_.Length / 1MB, 1) } } | Format-Table
