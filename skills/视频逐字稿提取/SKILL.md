---
name: 视频逐字稿提取
description: 视频链接逐字稿提取。用户丢来一条视频链接（抖音/B站/YouTube/TikTok/快手/视频号或任意含视频的网页）并要求「提取逐字稿/扒字幕/看这条视频讲了什么」时使用；丢来抖音博主主页链接时走批量流程，按发布时间倒序逐条提稿。一个入口按平台分发，统一遵循「最快优先、ASR 兜底」：优先官方字幕/平台文本轨（有字幕直接解析、不下载视频）→ AI 逐字稿 → 无字幕才下载视频跑 ASR；抖音走三级管线，B站等先用 yt-dlp 探测字幕，视频号走 --yuanbao 元宝原片（有头弹窗扫码一次）→ 本地 ASR。产物统一为「基本信息+带时间戳逐字稿」Markdown，按视频信息重命名后写入飞书知识库「逐字稿原文库」。ASR 缓存视频用完即删。强制：必须以拿到真逐字稿为交付目标，平台文案不算完成；需扫码、验证、登录、装依赖等用户协助时，执行前必须提前告知用户做好准备。
version: 0.4.0
displayName: 视频链接逐字稿提取
license: MIT
permissions:
  - shell
metadata:
  requires:
    bins: ['python', 'lark-cli']
  optional: ['ffmpeg', 'node']
tags: ["逐字稿", "字幕提取", "视频解析", "抖音", "B站", "视频号", "ASR"]
---

# 视频链接 → 逐字稿

一条链接进来，输出**视频基本信息 + 带时间戳的逐字稿**。就干这一件事。

不编数字、不猜内容。拿不到就明说拿不到，并告诉用户换哪条路。

---

## 强制要求（最高优先级，先于一切策略）

1. **以拿到逐字稿为目标**：交付物必须是「带时间戳的真逐字稿」。`platform_caption`（平台文案）只是元信息，**不算完成**。免费档只给文案时必须主动升级（视频号 `--yuanbao` → 原片 → ASR），除非用户明确说只要文案/元信息。
2. **提前告知协助事项**：开工前先过一遍整条链路，凡中途可能需要用户操作的——微信扫码（视频号元宝档）、验证码/风控中间页、代理/登录、安装依赖、长时间 ASR 等待——必须在开始执行前一次性告诉用户，让其做好准备；不要跑到一半才停下来要协助。
3. **拿不到就明说**：说明卡在哪一步、缺什么协助、下一步换哪条路；不得把平台文案冒充逐字稿交付。

---

## 逐字稿获取优先级（最快优先，ASR 只做兜底）

**总原则：能直接拿到文本就不下载视频；ASR 是最后一条路，不是默认路。**

| 顺序 | 路径 | 判定与动作 | 是否下载视频 |
|---|---|---|---|
| 1 | 官方字幕 / 平台文本轨 | 详情接口或 info 里有 `subtitleInfos` / 字幕文件 / 平台文本 → 直接取文本解析成时间戳逐字稿 | **不下载** |
| 2 | AI 逐字稿（平台已生成的文本轨） | 详情接口返回 `video_text` / AI 字幕 → 直接采用 | **不下载** |
| 3 | 页面正文/简介中的自述文案 | 仅在无字幕时作为辅助，**不算逐字稿**，必须升级到第 4 步 | 不下载 |
| 4 | ASR 兜底 | 前两步都为空 → 才获取音视频下载 → 本地 faster-whisper 转写 | 下载，用完即删 |

执行约束：

- **不预下载**：任何情况下都先探测字幕，字幕存在就直接走 1/2，禁止「先下视频再找字幕」
- **记录来源**：`transcript_source` 必须如实写 `official_subtitle` / `ai_transcript` / `asr`，便于下游区分数据性质（ASR 有错字）
- **批量不例外**：博主主页批量提稿同样按此顺序，逐条判断；一条有字幕就不为它下载视频
- **平台差异**：抖音接口自带 `subtitleInfos`（优先）；B站等走 yt-dlp 时先 `--list-subs` 探测，命中字幕就不 `-f` 下载；视频号免费档拿不到原片时才用 `--yuanbao`（该路径本质是 ASR）
- **ASR 兜底时的前置告知**：需要下载/转写耗时、模型下载、扫码等，按强制要求第 2 条提前告知用户

---

## 30 秒上手

```bash
# 0. 环境自检（只需跑一次；装依赖跑 bootstrap.py）
python scripts/env_check.py

# 1. 直接出逐字稿（必须用技能自带 venv 的解释器）
".runtime/venv/Scripts/python.exe" scripts/transcript.py "<任意平台视频链接>"

# 2. 想要 Markdown 报告
".runtime/venv/Scripts/python.exe" scripts/transcript.py "<链接>" --out-dir out/
```

用户粘一整段分享文案（带 emoji、口令、多余文字）也能直接喂，脚本自己抽链接、展开短链、判平台。

---

## 路由：单条链接 vs 博主主页

`scripts/link_router.py` 会判定链接类型，按用户输入自动走两条流程之一，**提取过程和产物处理完全一致**，只是入口不同：

| 用户输入 | 判定 | 流程 | 脚本 |
|---|---|---|---|
| 单条视频链接（`/video/`、BV、youtube 等） | `is_creator_homepage=false` | 单条提稿 → Markdown → 写入飞书知识库 | `transcript.py` |
| 抖音博主主页（`/user/{sec_uid}`） | `is_creator_homepage=true` | 抓作品列表 → 按发布时间倒序逐条提稿 → 逐个写入飞书知识库 | `batch_creator.py` |

**批量流程（博主主页）**：

```bash
# 全量提稿并入库（默认飞书知识库「逐字稿原文库」）
".runtime/venv/Scripts/python.exe" scripts/batch_creator.py "<博主主页链接>"

# 只提最近 N 条
".runtime/venv/Scripts/python.exe" scripts/batch_creator.py "<链接>" --max 20

# 只生成本地 Markdown，不写入飞书（调试用）
".runtime/venv/Scripts/python.exe" scripts/batch_creator.py "<链接>" --max 5 --no-upload

# 指定写入的飞书知识库名
".runtime/venv/Scripts/python.exe" scripts/batch_creator.py "<链接>" --space "我的逐字稿库"
```

批量流程内部：
1. `dy_creator_list.js` 用浏览器拦截 `aweme/post`（作品列表）与 `user/profile`（主页资料），拿到全部作品（含点赞/收藏/分享/评论/时长/发布时间/封面），按 `create_time` 倒序；**作品总数取主页 `user.aweme_count`（`works_count`），接口未命中时回退页面「作品 N」标签，不能用实抓条数 `total/collected_count` 当作品数**
2. 逐条调用 `transcript.extract_one()`，按「字幕/平台文本轨优先 → AI 逐字稿 → 无字幕才下载视频跑 ASR」的顺序取稿，不为有字幕的视频下载视频
3. 用**博主列表的互动数据**为准生成 Markdown（含基本信息 + 带时间戳逐字稿；基本信息含主页作品数、封面）
4. 文件命名：`{发布日期}_{作者}_{标题}_赞{点赞}_藏{收藏}.md`
5. 写入飞书知识库；同名页面先删旧再新建（一个标题只留一份）

---

## 产物入库飞书知识库

- 默认知识库名：**逐字稿原文库**（飞书知识空间，space_id `7707877683643813058`；已建好，页面平铺在空间顶层）
- 身份：`lark-cli` 用户身份（需先 `lark-cli auth login`；失效时重跑登录即可）
- 单条流程：`transcript.py` 出 Markdown 后自动调用 `feishu_wiki.upload_markdown(path, space_name="逐字稿原文库")`
- 写入走 `wiki +node-create`（建 docx 节点）→ `docs +update --command overwrite --doc-format markdown`（覆盖正文）
- 页面标题 = Markdown 文件名去掉 `.md`；正文首个 H1 由脚本改写为页面标题，保证与飞书页面标题一致
- 同名页面先 `wiki +node-delete` 删旧，再同名新建；不加时间戳、不留第二份
- 空间按名称解析（`wiki spaces list` 匹配），不硬编码 ID；找不到空间时报错并提示先在飞书创建

---

## 一个入口，按平台分发

```
transcript.py（唯一入口）
 ├─ 抖音          → dy_transcript.js（node，浏览器拦详情接口）
 │                    Tier 1 官方字幕 subtitleInfos → Tier 2 video_text（AI 逐字稿）→ Tier 3 ASR 兜底
 ├─ 视频号        → sph_fetch.js（node，免费文案档）
 │                    --yuanbao → sph_media.js 元宝解析拿无水印原片 → ASR 真逐字稿
 └─ B站/YouTube/TikTok/快手/普通网页 → yt-dlp 先探测字幕（有字幕直接解析、不下载）→ 无字幕才下载 → ASR
```

| 平台 | 路线 | 逐字稿来源（按优先级） | 登录 |
|---|---|---|---|
| 抖音 | dy_transcript.js 三级管线 | 官方字幕轨 → AI 逐字稿 → ASR | 否 |
| B站 | yt-dlp + player/v2 字幕探测 | CC/AI 字幕 → ASR | 公开视频否 |
| YouTube / TikTok | yt-dlp + info 字幕探测 | 平台字幕 → ASR | 国内访问 YouTube 需代理 |
| 快手 | yt-dlp | 字幕 → ASR（支持不稳） | 否 |
| 视频号 | sph_fetch.js 免费档 → `--yuanbao` 元宝原片档 | 元宝原片 → ASR（默认目标）；平台文案仅作元信息 | 元宝档需微信扫一次码，执行前先告知用户 |
| 小红书 | — | 不支持（强反爬），转人工素材 | — |

**为什么抖音要单独一条 node 管线**：抖音详情接口裸请求必 403（ArgusSecurityPlugin），
必须在浏览器页面上下文里同源发请求。`dy_transcript.js` 的做法是打开视频页、
**拦截页面自己发出的详情响应**——页面 JS 自带签名，不用自己算，也不需要登录。

**为什么视频号免费档只能给文案**：`finder-preview` 预览页全程只有封面和文案，
播放器位置是「可前往微信观看」提示，没有 mp4、没有 m3u8，拿不到原片就做不了 ASR。
这不是解析失败，是平台设计如此。免费档只用来拿元信息——按强制要求，默认仍须升级 `--yuanbao` 拿真逐字稿。

**视频号要真逐字稿 → `--yuanbao`（元宝原片档）**：元宝用它服务端的权限换一个有 token
的播放页，拿到无水印直链，再走本地 ASR：

```bash
".runtime/venv/Scripts/python.exe" scripts/transcript.py "<视频号链接>" --yuanbao
```

- **发起前必须先告知用户：首次运行需要微信扫码**（见强制要求第 2 条），并加 `--headed` 让浏览器可见
- **登录扫码一律用有头模式**（`node scripts/sph_media.js "<url>" ... --headed`）：弹出真实 Edge
  窗口直接显示元宝登录页，用户在窗口里用手机微信扫码、或桌面微信在线时点「快捷登录」；
  脚本每 3 秒轮询登录态，成功后自动继续。无头模式二维码只落到 `.runtime/yuanbao_qr.png`
  （45 秒自动刷新），**截图搬运给用户的链路不可靠**（本地 http.server 会挂、浏览器桥打不开
  localhost、每次过期要重新截图裁剪转码），实测不要走
- 登录态存 `.runtime/yuanbao-profile`，**之后不用再扫**
- 拿到原片后自动走下载 → ASR → 删缓存的完整链路，`transcript_source: asr`
- 元宝接口是内部接口，随时可能改版；解析失败会自动报错并提示，不会静默给错数据

---

## ASR 与缓存策略

- 需要 ASR 时，原片下载到 `.runtime/cache/`，**任务完成（成功或失败）后自动删除**
- 注意：transcript.py 跑新任务时会**清掉 cache 目录全部残留**（含之前任务的 txt/json 逐字稿）；
  需要留档的逐字稿在交付后立即复制出去
- `--keep-cache` 保留视频（调试用）；`--model base/small/...` 指定 ASR 模型（默认按时长自动选）
- ASR 是本地 faster-whisper（CPU），速度参考：4 分钟视频 small 模型约 1 分钟
- **ASR 必有错字，交付前必须人工校对**；品牌名/英文术语是重灾区（workbuddy→workbody 这类）
- **长段循环幻觉**：small 模型对 30 秒级无停顿长段会整句重复 2-3 遍（实测 40 秒视频首段同句
  重复 2.5 次），交付前按语义去重并向用户注明；方言口语个别句转不准，如实标注不硬猜
- 有字幕轨时优先字幕（零错字），ASR 只是兜底——但实测 B 站字幕轨 5/5 样本为空，
  抖音未登录态快路 2/2 为空，**ASR 是事实上的主路径**

**模型与乱码的处理**（transcribe.py 已内置，知道原理就行）：
HuggingFace 连不上自动切 hf-mirror 镜像；whisper 默认爱输出繁体，先用 `initial_prompt="以下是普通话的简体中文内容"` 掰，再用 zhconv 做繁→简后处理兜底（实测单靠 prompt 会出现前繁体后简体的混排）；`condition_on_previous_text=False` 防幻觉。

---

## 输出契约

stdout 一个 JSON（`--out-dir` 时另写一份同内容 Markdown）：

```json
{
  "ok": true,
  "platform": "bilibili",
  "url": "https://www.bilibili.com/video/BV...",
  "content_id": "BV...",
  "title": "...", "author": "...", "publish_time": "...", "duration_sec": 57,
  "stats": {"view": 3915, "like": 95},
  "description": "...",
  "transcript_source": "asr | official_subtitle | ai_transcript | platform_caption",
  "segments": [{"start": 0, "end": 2.96, "text": "..."}],
  "transcript": "[00:00:00.00 → 00:00:02.96] ...\n...",
  "quality": {"ok": true, "problems": []}
}
```

- `transcript_source` 说清逐字稿怎么来的，报告里必须原样带出——ASR 和有字幕的数据性质不同
- `transcript_source` 为 `platform_caption` 时不算拿到逐字稿（见强制要求），默认必须升级路径拿真逐字稿
- `quality.problems` 非空 = 质检发现问题（太短/占位符/末尾截断），交付前看一眼
- 数字一个都不许编。互动数据缺失就留空并写明原因

**批量入口（batch_creator.py）额外输出**：`works_count`（主页作品总数，取自 `user.aweme_count`，权威值）、`collected_count`（实抓条数）、`complete`（是否抓全）、`capped`（是否被 `--max` 截断）、`profile`（昵称/简介/IP/粉丝/获赞/作品数/头像）。**作品数量一律用 `works_count`，`total` 仅为兼容旧调用的实抓数。**

---

## 平台速查（反爬现状）

| 平台 | 稳定性 | 关键事实 |
|---|---|---|
| B站 | ★★★★ | 公开 API 最稳；字幕轨稀缺（实测 0/5）；1080P 高码率要大会员 |
| 抖音 | ★★★☆ | 必须浏览器路线；风控会波动，单次失败换时段复测；CDN 直链带 Referer+Range 可下 |
| 视频号 | ★★★ | 免费档拿文案互动数据；`--yuanbao --headed` 元宝解析拿无水印原片（弹窗扫码一次）→ 可 ASR |
| YouTube | ★★★ | 国内需代理；oEmbed 只能拿标题 |
| TikTok | ★★☆ | 区域限制 |
| 快手 | ★★☆ | yt-dlp 时好时坏 |
| 小红书 | ★ | 强反爬，直接转人工素材 |

抖音风控波动的实测记录（同一天）：早些时候全站 403/验证码中间页，晚些复测全部恢复。
**一次失败不要下结论**，间隔一段时间或换线路再试。

---

## 降级矩阵（失败了别重试，换路）

| 现象 | 判断 | 动作 |
|---|---|---|
| 短链展开超时 | 网络或代理 | 加 `--no-expand` 直接吃原始短链 |
| 抖音详情没拦到响应 | 风控或改版 | 换个时段重跑；仍不行让用户给文案/文件 |
| B站 API 返回风控 HTML | 出口 IP 被限 | 重试；视频页 HTML 的 `__INITIAL_STATE__` 是备用数据源 |
| 字幕文件解析失败 | 格式特殊 | 自动退 ASR，不用管 |
| ASR 报「没有可用引擎」 | 装错解释器 | 用 venv 解释器：`.runtime/venv/Scripts/python.exe` |
| 下下来的 mp4 没音轨 | 平台音视频分轨 | 脚本已用 `bv*+ba/b` 合轨；仍失败换档位 |
| 同一个链接连续失败 | 路不对，不是运气 | 停，换路或转人工素材，别重试第三次 |
| playwright 报 EPERM mkdir / Executable doesn't exist（仅后台跑时） | 后台 shell 跑 node 管线，浏览器子进程必挂；msedge→chrome 循环只抛 lastErr 掩盖真实原因 | 别后台跑：前台预建 profile 目录，`Start-Process` 分离启动并把 out/err 重定向到 `.runtime/*.log` |
| 二维码展示链路反复挂（http.server 不可用 / 浏览器桥打不开 localhost） | headless 截图搬运本身就是坏路 | 改 `--headed` 弹真实浏览器窗口让用户直接扫，不搬运二维码 |
| ASR 同一句整段重复 2-3 遍 | whisper small 长段循环幻觉 | 交付前按语义去重并向用户注明 |

---

## 合规红线

- **不编造**：互动数据、时间点一律来自接口或页面，缺失即留空
- **标来源**：`transcript_source` 是什么就写什么，ASR 和有字幕的数据不混写
- **不搬运**：产出是逐字稿和分析，不二次分发原片
- **不绕过**：遇到登录墙就走人工素材，不尝试破解
- **缓存即删**：ASR 视频用完删除，不在磁盘留原片

---

## 文件清单

```
视频逐字稿提取/
├── SKILL.md                  # 本文件
├── requirements.txt          # 核心依赖（yt-dlp / faster-whisper / ffmpeg / zhconv）
├── scripts/
│   ├── transcript.py         # 单条入口：平台分发 + 缓存管理 + 统一输出（extract_one 可被批量复用）
│   ├── batch_creator.py      # 批量入口：博主主页 → 作品列表 → 逐条提稿 → 写入飞书知识库
│   ├── feishu_wiki.py        # Markdown 写入飞书知识库（node-create → docs overwrite，同名先删旧）
│   ├── link_router.py        # 链接抽取 / 短链展开 / 平台判定 / 博主主页识别（零依赖）
│   ├── fetch_meta.py         # 各平台元信息（零依赖，可单独用）
│   ├── dy_transcript.js      # 抖音单视频三级管线：官方字幕 → AI逐字稿 → ASR兜底
│   ├── dy_creator_list.js    # 抖音博主作品列表：拦 aweme/post + user/profile（作品总数取 aweme_count）
│   ├── sph_fetch.js          # 视频号免费档：渲染 preview 页拦 get_feed_info（文案+互动数据）
│   ├── sph_media.js          # 视频号原片档：元宝解析链路拿无水印 mp4（首次微信扫码，之后长期有效）
│   ├── transcribe.py         # 本地 ASR（faster-whisper）
│   ├── bootstrap.py          # 建 .runtime/venv 并装齐依赖（换机器后跑这个）
│   └── env_check.py          # 环境自检（零依赖）
├── .runtime/
│   ├── venv/                 # 全部 Python 依赖（不随包分发，bootstrap.py 一键重建）
│   ├── node_modules/         # playwright-core（随包分发）
│   ├── douyin-profile/       # 抖音浏览器 profile（首次使用自动创建，无需登录）
│   ├── yuanbao-profile/      # 元宝登录态（首次需微信扫码，之后长期有效）
│   ├── batch_out/            # 批量流程生成的 Markdown（本地留档）
│   └── cache/                # ASR 视频缓存（用完即删）
└── references/
    └── platform-matrix.md    # 各平台实测结论与坑
```

换机器 / 换目录：整个目录拷过去 → `python scripts/bootstrap.py`（重建 venv 装 Python 依赖）→ `python scripts/bootstrap.py --with-node`（浏览器路线需要 node_modules，包内已带可跳过）。首次 ASR 会自动下载 whisper 模型（small 约 500MB，需联网）；抖音/视频号浏览器路线需要本机装有 Edge 或 Chrome。
