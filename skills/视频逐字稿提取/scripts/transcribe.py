#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T1 逐字稿：本地语音转文字（faster-whisper）。

在技能自带 venv 里跑：
  "%SKILL%\\.runtime\\venv\\Scripts\\python.exe" scripts/transcribe.py video.mp4

产出：
  <同名>.txt   带时间戳的逐句文本（中文统一为简体）
  <同名>.json  原始分段（start/end/text），供报告和交叉校验使用

首次运行会下载模型（base 约 150MB，small 约 500MB），之后走本地缓存。
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile


def ffmpeg_exe():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        import shutil
        return shutil.which("ffmpeg")


def probe_duration(ffmpeg, path):
    """用 ffmpeg -i 的输出里读时长，避免依赖 ffprobe。"""
    r = subprocess.run([ffmpeg, "-i", path], capture_output=True, text=True, errors="replace")
    txt = (r.stderr or "") + (r.stdout or "")
    for line in txt.splitlines():
        if "Duration:" in line:
            try:
                hms = line.split("Duration:")[1].split(",")[0].strip()
                h, m, s = hms.split(":")
                return int(h) * 3600 + int(m) * 60 + float(s)
            except Exception:  # noqa: BLE001
                return None
    return None


def extract_audio(ffmpeg, src, dst):
    """抽 16k 单声道 wav —— whisper 的标准输入，顺带兼容只有视频轨的异常情况。"""
    cmd = [ffmpeg, "-y", "-i", src, "-vn", "-ac", "1", "-ar", "16000",
           "-f", "wav", "-loglevel", "error", dst]
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    if r.returncode != 0 or not os.path.isfile(dst) or os.path.getsize(dst) < 1024:
        raise RuntimeError("抽音轨失败（可能没有音频轨）：%s" % (r.stderr or "")[:300])
    return dst


def fmt_ts(sec):
    m, s = divmod(sec, 60)
    h, m = divmod(int(m), 60)
    return "%02d:%02d:%05.2f" % (h, m, s)


def to_simplified(text):
    """繁 → 简兜底后处理。

    whisper 对中文默认倾向输出繁体，initial_prompt 只能压住一部分
    （实测 5 分钟视频前 2 分钟繁体、后段被 prompt 掰回简体，仍会混排）。
    这里用 zhconv 统一转简体；没装这个库就原样返回，不影响主流程。
    """
    if not text:
        return text
    try:
        from zhconv import convert
        return convert(text, "zh-hans")
    except ImportError:
        return text


def reachable(url, timeout=4):
    import urllib.request
    try:
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "Mozilla/5.0"})
        urllib.request.urlopen(req, timeout=timeout)
        return True
    except Exception:  # noqa: BLE001
        return False


def pick_hf_endpoint(explicit=None):
    """选模型下载源。

    huggingface.co 在国内基本不通，走本地代理还常被 502。hf-mirror.com 是常用镜像。
    必须在 import faster_whisper 之前设好 HF_ENDPOINT —— huggingface_hub 是导入时读这个变量的。
    """
    if explicit:
        return explicit
    if os.environ.get("HF_ENDPOINT"):
        return os.environ["HF_ENDPOINT"]
    if reachable("https://huggingface.co"):
        return None
    if reachable("https://hf-mirror.com"):
        return "https://hf-mirror.com"
    return None


def main():
    ap = argparse.ArgumentParser(description="本地语音转文字（faster-whisper）")
    ap.add_argument("input", help="视频或音频文件")
    ap.add_argument("--model", default="auto", help="tiny/base/small/medium，默认按时长自动选")
    ap.add_argument("--lang", default="zh", help="语言代码，默认 zh；auto 表示自动检测")
    ap.add_argument("--out", help="输出前缀（默认与输入同名）")
    ap.add_argument("--device", default="cpu", help="cpu 或 cuda")
    ap.add_argument("--no-t2s", action="store_true", help="关闭中文输出繁→简后处理（默认开启）")
    ap.add_argument("--hf-endpoint", default=None, help="模型下载源，如 https://hf-mirror.com")
    args = ap.parse_args()

    if not os.path.isfile(args.input):
        print("找不到文件：%s" % args.input)
        return 2

    # 必须在导入 faster_whisper 之前确定下载源
    endpoint = pick_hf_endpoint(args.hf_endpoint)
    if endpoint:
        os.environ["HF_ENDPOINT"] = endpoint
    # 镜像站不支持 Xet 传输协议，不关掉会报 401 CAS Client Error
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")

    try:
        from faster_whisper import WhisperModel
    except ImportError:
        print("缺少 faster-whisper。先跑：python scripts/bootstrap.py")
        return 2

    ffmpeg = ffmpeg_exe()
    if not ffmpeg:
        print("缺少 ffmpeg（imageio-ffmpeg）。先跑：python scripts/bootstrap.py")
        return 2

    dur = probe_duration(ffmpeg, args.input)
    if args.model == "auto":
        # 短视频默认就用 small：base 在中文口播上错字明显偏多（同音字、断句碎），
        # 而 60 秒音频用 small 在 CPU 上也就几十秒，不值得为省这点时间牺牲准确率。
        model = "base" if (dur or 0) < 15 else "small"
    else:
        model = args.model

    print("文件  : %s" % os.path.basename(args.input))
    print("时长  : %s" % ("%.1fs" % dur if dur else "未知"))
    print("模型  : %s (%s)" % (model, args.device))
    print("下载源: %s" % (os.environ.get("HF_ENDPOINT") or "huggingface.co"))
    print("ffmpeg: %s" % ffmpeg)
    sys.stdout.flush()

    tmpdir = tempfile.mkdtemp(prefix="vle_asr_")
    wav = os.path.join(tmpdir, "audio.wav")
    try:
        extract_audio(ffmpeg, args.input, wav)
        wm = WhisperModel(model, device=args.device, compute_type="int8")
        lang = None if args.lang == "auto" else args.lang
        segments, info = wm.transcribe(
            wav,
            language=lang,
            vad_filter=True,
            beam_size=5,
            word_timestamps=False,
            # whisper 对中文默认倾向输出繁体，且容易顺着上文编下去。
            # 给一段简体普通话的 prompt 能把输出掰到简体，并稳定书面语风格；
            #  prompt 压不住的部分再由 zhconv 后处理统一（见 to_simplified）。
            initial_prompt="以下是普通话的简体中文内容，使用简体字。" if (lang in (None, "zh")) else None,
            condition_on_previous_text=False,
        )
        print("检测语言: %s (p=%.2f)" % (info.language, info.language_probability))

        # 检测/指定为中文时才做繁简统一；auto 检测成别的语言不动原文
        do_t2s = (not args.no_t2s) and info.language == "zh"
        if do_t2s:
            try:
                import zhconv  # noqa: F401
                print("繁简后处理: zhconv t2s 已启用")
            except ImportError:
                do_t2s = False
                print("繁简后处理: 未装 zhconv，跳过（pip install zhconv 可启用）")

        segs = []
        for s in segments:
            text = s.text.strip()
            if do_t2s:
                text = to_simplified(text)
            segs.append({"start": round(s.start, 2), "end": round(s.end, 2), "text": text})
            print("  [%s → %s] %s" % (fmt_ts(s.start), fmt_ts(s.end), text))
    finally:
        try:
            os.remove(wav)
            os.rmdir(tmpdir)
        except OSError:
            pass

    if not segs:
        print("\n没有识别到语音（可能是纯音乐 / 无人声 / 无音轨）。")
        return 1

    prefix = args.out or os.path.splitext(args.input)[0]
    txt_path = prefix + ".txt"
    json_path = prefix + ".json"
    with open(txt_path, "w", encoding="utf-8") as f:
        for s in segs:
            f.write("[%s → %s] %s\n" % (fmt_ts(s["start"]), fmt_ts(s["end"]), s["text"]))
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump({"source": os.path.basename(args.input), "model": model,
                   "language": info.language, "duration_sec": dur,
                   "segments": segs}, f, ensure_ascii=False, indent=2)

    print("\n共 %d 段，%d 字" % (len(segs), sum(len(s["text"]) for s in segs)))
    print("已写出：%s" % txt_path)
    print("        %s" % json_path)
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    sys.exit(main())
