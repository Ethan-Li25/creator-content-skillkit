#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""视频链接信息提取 —— 零依赖元信息抓取。

只用 Python 标准库，不装任何包就能拿到：
  - B站    : 公开 API（标题 / UP主 / 播放点赞收藏投币 / 时长 / 简介 / 分P）
  - YouTube: oEmbed（标题 / 频道名）
  - 抖音    : iesdouyin 分享页里的 _ROUTER_DATA（标题 / 作者 / 点赞评论分享 / 时长 / 音乐）
  - 其他    : 通用 og / meta / <video> 探测（营销落地页通常能拿到主卖点文案）

拿不到的东西（逐字稿、画面花字、评论区）交给 T1 管线：先下原片，再
ASR + 抽帧 OCR。见 SKILL.md「两档能力」。

用法：
  python fetch_meta.py "https://www.bilibili.com/video/BV1xx411c7mD"
  python fetch_meta.py --from-router links.json --out meta.json
  python fetch_meta.py "<url>" --json
"""

import argparse
import gzip
import html
import io
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(HERE)

# 本地代理 / 杀软中间人常常让个别域名证书链校验失败。
# 这里只在「校验失败」时降级重试一次，并把告警写进结果，不静默。
TLS_WARNINGS = []


def _open(req, timeout):
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.URLError as e:
        reason = getattr(e, "reason", None)
        if isinstance(reason, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(e):
            host = urllib.parse.urlsplit(req.full_url).hostname
            TLS_WARNINGS.append("TLS 证书校验失败，已用非校验模式重试：%s（本地代理/杀软中间人的典型现象）" % host)
            return urllib.request.urlopen(req, timeout=timeout, context=ssl._create_unverified_context())
        raise

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
UA_MOBILE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
)


def http_get(url, timeout=10, mobile=False, referer=None):
    headers = {
        "User-Agent": UA_MOBILE if mobile else UA,
        "Accept": "text/html,application/json,*/*",
        "Accept-Encoding": "gzip",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers)
    with _open(req, timeout) as resp:
        raw = resp.read()
        if resp.headers.get("Content-Encoding") == "gzip":
            try:
                raw = gzip.decompress(raw)
            except OSError:
                pass
        return raw.decode("utf-8", errors="replace")


def http_json(url, timeout=10, **kw):
    return json.loads(http_get(url, timeout=timeout, **kw))


def clean(s):
    if not s:
        return None
    s = html.unescape(str(s)).strip()
    s = re.sub(r"\s+", " ", s)
    return s or None


# ---------------- 平台适配 ----------------

def fetch_bilibili(item, timeout):
    bvid = item.get("content_id")
    if not bvid:
        return None
    d = http_json("https://api.bilibili.com/x/web-interface/view?bvid=%s" % urllib.parse.quote(bvid), timeout=timeout)
    if d.get("code") != 0:
        raise RuntimeError("bilibili api code=%s msg=%s" % (d.get("code"), d.get("message")))
    v = d["data"]
    st = v.get("stat") or {}
    return {
        "source": "bilibili:web-interface/view",
        "platform": "bilibili",
        "title": clean(v.get("title")),
        "author": clean((v.get("owner") or {}).get("name")),
        "description": clean(v.get("desc")),
        "cover": v.get("pic"),
        "duration_sec": v.get("duration"),
        "publish_time": v.get("pubdate"),
        "stats": {
            "view": st.get("view"), "like": st.get("like"), "coin": st.get("coin"),
            "favorite": st.get("favorite"), "reply": st.get("reply"),
            "share": st.get("share"), "danmaku": st.get("danmaku"),
        },
        "extras": {
            "aid": v.get("aid"), "cid": v.get("cid"), "tname": v.get("tname"),
            "videos": v.get("videos"), "pages": [p.get("part") for p in (v.get("pages") or [])][:20],
        },
    }


def fetch_youtube(item, timeout):
    """oEmbed：无需 API Key，国内需代理。"""
    d = http_json(
        "https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(item["resolved_url"], safe=""),
        timeout=timeout,
    )
    return {
        "source": "youtube:oembed",
        "platform": "youtube",
        "title": clean(d.get("title")),
        "author": clean(d.get("author_name")),
        "description": None,
        "cover": d.get("thumbnail_url"),
        "duration_sec": None,
        "stats": {},
        "extras": {"author_url": d.get("author_url")},
    }


def fetch_douyin(item, timeout):
    """iesdouyin 分享页 → window._ROUTER_DATA。无需登录，但抖音随时可能改版。

    注意：优先用 link_router 展开后的完整 URL（带 share_sign / did / iid 等参数），
    自己拼 /share/video/<id>/ 会丢掉签名参数，某些情况下会直接被判无效。
    """
    aweme_id = item.get("content_id")
    url = item.get("resolved_url") or ""
    if "iesdouyin.com/share/" in url:
        page_url = url
    elif aweme_id:
        page_url = "https://www.iesdouyin.com/share/video/%s/" % aweme_id
    else:
        return None

    page = http_get(page_url, timeout=timeout, mobile=True, referer="https://www.douyin.com/")
    m = re.search(r"window\._ROUTER_DATA\s*=\s*(\{.*?\})\s*;?\s*</script>", page, re.S)
    if not m:
        m = re.search(r"window\._ROUTER_DATA\s*=\s*(\{.*)", page, re.S)
    if not m:
        raise RuntimeError("分享页未找到 _ROUTER_DATA（可能已改版或被风控）")
    blob = m.group(1)
    # 截到配平的右括号，避免尾部 JS 污染
    depth, end = 0, None
    for i, ch in enumerate(blob):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    data = json.loads(blob[:end] if end else blob)

    info = None
    for v in (data.get("loaderData") or {}).values():
        if isinstance(v, dict) and v.get("videoInfoRes"):
            lst = (v["videoInfoRes"] or {}).get("item_list") or []
            if lst:
                info = lst[0]
                break
    if not info:
        raise RuntimeError("_ROUTER_DATA 结构里没有 item_list")

    st = info.get("statistics") or {}
    video = info.get("video") or {}
    return {
        "source": "douyin:iesdouyin-share-page",
        "platform": "douyin",
        "title": clean(info.get("desc") or info.get("preview_title")),
        "author": clean((info.get("author") or {}).get("nickname")),
        "description": clean(info.get("desc")),
        "cover": ((video.get("cover") or {}).get("url_list") or [None])[0],
        "duration_sec": (video.get("duration") or 0) // 1000 or None,
        "publish_time": None,
        "stats": {
            "like": st.get("digg_count"), "comment": st.get("comment_count"),
            "share": st.get("share_count"), "collect": st.get("collect_count"),
            "play": st.get("play_count"),
        },
        "extras": {
            "aweme_id": aweme_id,
            "is_ad": bool(info.get("is_ads") or info.get("ad_aweme_source")),
            "hashtags": [t.get("hashtag_name") for t in ((info.get("text_extra") or [])) if t.get("hashtag_name")],
            "music": clean((info.get("music") or {}).get("title")),
            "subtitle_infos": len(((video.get("subtitle") or {}).get("subtitleInfos")) or []),
        },
    }


def fetch_generic(item, timeout):
    page = http_get(item["resolved_url"], timeout=timeout)

    def meta(*names):
        for n in names:
            m = re.search(
                r'<meta[^>]+(?:property|name)=["\']%s["\'][^>]*content=["\']([^"\']*)["\']' % re.escape(n),
                page, re.I,
            ) or re.search(
                r'<meta[^>]+content=["\']([^"\']*)["\'][^>]*(?:property|name)=["\']%s["\']' % re.escape(n),
                page, re.I,
            )
            if m:
                return clean(m.group(1))
        return None

    title = meta("og:title", "twitter:title") or clean((re.search(r"<title[^>]*>(.*?)</title>", page, re.S | re.I) or [None, None])[1])
    video_url = meta("og:video", "og:video:url", "twitter:player:stream")
    if not video_url:
        m = re.search(r"<video[^>]+src=[\"']([^\"']+)[\"']", page, re.I)
        video_url = m.group(1) if m else None
    m3u8 = re.findall(r"https?://[^\s\"'<>]+\.m3u8[^\s\"'<>]*", page)
    return {
        "source": "generic:og-meta",
        "platform": "web",
        "title": title,
        "author": meta("og:site_name", "author", "article:author"),
        "description": meta("og:description", "description", "twitter:description"),
        "cover": meta("og:image", "twitter:image"),
        "video_url": video_url,
        "duration_sec": None,
        "stats": {},
        "extras": {"m3u8_found": m3u8[:3], "page_bytes": len(page)},
    }


def fetch_wechat_channels(item, timeout):
    """视频号：调 scripts/sph_fetch.js，用真实浏览器渲染 preview 页并拦截 get_feed_info。

    免费，但只给封面 + 文案 + 互动数据；可播放 mp4 需微信客户端或付费接口。
    """
    node = shutil.which("node")
    if not node:
        raise RuntimeError("未找到 node，视频号结构化提取需要 Node + playwright-core")

    js = os.path.join(HERE, "sph_fetch.js")
    if not os.path.isfile(js):
        raise RuntimeError("缺少 scripts/sph_fetch.js")
    runtime = os.path.join(SKILL_DIR, ".runtime", "node_modules")
    if not os.path.isdir(runtime):
        raise RuntimeError("未安装 playwright-core，先跑 .runtime 下的 npm install playwright-core")

    env = os.environ.copy()
    env["NODE_PATH"] = runtime + (os.pathsep + env["NODE_PATH"] if env.get("NODE_PATH") else "")

    r = subprocess.run(
        [node, js, item.get("resolved_url") or item["input_url"]],
        capture_output=True, text=True, timeout=max(timeout * 6, 60),
        env=env, encoding="utf-8", errors="replace",
    )
    out = (r.stdout or "").strip()
    if not out:
        raise RuntimeError("sph_fetch.js 无输出：%s" % (r.stderr or "")[:300])
    d = json.loads(out)
    if not d.get("ok"):
        raise RuntimeError(d.get("error") or "sph_fetch.js 返回失败")

    return {
        "source": d.get("source"),
        "platform": "wechat_channels",
        "title": d.get("title"),
        "author": d.get("author"),
        "description": d.get("description"),
        "cover": d.get("cover"),
        "duration_sec": d.get("duration_sec"),
        "publish_time": d.get("publish_time"),
        "stats": d.get("stats") or {},
        "extras": dict(d.get("extras") or {}, avatar=d.get("avatar")),
    }


HANDLERS = {
    "bilibili": fetch_bilibili,
    "youtube": fetch_youtube,
    "douyin": fetch_douyin,
    "wechat_channels": fetch_wechat_channels,
    "web": fetch_generic,
}


def fetch_one(item, timeout=10):
    url = item.get("resolved_url") or item.get("input_url")
    platform = item.get("platform") or "web"
    warn_from = len(TLS_WARNINGS)
    out = {
        "url": url, "platform": platform, "label": item.get("label"),
        "ok": False, "error": None, "fallback": None,
    }

    handler = HANDLERS.get(platform, fetch_generic)
    try:
        data = handler(item, timeout)
        if data:
            out.update(data)
            out["ok"] = True
            return out
    except Exception as e:  # noqa: BLE001
        out["error"] = "%s: %s" % (type(e).__name__, e)

    # 平台专用路线失败 → 退到通用 og 抓取（常常还能拿到标题和封面）
    if handler is not fetch_generic:
        try:
            data = fetch_generic(item, timeout)
            if data and data.get("title"):
                data["source"] = "generic:og-meta(fallback)"
                data["note"] = "平台专用解析失败，已降级为 og/meta 抓取：%s" % out["error"]
                out.update(data)
                out["ok"] = True
                out["fallback"] = "generic"
                return out
        except Exception as e:  # noqa: BLE001
            out["fallback"] = "generic-failed"
            out["error"] = "%s ｜ fallback 亦失败: %s" % (out["error"], e)

    if len(TLS_WARNINGS) > warn_from:
        out["tls_warning"] = TLS_WARNINGS[warn_from:]
    return out


def main():
    ap = argparse.ArgumentParser(description="零依赖视频链接元信息抓取")
    ap.add_argument("url", nargs="?", help="单个链接")
    ap.add_argument("--from-router", metavar="JSON", help="link_router.py --json 的输出文件（- 表示 stdin）")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--out", metavar="PATH", help="把 JSON 写到文件")
    ap.add_argument("--timeout", type=float, default=10.0)
    args = ap.parse_args()

    items = []
    if args.from_router:
        raw = sys.stdin.read() if args.from_router == "-" else open(args.from_router, encoding="utf-8").read()
        items = json.loads(raw).get("links", [])
    elif args.url:
        items = [{"input_url": args.url, "resolved_url": args.url, "platform": "web", "label": "未判定"}]
    else:
        ap.error("需要 url 或 --from-router")

    results = [fetch_one(it, timeout=args.timeout) for it in items]
    payload = {"count": len(results), "results": results}

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        sys.stdout.write("已写入 %s（%d 条）\n" % (args.out, len(results)))
        return 0

    if args.json:
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    for i, r in enumerate(results, 1):
        head = "✅" if r["ok"] else "❌"
        sys.stdout.write("%s [%d] %s %s\n" % (head, i, r.get("label") or r["platform"], r["url"]))
        if r["ok"]:
            for k in ("title", "author", "description", "duration_sec", "cover"):
                if r.get(k):
                    v = str(r[k])
                    sys.stdout.write("    %-14s %s\n" % (k + ":", v[:120]))
            if r.get("stats"):
                # 0 是有意义的真实值（真的没人评论），只过滤 None
                st = {k: v for k, v in r["stats"].items() if v is not None}
                if st:
                    sys.stdout.write("    %-14s %s\n" % ("stats:", st))
            if r.get("extras"):
                ex = {k: v for k, v in r["extras"].items() if v}
                if ex:
                    sys.stdout.write("    %-14s %s\n" % ("extras:", str(ex)[:160]))
            sys.stdout.write("    %-14s %s\n" % ("source:", r.get("source")))
        else:
            sys.stdout.write("    %-14s %s\n" % ("error:", r["error"]))
        sys.stdout.write("\n")
    return 0 if any(r["ok"] for r in results) else 1


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    sys.exit(main())
