#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""视频链接信息提取 —— 链接归一化与路由决策。

零依赖（仅 Python 标准库），Windows / macOS / Linux 通用。

职责：
  1. 从任意文本里抽出所有 URL（用户常把分享文案整段粘过来）
  2. 展开短链（v.douyin.com / b23.tv / xhslink.com ...）
  3. 判定平台 + 提取内容 ID
  4. 按平台给出可执行的抓取路线（哪条路能拿到什么、坑在哪）

用法：
  python link_router.py "7.94 复制打开抖音 https://v.douyin.com/iRxxxx/"
  python link_router.py --stdin < links.txt
  python link_router.py "https://b23.tv/abc" --json
  python link_router.py "https://v.douyin.com/abc" --no-expand   # 离线/内网时跳过短链展开

输出：JSON（默认 --json 关闭时输出人类可读摘要）
"""

import argparse
import json
import re
import socket
import ssl
import sys
import urllib.error
import urllib.request

UA_DESKTOP = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
UA_MOBILE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
)

# 需要先展开的短链域名
SHORT_HOSTS = {
    "v.douyin.com",
    "v.kuaishou.com",
    "xhslink.com",
    "b23.tv",
    "vm.tiktok.com",
    "vt.tiktok.com",
    "t.cn",
    "url.cn",
    "weixin.qq.com",  # 仅 /sph/ 短链，展开后仍是 weixin.qq.com，另行判定
}

URL_RE = re.compile(r"https?://[^\s\u4e00-\u9fff<>\"'）】\)\]]+", re.IGNORECASE)

# 平台规则表：host 匹配 → 平台 / 内容 ID 提取 / 抓取路线
# route: 推荐抓取方式；needs: 硬性前置条件；yield: 能拿到什么
PLATFORMS = [
    {
        "platform": "douyin",
        "label": "抖音",
        "hosts": ["douyin.com", "iesdouyin.com"],
        "id_patterns": [
            r"/video/(\d{6,})",
            r"/note/(\d{6,})",
            r"modal_id=(\d{6,})",
            r"/share/video/(\d{6,})",
        ],
        "id_name": "aweme_id",
        "creator_homepage_pattern": r"/user/([A-Za-z0-9_-]+)",
        "route": "T0: fetch_meta.py 走 iesdouyin 分享页（_ROUTER_DATA，免登录）｜T1: 兄弟技能 douyin-video-extract（Playwright 同源 fetch + 取流下载）",
        "needs": "T0 无需依赖；T1 需 Node + playwright-core（dy_fetch.js 自动找系统 Chrome/Edge）",
        "yield": "标题/作者/发布时间/点赞收藏转发评论/时长/分辨率/是否投流/字幕轨，可下原片做 ASR+OCR 三层文案",
        "pitfalls": "详情接口裸 curl 必 403（ArgusSecurityPlugin），必须在浏览器页面上下文内同源 fetch",
        "capability": "full",
    },
    {
        "platform": "wechat_channels",
        "label": "微信视频号",
        # weixin.qq.com 必须带 path 约束，否则会把公众号文章页也吞进来
        "hosts": ["channels.weixin.qq.com", "finder.video.qq.com", "weixin.qq.com"],
        "host_path_patterns": {"weixin.qq.com": [r"^/sph/", r"^/finder"]},
        "id_patterns": [r"/sph/([A-Za-z0-9_\-]+)", r"[?&]id=([A-Za-z0-9_\-]{6,})", r"object_?id=([A-Za-z0-9_\-]+)"],
        "id_name": "object_id",
        "route": "scripts/sph_fetch.js 渲染 finder-preview 页并拦 get_feed_info（免费，无需登录）",
        "needs": "Node + playwright-core + 本机 Chrome/Edge",
        "yield": "作者/完整文案/发布时间/点赞收藏转发评论/封面/话题标签（预览页无原片，拿不到逐字稿，文案即最好结果）",
        "pitfalls": "预览页只给封面和文案，播放器位置是「可前往微信观看」提示——拿不到 mp4 是设计如此，不是解析失败",
        "capability": "partial",
    },
    {
        "platform": "kuaishou",
        "label": "快手",
        "hosts": ["kuaishou.com", "chenzhongtech.com", "gifshow.com"],
        "id_patterns": [r"/short-video/([A-Za-z0-9_\-]+)", r"/f/([A-Za-z0-9_\-]+)", r"photoId=([A-Za-z0-9_\-]+)"],
        "id_name": "photo_id",
        "route": "primary: yt-dlp（部分作品支持）｜fallback: Playwright 手动抓页面 meta",
        "needs": "yt-dlp；大量作品需登录态",
        "yield": "标题/作者/点赞/时长；逐字稿需下原片后自行 ASR",
        "pitfalls": "yt-dlp 对快手支持不稳定，成功率低于抖音",
        "capability": "partial",
    },
    {
        "platform": "xiaohongshu",
        "label": "小红书",
        "hosts": ["xiaohongshu.com", "xhslink.com"],
        "id_patterns": [r"/explore/([0-9a-f]{10,})", r"/discovery/item/([0-9a-f]{10,})", r"/item/([0-9a-f]{10,})"],
        "id_name": "note_id",
        "route": "primary: Playwright 复用浏览器登录态读页面｜fallback: 用户截图/文案口述",
        "needs": "必须登录态（小红书反爬强，无公开接口）",
        "yield": "标题/正文/作者/点赞收藏/话题标签；视频类需再下原片做 ASR",
        "pitfalls": "无登录态基本读不到；yt-dlp 不支持",
        "capability": "login",
    },
    {
        "platform": "bilibili",
        "label": "B站",
        "hosts": ["bilibili.com", "b23.tv"],
        "id_patterns": [r"/video/(BV[A-Za-z0-9]{10})", r"/video/av(\d+)", r"(BV[A-Za-z0-9]{10})"],
        "id_name": "bvid",
        "route": "T0: fetch_meta.py 走公开 API x/web-interface/view（零依赖，字段最全）｜T1: yt-dlp 拿字幕轨或原片",
        "needs": "T0 无需依赖；T1 需 yt-dlp",
        "yield": "标题/UP主/播放点赞收藏投币/时长/简介/官方字幕（有则零错字逐字稿）",
        "pitfalls": "会员/充电专属需 cookie；字幕轨多数 UP 未上传，需退到 ASR",
        "capability": "full",
    },
    {
        "platform": "youtube",
        "label": "YouTube",
        "hosts": ["youtube.com", "youtu.be", "m.youtube.com"],
        "id_patterns": [r"[?&]v=([A-Za-z0-9_\-]{11})", r"youtu\.be/([A-Za-z0-9_\-]{11})", r"/shorts/([A-Za-z0-9_\-]{11})"],
        "id_name": "video_id",
        "route": "primary: yt-dlp --write-auto-subs（自动字幕直达逐字稿）",
        "needs": "yt-dlp；国内网络需代理",
        "yield": "标题/频道/播放点赞/时长/自动或人工字幕（可直接出带时间戳逐字稿）",
        "pitfalls": "国内直连不通；自动字幕断句差，需重排",
        "capability": "full",
    },
    {
        "platform": "tiktok",
        "label": "TikTok",
        "hosts": ["tiktok.com"],
        "id_patterns": [r"/video/(\d{6,})", r"/photo/(\d{6,})"],
        "id_name": "video_id",
        "route": "primary: yt-dlp",
        "needs": "yt-dlp + 可用网络",
        "yield": "标题/作者/点赞评论分享/时长/原片",
        "pitfalls": "区域限制，国内需代理",
        "capability": "partial",
    },
    {
        "platform": "weibo",
        "label": "微博",
        "hosts": ["weibo.com", "weibo.cn", "m.weibo.cn"],
        "id_patterns": [r"/status/([A-Za-z0-9]{6,})", r"/detail/([A-Za-z0-9]{6,})"],
        "id_name": "status_id",
        "route": "primary: yt-dlp｜fallback: 公开页面 meta",
        "needs": "多数视频需登录态",
        "yield": "正文/作者/转发评论赞/原片",
        "pitfalls": "登录墙重，未登录常只给封面",
        "capability": "login",
    },
    {
        "platform": "instagram",
        "label": "Instagram",
        "hosts": ["instagram.com"],
        "id_patterns": [r"/(?:reel|p|tv)/([A-Za-z0-9_\-]{5,})"],
        "id_name": "shortcode",
        "route": "primary: yt-dlp｜fallback: 用户提供文件",
        "needs": "yt-dlp + 网络；私密内容需 cookie",
        "yield": "文案/作者/点赞/原片",
        "pitfalls": "国内需代理",
        "capability": "partial",
    },
    {
        "platform": "x",
        "label": "X / Twitter",
        "hosts": ["x.com", "twitter.com"],
        "id_patterns": [r"/status/(\d{6,})"],
        "id_name": "tweet_id",
        "route": "primary: yt-dlp｜fallback: 用户提供文件",
        "needs": "yt-dlp + 网络；敏感内容需登录",
        "yield": "文案/作者/互动数/原片",
        "pitfalls": "国内需代理",
        "capability": "partial",
    },
]


def extract_urls(text):
    """从文本中抽出 URL，去掉尾随标点。"""
    out = []
    for raw in URL_RE.findall(text or ""):
        u = raw.rstrip(".,;:!?，。；：！？、")
        if u and u not in out:
            out.append(u)
    return out


def host_of(url):
    m = re.match(r"https?://([^/?#]+)", url, re.IGNORECASE)
    if not m:
        return ""
    h = m.group(1).lower()
    return h.split("@")[-1].split(":")[0]


def expand_short(url, timeout=8):
    """跟随跳转拿真实地址。失败时原样返回，并记录原因。"""
    req = urllib.request.Request(url, headers={"User-Agent": UA_MOBILE, "Accept": "*/*"})
    try:
        try:
            resp = urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.URLError as e:
            if "CERTIFICATE_VERIFY_FAILED" in str(e) or isinstance(getattr(e, "reason", None), ssl.SSLCertVerificationError):
                resp = urllib.request.urlopen(req, timeout=timeout, context=ssl._create_unverified_context())
            else:
                raise
        with resp:
            final = resp.geturl()
            return final, None
    except urllib.error.HTTPError as e:
        # 有些站点 403/404 但 Location 已给出
        loc = e.headers.get("Location") if getattr(e, "headers", None) else None
        if loc:
            return loc, None
        return url, "HTTP %s" % e.code
    except (urllib.error.URLError, socket.timeout, OSError) as e:
        return url, "%s: %s" % (type(e).__name__, getattr(e, "reason", e))
    except Exception as e:  # noqa: BLE001
        return url, "%s: %s" % (type(e).__name__, e)


def match_platform(url):
    """按 host + path 匹配平台，返回 (rules, content_id)。host 最具体的优先。"""
    host = host_of(url)
    path = ""
    m = re.match(r"https?://[^/]+(/[^?#]*)", url, re.IGNORECASE)
    if m:
        path = m.group(1)

    best = None
    best_len = -1
    for p in PLATFORMS:
        for h in p["hosts"]:
            if host == h or host.endswith("." + h):
                if len(h) > best_len:
                    # 个别平台对特定 host 还有 path 约束（如 weixin.qq.com 只认 /sph/）
                    constraints = (p.get("host_path_patterns") or {}).get(h)
                    if constraints and not any(re.search(pat, path) for pat in constraints):
                        continue
                    best, best_len = p, len(h)
    if not best:
        return None, None

    cid = None
    for pat in best.get("id_patterns", []):
        mm = re.search(pat, url)
        if mm:
            cid = mm.group(1)
            break
    # 创作者主页：命中平台但没解析出内容 ID，且 URL 形如 /user/{sec_uid}
    is_creator = False
    creator_uid = None
    if cid is None:
        chp = best.get("creator_homepage_pattern")
        if chp:
            cm = re.search(chp, url)
            if cm:
                is_creator = True
                creator_uid = cm.group(1)
    return best, cid, is_creator, creator_uid


def needs_expand(url):
    host = host_of(url)
    if host in SHORT_HOSTS:
        # weixin.qq.com 只有 /sph/ 才算短链，其他页面不展开
        if host == "weixin.qq.com":
            return "/sph/" in url
        return True
    return False


def analyze(text, do_expand=True, timeout=8):
    urls = extract_urls(text)
    items = []
    for u in urls:
        original = u
        note = None
        if do_expand and needs_expand(u):
            u, err = expand_short(u, timeout=timeout)
            note = None if u != original else ("短链展开失败：%s" % err if err else "短链未跳转")
        rules, cid, is_creator, creator_uid = match_platform(u)
        if rules is None:
            item = {
                "input_url": original,
                "resolved_url": u,
                "platform": "web",
                "label": "普通网页 / 未识别平台",
                "content_id": None,
                "id_name": None,
                "capability": "meta_only",
                "is_creator_homepage": False,
                "creator_uid": None,
                "route": "primary: fetch_meta.py 抓 og/title/description；若页面含 <video> 或 m3u8 可交给 yt-dlp",
                "needs": "无（静态 meta 零依赖）",
                "yield": "标题/描述/og:image/og:video；营销落地页常能拿到主卖点和 CTA 文案",
                "pitfalls": "SPA 站点的正文由 JS 渲染，静态抓取只有空壳，需浏览器渲染",
                "note": note,
            }
        else:
            item = {
                "input_url": original,
                "resolved_url": u,
                "platform": rules["platform"],
                "label": rules["label"],
                "content_id": cid,
                "id_name": rules["id_name"],
                "capability": rules["capability"],
                "is_creator_homepage": is_creator,
                "creator_uid": creator_uid,
                "route": rules["route"],
                "needs": rules["needs"],
                "yield": rules["yield"],
                "pitfalls": rules["pitfalls"],
                "note": note,
            }
        items.append(item)
    return items


def human(items):
    if not items:
        return "未从输入中识别到任何 http/https 链接。"
    lines = []
    for i, it in enumerate(items, 1):
        lines.append("[%d] %s（%s）" % (i, it["label"], it["platform"]))
        lines.append("    输入: %s" % it["input_url"])
        if it["resolved_url"] != it["input_url"]:
            lines.append("    展开: %s" % it["resolved_url"])
        if it["note"]:
            lines.append("    提示: %s" % it["note"])
        lines.append("    ID  : %s = %s" % (it["id_name"] or "-", it["content_id"] or "未解析出"))
        if it.get("is_creator_homepage"):
            lines.append("    主页: 创作者主页（sec_uid=%s）→ 走批量流程" % it.get("creator_uid"))
        lines.append("    能力: %s" % it["capability"])
        lines.append("    路线: %s" % it["route"])
        lines.append("    前置: %s" % it["needs"])
        lines.append("    可得: %s" % it["yield"])
        lines.append("    坑  : %s" % it["pitfalls"])
        lines.append("")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="视频链接归一化与路由决策（零依赖）")
    ap.add_argument("text", nargs="?", default="", help="含链接的任意文本；省略则读 stdin / --stdin")
    ap.add_argument("--stdin", action="store_true", help="强制从 stdin 读")
    ap.add_argument("--json", action="store_true", help="输出 JSON（供下游脚本消费）")
    ap.add_argument("--no-expand", action="store_true", help="跳过短链展开（离线/内网）")
    ap.add_argument("--timeout", type=float, default=8.0, help="短链展开超时秒数，默认 8")
    args = ap.parse_args()

    text = args.text
    if args.stdin or not text:
        try:
            if not sys.stdin.isatty():
                text = sys.stdin.read()
        except Exception:  # noqa: BLE001
            pass

    items = analyze(text, do_expand=not args.no_expand, timeout=args.timeout)

    if args.json:
        sys.stdout.write(json.dumps({"count": len(items), "links": items}, ensure_ascii=False, indent=2))
    else:
        sys.stdout.write(human(items) + "\n")
    return 0 if items else 1


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    sys.exit(main())
