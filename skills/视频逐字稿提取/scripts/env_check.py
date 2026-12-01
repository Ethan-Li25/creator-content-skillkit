#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""视频链接 → 逐字稿 —— 环境自检。

零依赖（只用标准库），可以在任何解释器上跑；它会告诉你 venv 是否就绪。

档位：
  T0   链接归一化 + 元信息（零依赖）
  T1   逐字稿全量：下载原片 + 字幕解析 + 本地 ASR（依赖装在技能自带 .runtime/venv）

用法：
  python scripts/env_check.py
  python scripts/env_check.py --json
"""

import argparse
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(HERE)
RUNTIME = os.path.join(SKILL_DIR, ".runtime")
VENV = os.path.join(RUNTIME, "venv")

PY_MODULES = [
    ("imageio_ffmpeg", "ffmpeg 二进制（自带完整解码器）"),
    ("faster_whisper", "口播语音转文字"),
    ("yt_dlp", "B站/YouTube/TikTok 通用下载"),
    ("zhconv", "繁简统一后处理"),
]


def which(*names):
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None


def venv_python():
    for rel in (os.path.join("Scripts", "python.exe"), os.path.join("bin", "python")):
        p = os.path.join(VENV, rel)
        if os.path.isfile(p):
            return p
    return None


def run(cmd, timeout=60):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace")
        out = (r.stdout or "").strip() or (r.stderr or "").strip()
        return r.returncode, out
    except Exception as e:  # noqa: BLE001
        return -1, "ERROR: %s" % e


def has_module(py, mod):
    if py == sys.executable:
        try:
            import importlib.util
            return importlib.util.find_spec(mod) is not None
        except Exception:  # noqa: BLE001
            return False
    code, _ = run([py, "-c", "import %s" % mod], timeout=60)
    return code == 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    t1_py = venv_python() or sys.executable
    # 判断 t1_py 是不是技能自带 venv 里的解释器：按路径前缀比，
    # 不能比 t1_py != sys.executable —— 用 venv 解释器跑本脚本时两者相等，会误判
    def _in_venv(py):
        try:
            return os.path.realpath(py).lower().startswith(os.path.realpath(VENV).lower() + os.sep)
        except Exception:  # noqa: BLE001
            return False

    using_venv = _in_venv(t1_py)

    r = {"python": {"version": sys.version.split()[0], "exe": sys.executable},
         "t1_python": {"path": t1_py, "is_venv": using_venv},
         "bins": {}, "modules": {}, "tiers": {}}

    ffmpeg_path = which("ffmpeg")
    node = which("node")
    npx = which("npx")

    r["bins"]["ffmpeg"] = {"path": ffmpeg_path, "ok": bool(ffmpeg_path), "note": "系统 ffmpeg（可选，venv 里有 imageio-ffmpeg 即可）"}
    r["bins"]["node"] = {"path": node, "ok": bool(node),
                         "version": (run([node, "--version"])[1] if node else None),
                         "note": "视频号渲染 / 抖音取详情"}
    r["bins"]["npx"] = {"path": npx, "ok": bool(npx), "note": "playwright 调用"}

    pw_local = os.path.isdir(os.path.join(RUNTIME, "node_modules", "playwright-core"))
    pw_global = False
    if node:
        pw_global = run([node, "-e", "try{require.resolve('playwright-core');console.log('yes')}catch(e){console.log('no')}"])[1].endswith("yes")
    r["bins"]["playwright-core"] = {"ok": pw_local or pw_global, "local": pw_local,
                                    "note": "视频号/抖音浏览器路线"}

    for mod, desc in PY_MODULES:
        r["modules"][mod] = {"ok": has_module(t1_py, mod), "desc": desc}

    # venv 里的真 ffmpeg 能不能跑
    ffmpeg_ok = False
    if r["modules"].get("imageio_ffmpeg", {}).get("ok"):
        code, out = run([t1_py, "-c",
                         "import imageio_ffmpeg,subprocess;e=imageio_ffmpeg.get_ffmpeg_exe();"
                         "print(subprocess.run([e,'-version'],capture_output=True,text=True).stdout.splitlines()[0])"])
        ffmpeg_ok = code == 0 and bool(out)
        r["bins"]["ffmpeg"]["imageio_path"] = out[:80] if ffmpeg_ok else None
    r["bins"]["ffmpeg"]["ok"] = ffmpeg_ok or bool(ffmpeg_path)

    has_asr = r["modules"].get("faster_whisper", {}).get("ok")
    has_ytdlp = r["modules"].get("yt_dlp", {}).get("ok")

    r["tiers"] = {
        "T0_meta": {"ok": True, "desc": "链接归一化 + 元信息 — 零依赖"},
        "T1_transcript": {"ok": bool(ffmpeg_ok or ffmpeg_path) and has_asr, "desc": "本地 ASR 逐字稿"},
        "T1_subtitle": {"ok": has_ytdlp, "desc": "B站/YouTube/TikTok 下载 + 字幕解析"},
        "browser_platforms": {"ok": bool(node) and (pw_local or pw_global), "desc": "抖音/视频号浏览器路线"},
    }

    if args.json:
        sys.stdout.write(json.dumps(r, ensure_ascii=False, indent=2))
        return 0

    w = sys.stdout.write
    w("=" * 70 + "\n")
    w(" 视频链接 → 逐字稿 · 环境自检\n")
    w("=" * 70 + "\n")
    w("当前解释器 : Python %s\n" % r["python"]["version"])
    w("T1 解释器  : %s %s\n" % (t1_py, "（技能自带 venv ✓ 可迁移）" if using_venv else "（系统解释器，未建 venv）"))
    w("\n二进制\n")
    for k in ("ffmpeg", "node", "npx", "playwright-core"):
        v = r["bins"][k]
        extra = v.get("imageio_path") or v.get("path") or v.get("version") or ""
        w("  %s %-16s %-46s %s\n" % ("✓" if v.get("ok") else "✗", k, str(extra)[:46], v.get("note", "")))
    w("\nT1 模块（检查的是上面那个 T1 解释器）\n")
    for k, v in r["modules"].items():
        w("  %s %-24s %s\n" % ("✓" if v["ok"] else "✗", k, v["desc"]))
    w("\n能力档位\n")
    for k, v in r["tiers"].items():
        w("  %s %-22s %s\n" % ("✓" if v["ok"] else "✗", k, v["desc"]))

    todo = []
    if not using_venv or not all(v["ok"] for v in r["modules"].values()):
        todo.append("python scripts/bootstrap.py      # 建 venv 并装齐 T1 依赖（推荐，可迁移）")
    if not (pw_local or pw_global):
        todo.append("python scripts/bootstrap.py --with-node   # 顺带装 playwright-core")
    if todo:
        w("\n补齐方式\n")
        for t in todo:
            w("  " + t + "\n")
        w("\n  venv 位置：%s\n" % VENV)
        w("  T1 脚本请用：\"%s\" scripts/transcript.py \"<链接>\"\n" % t1_py)
    else:
        w("\n全档位就绪。\n")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    sys.exit(main())
