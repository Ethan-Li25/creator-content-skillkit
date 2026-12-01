#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""视频链接 → 逐字稿：统一入口。

一条链接进来，按平台分发到对应提取路线，输出「基本信息 + 带时间戳的逐字稿」。

用法（必须用技能自带 venv 的解释器，yt-dlp / faster-whisper 都装在那里）：
  ".runtime/venv/Scripts/python.exe" scripts/transcript.py "<链接>"
  ".runtime/venv/Scripts/python.exe" scripts/transcript.py "<链接>" --out-dir out/
  ".runtime/venv/Scripts/python.exe" scripts/transcript.py "<链接>" --keep-cache --model base

平台分发：
  抖音           node dy_transcript.js（三级管线：AI逐字稿 → 官方字幕轨 → ASR 兜底）
  视频号         node sph_fetch.js（免费文案档）
                  --yuanbao 时走 sph_media.js 元宝解析拿无水印原片 → ASR 真逐字稿
                  （首次需微信扫码登录元宝，登录态存 .runtime/yuanbao-profile 长期有效）
  B站            yt-dlp 下载 + player/v2 字幕探测（CC/AI）→ 有字幕解析，无字幕 ASR
  YouTube/TikTok/
  快手/普通网页   yt-dlp 下载 + info 字幕探测 → 有字幕解析，无字幕 ASR

缓存策略：ASR 需要的视频下载到 .runtime/cache/，成功或失败都会删除（--keep-cache 保留）。

退出码：0 成功；1 用法/参数；2 不支持的平台；3 抓取失败；4 未拿到逐字稿。
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_ROOT = os.path.dirname(HERE)
RUNTIME = os.path.join(SKILL_ROOT, ".runtime")
CACHE_DIR = os.path.join(RUNTIME, "cache")
NODE_MODULES = os.path.join(RUNTIME, "node_modules")

sys.path.insert(0, HERE)
import link_router  # noqa: E402  同目录零依赖模块
import feishu_wiki  # noqa: E402  产物入库飞书知识库


def log(msg):
    print("[transcript] %s" % msg, file=sys.stderr)


# ---------- 小工具 ----------

def http_get_json(url, headers=None, timeout=15):
    h = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
         "Referer": "https://www.bilibili.com/", "Accept-Encoding": "gzip"}
    h.update(headers or {})
    req = urllib.request.Request(url, headers=h)
    raw = urllib.request.urlopen(req, timeout=timeout).read()
    if raw[:2] == b"\x1f\x8b":
        import gzip
        raw = gzip.decompress(raw)
    return json.loads(raw.decode("utf-8"))


def http_get_bytes(url, headers=None, timeout=30, max_bytes=50 * 1024 * 1024):
    h = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"}
    h.update(headers or {})
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise RuntimeError("响应超过 %d 字节上限" % max_bytes)
    return data


def fmt_ts(sec):
    m, s = divmod(sec, 60)
    h, m = divmod(int(m), 60)
    return "%02d:%02d:%05.2f" % (h, m, s)


def fmt_date(d):
    """yt-dlp 的 upload_date 是 YYYYMMDD；时间戳/int 转可读日期。"""
    if not d:
        return None
    s = str(d)
    if re.match(r"^\d{8}$", s):
        return "%s-%s-%s" % (s[:4], s[4:6], s[6:8])
    if re.match(r"^\d{9,}$", s):
        import datetime
        return datetime.datetime.fromtimestamp(int(s)).strftime("%Y-%m-%d %H:%M")
    return s


def render_transcript(segments):
    """ segments → 带时间戳的逐字稿文本 """
    return "\n".join("[%s → %s] %s" % (fmt_ts(s["start"]), fmt_ts(s["end"]), s["text"].strip())
                     for s in segments if s.get("text", "").strip())


# 占位符检测只匹配整句短语（单字会误伤「战略」「省略号」）
PLACEHOLDER_RE = re.compile(r"(完整内容|web\.fetch|已通过[^。]{0,12}获取|内容已获取|内容太长|此处省略|以下省略|占位符)")


def quality_check(text):
    problems = []
    if not text:
        return {"ok": False, "problems": ["逐字稿为空"]}
    if len(text) < 50:
        problems.append("长度仅 %d 字（<50）" % len(text))
    if PLACEHOLDER_RE.search(text):
        problems.append("包含占位符文字")
    if not re.search(r"[。！？…!?\.]$", text.strip()):
        problems.append("末尾无结束标点（ASR 常见；网页截断也会这样）")
    return {"ok": not problems, "problems": problems}


# ---------- 产物构建（单条 / 批量共用，保证产物完全一致） ----------

DEFAULT_SPACE_NAME = feishu_wiki.DEFAULT_SPACE_NAME


def sanitize_filename(s, max_len=60):
    s = re.sub(r'[\\/:*?"<>|\n\r\t]', "_", s or "")
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > max_len:
        s = s[:max_len].rstrip()
    return s or "untitled"


def _normalize_stats(stats):
    """统一互动数据字段名：抖音用 digg/collect，yt-dlp 用 like/view。"""
    s = dict(stats or {})
    return {
        "digg_count": int(s.get("digg_count", s.get("like_count", 0)) or 0),
        "collect_count": int(s.get("collect_count", 0) or 0),
        "share_count": int(s.get("share_count", 0) or 0),
        "comment_count": int(s.get("comment_count", 0) or 0),
        "view_count": int(s.get("view_count", s.get("play_count", 0)) or 0),
    }


def _parse_date_str(publish_time):
    """从 publish_time（字符串 或 unix 时间戳）提取 (YYYYMMDD, YYYY-MM-DD HH:MM)。"""
    if not publish_time:
        return "00000000", ""
    if isinstance(publish_time, (int, float)):
        import datetime
        dt = datetime.datetime.fromtimestamp(int(publish_time))
        return dt.strftime("%Y%m%d"), dt.strftime("%Y-%m-%d %H:%M")
    s = str(publish_time)
    # yt-dlp 的 upload_date 是 YYYYMMDD
    if re.match(r"^\d{8}$", s):
        return s, "%s-%s-%s" % (s[:4], s[4:6], s[6:8])
    m = re.match(r"(\d{4})[-/年]?(\d{1,2})[-/月]?(\d{1,2})", s)
    if m:
        y, mo, d = m.group(1), m.group(2).zfill(2), m.group(3).zfill(2)
        return y + mo + d, "%s-%s-%s" % (y, mo, d)
    return "00000000", s


def build_filename(info):
    """统一文件名：{发布日期}_{作者}_{标题}_赞{点赞}_藏{收藏}.md"""
    date8, _ = _parse_date_str(info.get("publish_time"))
    return "%s_%s_%s_赞%d_藏%d.md" % (
        date8,
        sanitize_filename(info.get("author", ""), max_len=20),
        sanitize_filename(info.get("title", ""), max_len=50),
        _normalize_stats(info.get("stats"))["digg_count"],
        _normalize_stats(info.get("stats"))["collect_count"],
    )


def build_markdown(info):
    """统一 Markdown：基本信息 + 带时间戳逐字稿。"""
    title = info.get("title") or "(无标题)"
    _, date_disp = _parse_date_str(info.get("publish_time"))
    stats = _normalize_stats(info.get("stats"))
    lines = ["# %s\n" % title, "## 基本信息"]
    lines.append("- **博主**：%s" % (info.get("author") or ""))
    lines.append("- **视频链接**：%s" % (info.get("url") or ""))
    lines.append("- **发布时间**：%s" % (date_disp or info.get("publish_time") or ""))
    lines.append("- **时长**：%s 秒" % (info.get("duration_sec") or ""))
    lines.append("- **点赞**：%d" % stats["digg_count"])
    lines.append("- **评论**：%d" % stats["comment_count"])
    lines.append("- **分享**：%d" % stats["share_count"])
    lines.append("- **收藏**：%d" % stats["collect_count"])
    if stats["view_count"]:
        lines.append("- **播放**：%d" % stats["view_count"])
    if info.get("works_count"):
        lines.append("- **主页作品数**：%s" % info["works_count"])
    if info.get("cover"):
        lines.append("- **封面**：%s" % info["cover"])
    if info.get("is_top"):
        lines.append("- **置顶**：是")
    lines.append("- **逐字稿来源**：%s" % (info.get("transcript_source") or ""))
    if info.get("note"):
        lines.append("- **备注**：%s" % info["note"])
    lines.append("")
    lines.append("## 逐字稿（带时间戳）")
    lines.append("")
    lines.append(info.get("transcript", ""))
    return "\n".join(lines) + "\n"


def run_node(script, args, timeout=600):
    """跑技能自带 node 脚本，返回解析后的 stdout JSON。"""
    node = shutil.which("node")
    if not node:
        raise RuntimeError("找不到 node，浏览器类平台（抖音/视频号）不可用")
    env = dict(os.environ)
    env["NODE_PATH"] = NODE_MODULES
    r = subprocess.run([node, os.path.join(HERE, script)] + args,
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout, env=env)
    out = (r.stdout or "").strip()
    start = out.find("{")
    if start < 0:
        raise RuntimeError("%s 无 JSON 输出：%s" % (script, (r.stderr or out)[:300]))
    try:
        return json.loads(out[start:])
    except json.JSONDecodeError as e:
        raise RuntimeError("%s 输出不是合法 JSON：%s" % (script, str(e)[:120]))


# ---------- 字幕文件解析（B站 JSON / WebVTT / SRT 通用） ----------

def parse_caption_bytes(buf):
    text = buf.decode("utf-8", errors="replace")
    t = text.strip()
    # B站字幕 JSON：{"body":[{"from":0.5,"to":3.2,"content":"..."}]}（秒）
    if t.startswith("{") or t.startswith("["):
        try:
            j = json.loads(t)
            body = j.get("body") if isinstance(j, dict) else j
            if isinstance(body, list) and body:
                segs = [{"start": float(b.get("from", 0)), "end": float(b.get("to", 0)),
                         "text": str(b.get("content", "")).strip()} for b in body]
                segs = [s for s in segs if s["text"]]
                if segs:
                    return segs
        except ValueError:
            pass
    # WebVTT / SRT
    blocks = re.split(r"\n\s*\n", text)
    segs = []
    for b in blocks:
        m = re.search(r"(\d{1,2}:\d{2}:\d{2}[.,]\d{3})\s*-->\s*(\d{1,2}:\d{2}:\d{2}[.,]\d{3})", b)
        if not m:
            continue
        lines = [ln for ln in b.splitlines() if ln.strip() and "-->" not in ln and not ln.strip().isdigit()]
        if not lines:
            continue
        segs.append({"start": ts_sec(m.group(1)), "end": ts_sec(m.group(2)),
                     "text": re.sub(r"<[^>]+>", "", " ".join(lines)).strip()})
    segs = [s for s in segs if s["text"]]
    return segs or None


def ts_sec(s):
    m = re.match(r"(\d{1,2}):(\d{2}):(\d{2})[.,](\d{3})", s)
    if not m:
        return 0.0
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3)) + int(m.group(4)) / 1000.0


# ---------- yt-dlp 平台（B站 / YouTube / TikTok / 快手 / 普通网页） ----------

def yt_dlp_platform(item, args):
    try:
        import yt_dlp
    except ImportError:
        raise RuntimeError("venv 里没有 yt-dlp，先跑 scripts/bootstrap.py")

    url = item["resolved_url"]
    os.makedirs(CACHE_DIR, exist_ok=True)
    out_tmpl = os.path.join(CACHE_DIR, "dl_%(id)s.%(ext)s")

    def ffmpeg_loc():
        try:
            import imageio_ffmpeg
            return imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            return None

    # 第一遍：拿信息（标题/作者/时长/字幕线索）
    info_opts = {"quiet": True, "no_warnings": True, "skip_download": True}
    with yt_dlp.YoutubeDL(info_opts) as ydl:
        info = ydl.extract_info(url, download=False)
    if not info:
        raise RuntimeError("yt-dlp 拿不到视频信息")

    basic = {
        "title": info.get("title"),
        "author": info.get("uploader") or info.get("channel"),
        "description": (info.get("description") or "")[:2000],
        "duration_sec": info.get("duration"),
        "publish_time": fmt_date(info.get("upload_date")),
        "stats": {k: info.get(k) for k in ("view_count", "like_count", "comment_count") if info.get(k) is not None},
    }

    # 字幕线索 1：info 自带的 requested_subtitles / subtitles / automatic_captions
    sub_url, sub_lang = None, None
    for group in ("subtitles", "automatic_captions"):
        for lang, tracks in (info.get(group) or {}).items():
            if tracks:
                sub_url, sub_lang = tracks[0].get("url"), lang
                break
        if sub_url:
            break

    # 字幕线索 2：B站 player/v2（能看 CC + AI 字幕，yt-dlp 的 info 有时不含）
    if not sub_url and item["platform"] == "bilibili":
        try:
            aid, cid = info.get("id"), info.get("id")
            # B站的 cid 要从 view 接口拿（yt-dlp info 里没有直接字段）
            view = http_get_json("https://api.bilibili.com/x/web-interface/view?bvid=%s" % item["content_id"])
            vd = view.get("data") or {}
            aid, cid = vd.get("aid"), vd.get("cid")
            p = http_get_json("https://api.bilibili.com/x/player/v2?aid=%s&cid=%s" % (aid, cid))
            subs = ((p.get("data") or {}).get("subtitle") or {}).get("subtitles") or []
            if subs:
                sub_url, sub_lang = subs[0].get("subtitle_url"), subs[0].get("lan_doc") or subs[0].get("lan")
        except Exception as e:
            log("B站字幕探测失败（继续走下载+ASR）：%s" % str(e)[:120])

    # 最快路径优先：字幕存在就直接解析，不下载视频
    if sub_url:
        try:
            buf = http_get_bytes(sub_url, headers={"Referer": url})
            segs = parse_caption_bytes(buf)
            if segs:
                return basic, "official_subtitle", segs, {"subtitle_lang": sub_lang}, None
            log("字幕解析为空，改为下载原片走 ASR")
        except Exception as e:
            log("字幕获取失败（%s），改为下载原片走 ASR" % str(e)[:100])

    # 无可用字幕 → 才下载视频（ASR 兜底）
    dl_opts = {
        "quiet": True, "no_warnings": True,
        "outtmpl": out_tmpl,
        "format": "bv*+ba/b",
        "merge_output_format": "mp4",
    }
    if ffmpeg_loc():
        dl_opts["ffmpeg_location"] = ffmpeg_loc()
    video_path = None
    with yt_dlp.YoutubeDL(dl_opts) as ydl:
        ydl.download([url])
    for f in os.listdir(CACHE_DIR):
        if f.startswith("dl_") and not f.endswith((".part", ".ytdl", ".txt", ".json")):
            video_path = os.path.join(CACHE_DIR, f)
            break
    if not video_path or os.path.getsize(video_path) < 1024:
        raise RuntimeError("视频下载失败或文件异常")

    # 无字幕 → ASR 兜底
    segs, asr_meta = run_asr(video_path, args)
    return basic, "asr", segs, asr_meta, video_path


def run_asr(video_path, args):
    """调同目录 transcribe.py（faster-whisper），返回 (segments, meta)。"""
    prefix = os.path.splitext(video_path)[0]
    cmd = [sys.executable, os.path.join(HERE, "transcribe.py"), video_path, "--out", prefix]
    if args.model:
        cmd += ["--model", args.model]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    js = prefix + ".json"
    if not os.path.isfile(js):
        raise RuntimeError("ASR 未产出结果（%s）：%s" % (r.returncode, (r.stderr or r.stdout or "")[-300:]))
    with open(js, encoding="utf-8") as f:
        data = json.load(f)
    return data.get("segments") or [], {"model": data.get("model"), "language": data.get("language"),
                                        "duration_sec": data.get("duration_sec"),
                                        "segments": len(data.get("segments") or [])}


# ---------- 平台分发 ----------

def do_douyin(item, args):
    """抖音：dy_transcript.js 三级管线（node 脚本自己完成下载+ASR）。"""
    r = run_node("dy_transcript.js", [item["content_id"] or item["resolved_url"],
                                      "--asr", "--work-dir", CACHE_DIR], timeout=1800)
    if not r.get("transcript"):
        raise RuntimeError("抖音逐字稿获取失败：%s" % (r.get("error") or r.get("transcript_source")))
    basic = {
        "title": r.get("title"), "author": r.get("author"),
        "description": r.get("caption"), "duration_sec": r.get("duration_sec"),
        "publish_time": r.get("publish_time"), "stats": r.get("stats") or {},
    }
    source = {"tier1_video_text": "ai_transcript",
              "tier2_official_subtitle": "official_subtitle",
              "tier3_asr": "asr"}.get(r.get("transcript_source"), r.get("transcript_source"))
    segs = r.get("transcript_segments") or []
    # dy_transcript.js 把原片下在 <work-dir>/dy_<id>.mp4，交给主流程统一清理
    video_cache = None
    if os.path.isdir(CACHE_DIR):
        for f in os.listdir(CACHE_DIR):
            if f.startswith("dy_") and f.endswith(".mp4"):
                video_cache = os.path.join(CACHE_DIR, f)
                break
    return basic, source, segs, {"note": r.get("transcript_note"), "asr_meta": r.get("asr_meta")}, video_cache


def do_wechat(item, args):
    """视频号两档：
    --yuanbao  → sph_media.js 元宝解析拿无水印原片 → 下载到缓存 → ASR 真逐字稿
                    （首次需微信扫码登录元宝，之后 profile 长期有效）
    默认        → sph_fetch.js 免费档：平台文案（预览页无原片，做不了 ASR）
    """
    # 元信息总是走免费档（快、无需登录）
    r = run_node("sph_fetch.js", [item["resolved_url"]], timeout=300)
    if not r.get("ok"):
        raise RuntimeError("视频号抓取失败：%s" % (r.get("error") or "未知错误"))
    basic = {
        "title": r.get("title"), "author": r.get("author"),
        "description": r.get("description"), "duration_sec": r.get("duration_sec"),
        "publish_time": fmt_date(r.get("publish_time")), "stats": r.get("stats") or {},
    }

    if not getattr(args, "yuanbao", False):
        desc = (r.get("description") or "").strip()
        if not desc:
            raise RuntimeError("视频号未拿到文案")
        segs = [{"start": 0, "end": 0, "text": desc}]
        return basic, "platform_caption", segs, {"note": "视频号预览页无原片，此为平台文案（非逐字稿）。加 --yuanbao 可走元宝解析拿原片做 ASR"}, None

    # 元宝原片档：优先用原始 /sph/ 短链（元宝接口对这个形态最熟）
    sph_url = item.get("input_url") or item["resolved_url"]
    if "/sph/" not in sph_url:
        sph_url = item["resolved_url"]
    os.makedirs(CACHE_DIR, exist_ok=True)
    mp4 = os.path.join(CACHE_DIR, "wx_%s.mp4" % (item.get("content_id") or "video"))
    wait = int(getattr(args, "wait", 300) or 300)
    log("走元宝解析拿原片（首次需微信扫码，二维码：%s）" % os.path.join(RUNTIME, "yuanbao_qr.png"))
    m = run_node("sph_media.js", [sph_url, "--download", mp4, "--wait", str(wait)], timeout=wait + 300)
    if not m.get("ok") or not (m.get("download") or {}).get("path"):
        raise RuntimeError("元宝解析失败：%s（首次使用需微信扫码登录元宝）"
                           % (m.get("error") or m.get("stage") or "未知错误"))
    segs, asr_meta = run_asr(mp4, args)
    return basic, "asr", segs, {
        "note": "原片经元宝解析获取（无水印直链），本地 faster-whisper 转写，ASR 必有错字需人工校对",
        "asr_meta": asr_meta,
    }, mp4


DISPATCH = {
    "douyin": do_douyin,
    "wechat_channels": do_wechat,
}


# ---------- 主流程 ----------

class _Args:
    """轻量参数容器，供 extract_one 内部复用 dispatch 函数。"""
    def __init__(self, model=None, yuanbao=False, wait=300, keep_cache=False):
        self.model = model
        self.yuanbao = yuanbao
        self.wait = wait
        self.keep_cache = keep_cache


def extract_one(url, *, model=None, yuanbao=False, wait=300, no_expand=False, keep_cache=False):
    """单条视频链接 → 逐字稿。返回统一结构的 dict（不打印）。

    批量流程（batch_creator.py）直接调用本函数复用单条管线。
    """
    args = _Args(model=model, yuanbao=yuanbao, wait=wait, keep_cache=keep_cache)

    items = link_router.analyze(url, do_expand=not no_expand)
    if not items:
        raise ValueError("输入里没找到链接")
    item = items[0]
    platform = item["platform"]
    log("平台判定：%s（%s）" % (item["label"], item["resolved_url"]))

    if platform == "xiaohongshu":
        raise RuntimeError("小红书强反爬需登录态，本技能不支持。")
    if platform not in DISPATCH and item.get("capability") == "login":
        raise RuntimeError("该平台需要登录态，本技能不走登录墙。")

    video_cache = None
    try:
        if platform in DISPATCH:
            basic, source, segs, extra, video_cache = DISPATCH[platform](item, args)
        else:
            basic, source, segs, extra, video_cache = yt_dlp_platform(item, args)
    finally:
        if os.path.isdir(CACHE_DIR):
            for f in os.listdir(CACHE_DIR):
                is_video = f.startswith(("dl_", "dy_", "wx_")) and f.endswith(".mp4")
                is_byproduct = f.endswith((".json", ".txt", ".part", ".ytdl"))
                if is_byproduct or (is_video and not keep_cache):
                    try:
                        os.remove(os.path.join(CACHE_DIR, f))
                    except OSError:
                        pass

    if not segs:
        raise RuntimeError("未拿到逐字稿")

    transcript = render_transcript(segs)
    return {
        "ok": True,
        "platform": platform,
        "url": item["resolved_url"],
        "content_id": item.get("content_id"),
        "title": basic.get("title"),
        "author": basic.get("author"),
        "publish_time": basic.get("publish_time"),
        "duration_sec": basic.get("duration_sec"),
        "stats": basic.get("stats") or {},
        "description": basic.get("description"),
        "transcript_source": source,
        "segments": segs,
        "transcript": transcript,
        "quality": quality_check(transcript),
        "note": (extra or {}).get("note"),
    }


def main():
    default_out = os.path.join(RUNTIME, "single_out")
    ap = argparse.ArgumentParser(description="视频链接 → 逐字稿（基本信息 + 带时间戳）")
    ap.add_argument("url", help="任意平台的视频链接（可带分享文案）")
    ap.add_argument("--out-dir", default=default_out,
                    help="Markdown 输出目录（默认 .runtime/single_out/）")
    ap.add_argument("--space", default=DEFAULT_SPACE_NAME,
                    help="飞书知识库名，默认「%s」" % DEFAULT_SPACE_NAME)
    ap.add_argument("--no-upload", action="store_true", help="只生成本地 Markdown，不上传飞书知识库")
    ap.add_argument("--keep-cache", action="store_true", help="保留 ASR 缓存的视频（默认删除）")
    ap.add_argument("--model", help="ASR 模型：tiny/base/small/medium，默认按时长自动选")
    ap.add_argument("--no-expand", action="store_true", help="跳过短链展开（离线/内网）")
    ap.add_argument("--yuanbao", action="store_true",
                    help="视频号走元宝解析拿原片做 ASR（首次需微信扫码登录元宝，之后长期有效）")
    ap.add_argument("--wait", type=int, default=300, help="--yuanbao 等扫码的秒数，默认 300")
    args = ap.parse_args()

    try:
        result = extract_one(
            args.url, model=args.model, yuanbao=args.yuanbao, wait=args.wait,
            no_expand=args.no_expand, keep_cache=args.keep_cache,
        )
    except ValueError as e:
        log(str(e)); return 1
    except RuntimeError as e:
        log("提取失败：%s" % str(e)[:300]); return 3

    print(json.dumps(result, ensure_ascii=False, indent=2))

    # 产物：与批量流程完全一致（统一 build_markdown / build_filename）
    info = {
        "title": result.get("title"),
        "author": result.get("author"),
        "url": result.get("url"),
        "publish_time": result.get("publish_time"),
        "duration_sec": result.get("duration_sec"),
        "stats": result.get("stats") or {},
        "transcript_source": result.get("transcript_source"),
        "note": result.get("note"),
        "transcript": result.get("transcript", ""),
    }
    os.makedirs(args.out_dir, exist_ok=True)
    fn = build_filename(info)
    md_path = os.path.join(args.out_dir, fn)
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(build_markdown(info))
    log("Markdown 已写入：%s" % md_path)

    if args.no_upload:
        log("（--no-upload 已开启，不上传飞书知识库）")
        return 0

    try:
        node = feishu_wiki.upload_markdown(md_path, space_name=args.space)
        log("已入库飞书知识库「%s」，node_token=%s" % (args.space, node))
    except Exception as e:
        log("入库失败（本地 Markdown 仍保留）：%s" % str(e)[:300])
        return 4
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    sys.exit(main())
