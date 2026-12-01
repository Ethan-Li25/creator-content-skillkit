# video-link-extractor 部署说明（换环境必读）

本包是「视频链接 → 逐字稿」技能的完整分发版：**脚本 + 文档 + playwright-core 依赖**全量打包，
Python 虚拟环境不随包分发（含绝对路径、约 430MB，且与机器绑定），到新环境用一条命令重建。

## 一、环境要求

| 项 | 要求 | 用途 |
|---|---|---|
| Python | 3.10 及以上（命令行 `python --version` 可查） | 建 venv、跑 ASR / 元信息 |
| Node.js | 18 及以上（含 npm） | 抖音 / 视频号浏览器路线 |
| 浏览器 | Edge 或 Chrome（Windows 一般自带 Edge） | 抖音详情拦截、视频号预览页 |
| 网络 | 首次运行需联网 | 装依赖、下载 whisper 模型（约 500MB） |
| 磁盘 | 建议留 2GB+ | venv + 模型 + 视频缓存 |

## 二、部署步骤（新环境第一次）

```bash
# 1. 解压后进入技能目录（下面命令都在这个目录里执行）

# 2. 重建 Python 环境（约 2-5 分钟，装 yt-dlp / faster-whisper / ffmpeg / zhconv）
python scripts/bootstrap.py

# 3. 验证依赖装齐
python scripts/bootstrap.py --verify

# 4. 环境总自检（零依赖，可反复跑）
python scripts/env_check.py
```

> 包内 `.runtime/node_modules` 已带 playwright-core，**不需要**再跑 `--with-node`；
> 只有当 node_modules 丢失或损坏时，才需要 Node.js 环境并执行 `python scripts/bootstrap.py --with-node`。

## 三、使用

唯一入口（用 bootstrap 建好的 venv 解释器跑）：

```bash
# Windows
.runtime\venv\Scripts\python.exe scripts\transcript.py "<视频链接>" --out-dir out/

# macOS / Linux
.runtime/venv/bin/python scripts/transcript.py "<视频链接>" --out-dir out/
```

- 抖音：自动走「AI 逐字稿 → 官方字幕轨 → ASR 兜底」三级管线，无需登录
- B 站 / YouTube / TikTok / 快手：yt-dlp 下载 + 字幕探测，无字幕自动 ASR
- 视频号：免费档拿平台文案；`--yuanbao` 走元宝解析拿原片做 ASR（**首次需微信扫码**，
  二维码在 `.runtime/yuanbao_qr.png`，约 1-2 分钟过期、自动刷新）
- 首次 ASR 会自动下载模型（small 约 500MB），之后走本地缓存
- ASR 视频下载到 `.runtime/cache/`，任务完成后自动删除，不在磁盘留原片

## 四、常见问题

1. **`No matching distribution found`**：pip 默认源被墙。bootstrap.py 会自动依次尝试
   pypi.org → 阿里云 → 默认源；仍失败可手动指定：
   `python scripts/bootstrap.py --index-url https://pypi.org/simple`
2. **浏览器路线报没有 chromium**：本机没装 Edge/Chrome。装一个即可，或用
   `npx playwright-core install chromium`（需 Node 环境）。
3. **模型下载慢/失败**：脚本会自动切 hf-mirror 镜像；也可先设
   `set HF_ENDPOINT=https://hf-mirror.com`（Windows）再运行。
4. **元宝扫码过期**：重新跑一次带 `--yuanbao` 的命令即可，登录态会长期保持。

详细平台实测结论见 `references/platform-matrix.md`，输出格式示例见 `examples/demo.md`。
