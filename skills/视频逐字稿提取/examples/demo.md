# 实测样例：一条链接进，逐字稿出

两次真实跑通的记录（2026-11-03）。环境：Windows + 技能自带 venv。

## 样例 1：抖音（分享短链，ASR 兜底）

```bash
".runtime/venv/Scripts/python.exe" scripts/transcript.py \
  "https://v.douyin.com/yq4_zFT2Bvw/" --out-dir out/
```

实际发生的事：

1. 短链展开 → `aweme_id=7698318731264429348`
2. 浏览器打开视频页，拦到页面自己的详情接口响应（200，未登录）
3. `video_text` 和官方字幕轨都为空 → 触发 ASR 兜底
4. CDN 下载无水印原片（30MB）到 `.runtime/cache/` → whisper small 转写
5. 出稿后自动删除缓存视频

输出摘要：

```json
{
  "platform": "douyin",
  "title": "盘点主流AI智能体 #人工智能 #智能体",
  "author": "晓舟报告",
  "duration_sec": 253.38,
  "stats": {"like": 1471, "comment": 225, "share": 780, "collect": 206},
  "transcript_source": "asr",
  "quality": {"ok": false, "problems": ["末尾无结束标点（ASR 常见）"]}
}
```

逐字稿 152 段 1660 字，small 模型 CPU 约 1 分钟。ASR 错字示例：
workbuddy→workbody、心智→薪质、Deepseek harness→Deep SIGHARNY。
内容框架与抖音 AI 章节要点（workbuddy简单/codex好用/deepseek扩展/coder尴尬）完全吻合。

## 样例 2：B站（无字幕，ASR）

```bash
".runtime/venv/Scripts/python.exe" scripts/transcript.py \
  "https://www.bilibili.com/video/BV1TtY16tEUr/" --out-dir out/
```

实际发生的事：

1. 路由判定 bilibili，`view` 接口拿元信息（UP主「-唐青」，57 秒，3915 播放）
2. `player/v2` 探测字幕：`subtitles` 为空（yt-dlp `--list-subs` 也只有弹幕）
3. yt-dlp 下载合并（4.5MB）→ ASR → 16 段 295 字 → 删除缓存

ASR 错字示例：理光GR→李光众、预设→去设、直出预设包→直输与时报。
短教程类视频 ASR 效果很好，交付前校对一遍即可。

## 样例 3：视频号（两档：免费文案 / --yuanbao 元宝原片）

**免费档**（默认，无需登录）：

```bash
".runtime/venv/Scripts/python.exe" scripts/transcript.py \
  "https://weixin.qq.com/sph/AMAx5KogRL" --out-dir out/
```

输出 `transcript_source: platform_caption`——预览页无原片，平台文案就是最好结果，
报告里会标注「非逐字稿」。

**元宝原片档**（`--yuanbao`，拿真逐字稿）：

```bash
".runtime/venv/Scripts/python.exe" scripts/transcript.py \
  "https://weixin.qq.com/sph/AQpmtqMT8B" --yuanbao
```

实际发生的事：

1. 免费档先拿元信息（作者「AI产品经理小蓝」，2444 赞/5213 转发）
2. 元宝页面弹微信二维码（`.runtime/yuanbao_qr.png`），用户扫一次（约 1 分钟）
3. 元宝解析出无水印原片直链 → 下载到 `.runtime/cache/` → ASR 11 段 574 字 → 删缓存

逐字稿示例：「如果你能坚持每一晚瞬间看一集，一个月后你对AI的理解将会领先90%的人。
先说句实话，对AI不感兴趣的人大概率刷不到我。作为互联网最重粉的博主，我将对我的842个粉丝负责……」
——这是完整口播，免费档只能拿到标题那一句话。扫码后登录态长期有效，后续不用再扫。

## 共同行为

- 跑完 `.runtime/cache/` 是空的（视频用完即删）
- `--keep-cache` 可保留视频调试；`--model base` 可换更快/更准的模型
- 失败时退出码：2 不支持的平台 / 3 抓取失败 / 4 未拿到逐字稿
