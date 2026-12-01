<#
  新媒体运营 Skill 套件 · 一键安装（Windows）
  用法：
    .\install.ps1                      完整安装（复制 + 重建 Python 环境 + 自检）
    .\install.ps1 -Verify              只检查环境与包完整性，不写入
    .\install.ps1 -SkipBootstrap       只复制技能，跳过 pip 安装
    .\install.ps1 -TargetDir "D:\x"    安装到自定义目录
    .\install.ps1 -Force               覆盖同名技能且不保留备份
#>
[CmdletBinding()]
param(
    [string]$TargetDir = (Join-Path $env:USERPROFILE ".trae-cn\skills"),
    [switch]$SkipBootstrap,
    [switch]$Force,
    [switch]$Verify
)

$ErrorActionPreference = "Stop"

function Say  ($m) { Write-Host $m }
function Step ($m) { Write-Host "`n==> $m" -ForegroundColor Cyan }
function Ok   ($m) { Write-Host "  [OK]   $m" -ForegroundColor Green }
function Warn ($m) { Write-Host "  [WARN] $m" -ForegroundColor Yellow }
function Fail ($m) { Write-Host "  [FAIL] $m" -ForegroundColor Red }

Say "=============================================="
Say "  新媒体运营 Skill 套件 · 安装程序"
Say "  目标目录: $TargetDir"
Say "=============================================="

# ---------- 1. 包完整性 ----------
Step "1/4 检查技能包"
$skillsSrc = Join-Path $PSScriptRoot "skills"
if (-not (Test-Path $skillsSrc)) {
    Fail "找不到 skills 目录：$skillsSrc"
    exit 1
}
$skillDirs = @(Get-ChildItem $skillsSrc -Directory)
$expected = @("口播内容复刻", "自媒体内容入库", "自媒体内容蒸馏", "视频逐字稿提取")
$missing = @()
foreach ($e in $expected) {
    if (-not ($skillDirs.Name -contains $e)) { $missing += $e }
}
if ($missing.Count -gt 0) {
    Fail ("缺少技能目录: " + ($missing -join ", "))
    exit 1
}
foreach ($d in $skillDirs) {
    $md = Join-Path $d.FullName "SKILL.md"
    if (Test-Path $md) { Ok "$($d.Name)  SKILL.md 就绪" }
    else { Warn "$($d.Name) 缺少 SKILL.md" }
}

# ---------- 2. 运行环境 ----------
Step "2/4 检查运行环境"

$pythonExe = $null; $pythonVer = $null
foreach ($cand in @("python", "py", "python3")) {
    if (Get-Command $cand -ErrorAction SilentlyContinue) {
        try {
            $v = (& $cand -c "import sys;print('%d.%d'%sys.version_info[:2])" 2>$null)
            if ($LASTEXITCODE -eq 0 -and $v) {
                $p = $v.Trim().Split('.')
                if ([int]$p[0] -eq 3 -and [int]$p[1] -ge 10) {
                    $pythonExe = $cand; $pythonVer = $v.Trim(); break
                }
            }
        } catch { }
    }
}
if ($pythonExe) { Ok "Python $pythonVer ($pythonExe)" }
else { Fail "未找到 Python 3.10+，请先安装：https://www.python.org/downloads/（勾选 Add to PATH）" }

if (Get-Command node -ErrorAction SilentlyContinue) {
    Ok "Node.js $((& node --version))"
} else {
    Warn "未检测到 Node.js（抖音/视频号浏览器路线需要，其余功能不受影响）"
}

$browsers = @(
    (Join-Path $env:ProgramFiles "Google\Chrome\Application\chrome.exe"),
    (Join-Path ${env:ProgramFiles(x86)} "Google\Chrome\Application\chrome.exe"),
    (Join-Path ${env:ProgramFiles(x86)} "Microsoft\Edge\Application\msedge.exe"),
    (Join-Path $env:ProgramFiles "Microsoft\Edge\Application\msedge.exe")
)
if ($browsers | Where-Object { Test-Path $_ }) {
    Ok "已找到 Chrome / Edge"
} else {
    Warn "未找到 Chrome 或 Edge（抖音详情、视频号预览需要）"
}

$nodeModules = Join-Path $PSScriptRoot "skills\视频逐字稿提取\.runtime\node_modules\playwright-core"
if (Test-Path $nodeModules) { Ok "包内 playwright-core 就绪（无需 npm install）" }
else { Warn "包内缺少 playwright-core，浏览器路线需执行：npx playwright-core install chromium" }

if (Get-Command lark-cli -ErrorAction SilentlyContinue) { Ok "lark-cli 已安装" }
else { Warn "未检测到 lark-cli（技能 2/3/4 写入飞书知识库需要，装好后执行 lark-cli auth login）" }

if ($Verify) {
    Say "`n[Verify] 仅检查，未做任何写入。"
    $freeGB = [math]::Round((Get-PSDrive C).Free / 1GB, 1)
    Say "磁盘可用（C:）: $freeGB GB（建议 ≥ 2GB）"
    exit 0
}

if (-not $pythonExe -and -not $SkipBootstrap) {
    Fail "缺少 Python，无法重建运行环境。可加 -SkipBootstrap 只复制技能。"
    exit 1
}

# ---------- 3. 复制技能 ----------
Step "3/4 安装技能到 $TargetDir"
if (-not (Test-Path $TargetDir)) {
    New-Item -ItemType Directory -Force -Path $TargetDir | Out-Null
}
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
foreach ($d in $skillDirs) {
    $dest = Join-Path $TargetDir $d.Name
    if (Test-Path $dest) {
        if ($Force) {
            Remove-Item $dest -Recurse -Force
            Warn "已覆盖旧版本（未备份）: $($d.Name)"
        } else {
            $bak = "$dest.bak-$stamp"
            Move-Item $dest $bak
            Warn "旧版本已备份: $($d.Name).bak-$stamp"
        }
    }
    Copy-Item $d.FullName $dest -Recurse -Force
    Ok "已安装 $($d.Name)"
}

# ---------- 4. 重建 Python 环境 ----------
Step "4/4 重建 视频逐字稿提取 的 Python 环境"
if ($SkipBootstrap) {
    Warn "已按参数跳过。需要时手动执行："
    Say  "      cd `"$TargetDir\视频逐字稿提取`""
    Say  "      python scripts\bootstrap.py"
} else {
    $skillDir = Join-Path $TargetDir "视频逐字稿提取"
    Push-Location $skillDir
    try {
        Say "  → 安装依赖（首次约 2-5 分钟，需联网）..."
        & $pythonExe "scripts\bootstrap.py"
        if ($LASTEXITCODE -ne 0) { throw "bootstrap.py 执行失败" }
        & $pythonExe "scripts\bootstrap.py" "--verify"
        Say "  → 环境自检..."
        & $pythonExe "scripts\env_check.py"
    } catch {
        Fail $_.Exception.Message
        Warn "复制已完成，但依赖安装失败。可重试："
        Say  "      cd `"$skillDir`""
        Say  "      python scripts\bootstrap.py"
        Pop-Location
        exit 1
    } finally {
        Pop-Location
    }
    Ok "Python 环境就绪"
}

# ---------- 完成 ----------
Say "`n=============================================="
Say "  安装完成"
Say "=============================================="
Say "后续步骤："
Say "  1) 授权飞书： lark-cli auth login"
Say "  2) 完全退出并重开 Trae，使技能被重新扫描"
Say "  3) 在 Trae 中确认四套技能已出现"
Say ""
Say "详细说明见本目录 README.md"
