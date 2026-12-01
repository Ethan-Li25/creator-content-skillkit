"""抖音博主主页 → 批量提取逐字稿 → 统一入库飞书知识库。

流程：
  1. dy_creator_list.js 抓取博主全部作品（含点赞/收藏/分享/评论），按发布时间倒序
  2. 逐条调用 transcript.extract_one() 提取逐字稿（复用单条管线，三级管线 + ASR 兜底）
  3. 以博主列表的互动数据为准，生成 Markdown（基本信息 + 带时间戳逐字稿）
  4. 文件按「{发布日期}_{作者}_{标题}_赞{点赞}_藏{收藏}.md」命名
  5. 上传到飞书知识库（默认「逐字稿原文库」），同名页面先删旧再新建

用法：
  ".runtime/venv/Scripts/python.exe" scripts/batch_creator.py "<博主主页链接>"
  ".runtime/venv/Scripts/python.exe" scripts/batch_creator.py "<链接>" --max 10 --no-upload
"""

import argparse
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_ROOT = os.path.dirname(HERE)
NODE = "node"
DY_LIST = os.path.join(HERE, "dy_creator_list.js")
OUT_DIR = os.path.join(SKILL_ROOT, ".runtime", "batch_out")

sys.path.insert(0, HERE)
import transcript  # noqa: E402
import feishu_wiki  # noqa: E402

SPACE_NAME = feishu_wiki.DEFAULT_SPACE_NAME


def log(msg):
    print("[batch] %s" % msg, file=sys.stderr, flush=True)


def run_creator_list(url, max_count):
    """调用 dy_creator_list.js，返回 {sec_user_id, nickname, videos}。"""
    if not os.path.isfile(DY_LIST):
        raise RuntimeError("找不到 dy_creator_list.js：%s" % DY_LIST)
    env = dict(os.environ, NODE_PATH=os.path.join(SKILL_ROOT, ".runtime", "node_modules"))
    cmd = [NODE, DY_LIST, url, "--max", str(max_count)]
    log("抓取博主作品列表...")
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=env, timeout=300)
    if p.returncode != 0:
        raise RuntimeError("作品列表抓取失败：%s" % (p.stderr[:300] or "退出码 %d" % p.returncode))
    try:
        data = json.loads(p.stdout)
    except Exception:
        raise RuntimeError("作品列表返回非 JSON：%s" % p.stdout[:300])
    if not data.get("ok"):
        raise RuntimeError("作品列表抓取失败：%s" % data)
    works = int(data.get("works_count") or 0)
    got = len(data.get("videos", []))
    if works:
        log("博主「%s」主页作品 %d 条，实抓 %d 条%s" % (
            data.get("nickname", "?"), works, got,
            "（已抓全）" if got >= works else "（未抓全：私密/审核中/滚动中断，勿把实抓数当作品总数）"))
    else:
        log("博主「%s」实抓 %d 条（未取到主页作品总数）" % (data.get("nickname", "?"), got))
    return data


def process_one(v, author, do_upload, works_count=0):
    """处理单条视频：提稿 → 写 md → 入库飞书。返回 (ok, node_token_or_error)。

    产物构建复用 transcript.build_markdown / build_filename，
    与单条流程产物完全一致；互动数据以博主列表为准。
    """
    url = v["video_url"]
    try:
        result = transcript.extract_one(url)
    except Exception as e:
        return False, "提稿失败：%s" % str(e)[:200]

    info = {
        "title": v.get("desc") or result.get("title"),
        "author": author,
        "url": v.get("video_url", ""),
        "publish_time": v.get("create_time"),  # unix 时间戳 → transcript._parse_date_str
        "duration_sec": v.get("duration") or result.get("duration_sec"),
        "stats": {
            "digg_count": v.get("digg_count", 0),
            "collect_count": v.get("collect_count", 0),
            "share_count": v.get("share_count", 0),
            "comment_count": v.get("comment_count", 0),
            "view_count": v.get("play_count", 0),
        },
        "is_top": v.get("is_top"),
        "cover": v.get("cover", ""),
        "works_count": works_count,
        "transcript_source": result.get("transcript_source"),
        "note": result.get("note"),
        "transcript": result.get("transcript", ""),
    }
    md = transcript.build_markdown(info)
    fn = transcript.build_filename(info)

    os.makedirs(OUT_DIR, exist_ok=True)
    fpath = os.path.join(OUT_DIR, fn)
    with open(fpath, "w", encoding="utf-8") as f:
        f.write(md)

    if not do_upload:
        return True, "本地已存：%s" % fn

    try:
        node = feishu_wiki.upload_markdown(fpath, space_name=SPACE_NAME)
        return True, node
    except Exception as e:
        return False, "入库失败：%s" % str(e)[:200]


def main():
    global SPACE_NAME
    ap = argparse.ArgumentParser(description="抖音博主主页批量提稿并入库飞书知识库")
    ap.add_argument("url", help="博主主页链接（douyin.com/user/... 或 sec_user_id）")
    ap.add_argument("--max", type=int, default=1000, help="最多处理视频数，默认 1000（安全上限，不是作品总数）")
    ap.add_argument("--space", default=SPACE_NAME, help="飞书知识库名，默认「逐字稿原文库」")
    ap.add_argument("--no-upload", action="store_true", help="只生成本地 Markdown，不上传飞书知识库")
    args = ap.parse_args()
    SPACE_NAME = args.space

    data = run_creator_list(args.url, args.max)
    videos = data.get("videos", [])
    author = data.get("nickname") or ""
    works_count = int(data.get("works_count") or 0)
    if not videos:
        log("没有可处理的视频")
        return 1

    # 已按 create_time 倒序；--max 截断
    videos = videos[: args.max]
    if works_count and len(videos) < works_count:
        log("警告：主页作品 %d 条，本次处理 %d 条（--max 截断或主页部分作品不可见）" % (works_count, len(videos)))

    log("开始逐条提稿（共 %d 条），产物目录：%s" % (len(videos), OUT_DIR))
    log("入库目标飞书知识库：%s" % SPACE_NAME)
    if args.no_upload:
        log("（--no-upload 已开启，不上传飞书知识库）")

    ok_cnt, fail_cnt = 0, 0
    failures = []
    for i, v in enumerate(videos, 1):
        log("[%d/%d] %s" % (i, len(videos), (v.get("desc") or "")[:40]))
        ok, info = process_one(v, author, do_upload=not args.no_upload, works_count=works_count)
        if ok:
            ok_cnt += 1
            log("    ✓ %s" % info)
        else:
            fail_cnt += 1
            failures.append((v.get("video_url"), info))
            log("    ✗ %s" % info)
        time.sleep(0.5)  # 礼貌间隔

    log("==== 完成：成功 %d，失败 %d ====" % (ok_cnt, fail_cnt))
    if failures:
        log("失败列表：")
        for url, err in failures:
            log("  %s → %s" % (url, err))
    return 0 if fail_cnt == 0 else 2


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    sys.exit(main())
