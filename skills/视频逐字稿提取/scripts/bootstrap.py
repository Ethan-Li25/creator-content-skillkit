#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T1 环境引导：把全部重型依赖装进技能自带的 .runtime/venv。

这样整个技能目录是自包含的 —— 换台机器只要拷过去 + 跑一次本脚本，
不需要碰系统 Python，也不会和 conda 环境打架。

用法：
  python scripts/bootstrap.py            # 首次安装
  python scripts/bootstrap.py --verify   # 只检查，不安装
  python scripts/bootstrap.py --force    # 删掉 venv 重装
"""

import argparse
import os
import platform
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(HERE)
RUNTIME = os.path.join(SKILL_DIR, ".runtime")
VENV = os.path.join(RUNTIME, "venv")
REQ = os.path.join(SKILL_DIR, "requirements.txt")

CORE_MODULES = [
    ("imageio_ffmpeg", "ffmpeg 二进制"),
    ("faster_whisper", "口播 ASR"),
    ("yt_dlp", "通用下载"),
    ("zhconv", "繁简统一后处理"),
]


def venv_python(root=VENV):
    """返回 venv 里的 python 路径（跨平台），不存在返回 None。"""
    for rel in (os.path.join("Scripts", "python.exe"), os.path.join("bin", "python")):
        p = os.path.join(root, rel)
        if os.path.isfile(p):
            return p
    return None


def run(cmd, label):
    print("  → %s" % label, flush=True)
    r = subprocess.run(cmd)
    return r.returncode


def pip_install(py, args, index=None):
    """装依赖，失败自动换源重试。

    很多机器上 pip 全局配了国内镜像，但镜像挂了 / 代理拦了，会报
    "from versions: none"。这时直连 PyPI 往往能通。
    """
    sources = []
    if index:
        sources.append(index)
    else:
        # 注意：不少机器 pip 全局配了国内镜像（如阿里云），实测可能被代理拦成 403，
        # 报 "from versions: none"。所以先直连 PyPI，再退国内源，最后试默认配置。
        sources.extend(["https://pypi.org/simple", "https://mirrors.aliyun.com/pypi/simple/", ""])

    for i, src in enumerate(sources):
        cmd = [py, "-m", "pip", "install"] + args
        if src:
            cmd += ["--index-url", src]
        print("  → pip install %s%s" % (" ".join(args[:2]), "  [源: %s]" % (src or "默认")), flush=True)
        code = run(cmd, "执行")
        if code == 0:
            return True
        if i + 1 < len(sources):
            print("    该源失败，换下一个", flush=True)
    return False


def verify(py):
    print("\n== 验证 ==")
    ok = True
    for mod, desc in CORE_MODULES:
        r = subprocess.run([py, "-c", "import %s" % mod], capture_output=True, text=True)
        good = r.returncode == 0
        if not good:
            ok = False
        print("  %s [核心] %-20s %s" % ("✓" if good else "✗", mod, desc))

    # ffmpeg 能不能真的跑起来
    r = subprocess.run(
        [py, "-c", "import imageio_ffmpeg,subprocess;"
                   "e=imageio_ffmpeg.get_ffmpeg_exe();"
                   "o=subprocess.run([e,'-version'],capture_output=True,text=True).stdout;"
                   "print(o.splitlines()[0] if o else '')"],
        capture_output=True, text=True,
    )
    if r.returncode == 0 and r.stdout.strip():
        print("  ✓ ffmpeg 可用: %s" % r.stdout.strip()[:70])
    else:
        ok = False
        print("  ✗ ffmpeg 不可用: %s" % (r.stderr or "")[:120])
    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--verify", action="store_true", help="只验证，不安装")
    ap.add_argument("--force", action="store_true", help="删除已有 venv 重装")
    ap.add_argument("--with-node", action="store_true", help="顺带装 playwright-core（抖音/视频号需要）")
    ap.add_argument("--index-url", default=None, help="指定 pip 源；不填则默认源失败后自动换 PyPI / 阿里云")
    args = ap.parse_args()

    py = venv_python()
    if args.verify:
        if not py:
            print("✗ 尚未创建 venv：%s" % VENV)
            print("  先跑 python scripts/bootstrap.py")
            return 1
        print("T1 解释器：%s" % py)
        return 0 if verify(py) else 1

    print("== 环境 ==")
    print("  技能目录 : %s" % SKILL_DIR)
    print("  基础解释器: %s (%s)" % (sys.executable, platform.python_version()))
    print("  目标 venv : %s" % VENV)

    if args.force and os.path.isdir(VENV):
        print("\n== 删除旧 venv ==")
        shutil.rmtree(VENV, ignore_errors=True)

    py = venv_python()
    if not py:
        print("\n== 创建 venv ==")
        os.makedirs(RUNTIME, exist_ok=True)
        run([sys.executable, "-m", "venv", VENV], "创建 %s" % VENV)
        py = venv_python()
        if not py:
            raise SystemExit("venv 创建失败，找不到解释器")
    else:
        print("\n== 复用已有 venv ==")

    print("\n== 安装核心依赖（逐字稿 + 下载）==")
    pip_install(py, ["--upgrade", "pip", "-q"], args.index_url)
    if not pip_install(py, ["-r", REQ], args.index_url):
        raise SystemExit("核心依赖安装失败：所有源都试过了。检查网络或代理，或用 --index-url 指定内网源。")

    if args.with_node:
        npm = shutil.which("npm")
        if npm:
            print("\n== playwright-core ==")
            subprocess.run([npm, "install", "playwright-core", "--no-audit", "--no-fund"], cwd=RUNTIME)
        else:
            print("\n  跳过 playwright-core：未找到 npm")

    ok = verify(py)
    print("\nT1 解释器：%s" % py)
    print("后续跑 T1 脚本都用它，例如：")
    print('  "%s" scripts/transcribe.py video.mp4' % py)
    return 0 if ok else 1


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    sys.exit(main())
