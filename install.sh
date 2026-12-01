#!/usr/bin/env bash
# 新媒体运营 Skill 套件 · 一键安装（macOS / Linux）
# 用法：
#   ./install.sh                      完整安装（复制 + 重建 Python 环境 + 自检）
#   ./install.sh --verify             只检查环境与包完整性，不写入
#   ./install.sh --skip-bootstrap     只复制技能，跳过 pip 安装
#   ./install.sh --target ~/my-skills 安装到自定义目录
#   ./install.sh --force              覆盖同名技能且不保留备份
set -uo pipefail

TARGET="${HOME}/.trae-cn/skills"
SKIP_BOOTSTRAP=0
FORCE=0
VERIFY=0

while [ $# -gt 0 ]; do
  case "$1" in
    --target) TARGET="$2"; shift 2 ;;
    --skip-bootstrap) SKIP_BOOTSTRAP=1; shift ;;
    --force) FORCE=1; shift ;;
    --verify) VERIFY=1; shift ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "未知参数: $1"; exit 1 ;;
  esac
done

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$HERE/skills"

ok()   { printf '  [OK]   %s\n' "$1"; }
warn() { printf '  [WARN] %s\n' "$1"; }
fail() { printf '  [FAIL] %s\n' "$1"; }
step() { printf '\n==> %s\n' "$1"; }

echo "=============================================="
echo "  新媒体运营 Skill 套件 · 安装程序"
echo "  目标目录: $TARGET"
echo "=============================================="

# ---------- 1. 包完整性 ----------
step "1/4 检查技能包"
if [ ! -d "$SRC" ]; then fail "找不到 skills 目录: $SRC"; exit 1; fi
for name in "口播内容复刻" "自媒体内容入库" "自媒体内容蒸馏" "视频逐字稿提取"; do
  if [ ! -d "$SRC/$name" ]; then fail "缺少技能目录: $name"; exit 1; fi
  if [ -f "$SRC/$name/SKILL.md" ]; then ok "$name  SKILL.md 就绪"; else warn "$name 缺少 SKILL.md"; fi
done

# ---------- 2. 运行环境 ----------
step "2/4 检查运行环境"
PY=""
for cand in python3 python; do
  if command -v "$cand" >/dev/null 2>&1; then
    if "$cand" -c 'import sys;raise SystemExit(0 if sys.version_info[:2]>=(3,10) else 1)' 2>/dev/null; then
      PY="$cand"; break
    fi
  fi
done
if [ -n "$PY" ]; then ok "Python $("$PY" -c 'import sys;print("%d.%d"%sys.version_info[:2])') ($PY)"; else fail "未找到 Python 3.10+"; fi

if command -v node >/dev/null 2>&1; then ok "Node.js $(node --version)"; else warn "未检测到 Node.js（浏览器路线需要）"; fi

if [ -d "/Applications/Google Chrome.app" ] || [ -d "/Applications/Microsoft Edge.app" ] || command -v google-chrome >/dev/null 2>&1 || command -v chromium >/dev/null 2>&1; then
  ok "已找到 Chrome / Chromium / Edge"
else
  warn "未找到 Chrome 或 Edge（浏览器路线需要）"
fi

if [ -d "$SRC/视频逐字稿提取/.runtime/node_modules/playwright-core" ]; then
  ok "包内 playwright-core 就绪"
else
  warn "包内缺少 playwright-core"
fi

if command -v lark-cli >/dev/null 2>&1; then ok "lark-cli 已安装"; else warn "未检测到 lark-cli（技能 2/3/4 写入飞书需要）"; fi

if [ "$VERIFY" = "1" ]; then
  echo ""
  echo "[Verify] 仅检查，未做任何写入。"
  exit 0
fi

if [ -z "$PY" ] && [ "$SKIP_BOOTSTRAP" = "0" ]; then
  fail "缺少 Python，无法重建运行环境。可加 --skip-bootstrap 只复制技能。"
  exit 1
fi

# ---------- 3. 复制技能 ----------
step "3/4 安装技能到 $TARGET"
mkdir -p "$TARGET"
STAMP="$(date +%Y%m%d-%H%M%S)"
for name in "口播内容复刻" "自媒体内容入库" "自媒体内容蒸馏" "视频逐字稿提取"; do
  dest="$TARGET/$name"
  if [ -e "$dest" ]; then
    if [ "$FORCE" = "1" ]; then
      rm -rf "$dest"; warn "已覆盖旧版本（未备份）: $name"
    else
      mv "$dest" "$dest.bak-$STAMP"; warn "旧版本已备份: $name.bak-$STAMP"
    fi
  fi
  cp -R "$SRC/$name" "$dest"
  ok "已安装 $name"
done

# ---------- 4. 重建 Python 环境 ----------
step "4/4 重建 视频逐字稿提取 的 Python 环境"
if [ "$SKIP_BOOTSTRAP" = "1" ]; then
  warn "已按参数跳过。需要时手动执行："
  echo "      cd \"$TARGET/视频逐字稿提取\" && $PY scripts/bootstrap.py"
else
  cd "$TARGET/视频逐字稿提取" || { fail "无法进入技能目录"; exit 1; }
  echo "  → 安装依赖（首次约 2-5 分钟，需联网）..."
  if ! "$PY" scripts/bootstrap.py; then
    fail "bootstrap.py 执行失败"
    warn "复制已完成，但依赖安装失败。可重试： cd \"$TARGET/视频逐字稿提取\" && $PY scripts/bootstrap.py"
    exit 1
  fi
  "$PY" scripts/bootstrap.py --verify
  echo "  → 环境自检..."
  "$PY" scripts/env_check.py
  ok "Python 环境就绪"
fi

echo ""
echo "=============================================="
echo "  安装完成"
echo "=============================================="
echo "后续步骤："
echo "  1) 授权飞书： lark-cli auth login"
echo "  2) 完全退出并重开 Trae，使技能被重新扫描"
echo "  3) 在 Trae 中确认四套技能已出现"
echo ""
echo "详细说明见本目录 README.md"
