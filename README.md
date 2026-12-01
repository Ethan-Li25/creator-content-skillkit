# 自媒体内容运营技能套件（4 个可迁移技能）

> 个人作品 · 李晨泽｜AI 应用 / 解决方案工程师｜[GitHub @Ethan-Li25](https://github.com/Ethan-Li25)
> 提示词 + 脚本形态的 4 套技能：逐字稿提取 → 内容入库 → 内容蒸馏 → 口播复刻，覆盖「从链接到可复用内容资产」的全链路。

**技术栈**：Python 3.10+ · faster-whisper · yt-dlp · playwright-core（浏览器拦截取流）· 飞书开放平台（知识库写入）

**可核对的量**：4 个技能 · 覆盖抖音 / 视频号 / B站 / YouTube / TikTok / 快手 6 平台 · 抖音三级降级取稿（AI 逐字稿 → 官方字幕轨 → 本地 ASR）· 21 个知识库模板 · 一键安装脚本（Windows / macOS）

**配套**：口播复刻技能实测把复刻语速偏差从 −11% 收敛到 0%，平均句长 14.6 → 13.4 字。

---
四套自媒体内容生产技能的可迁移安装包。复制到新电脑后，运行一条命令即可安装并自检环境。

| # | 技能 | 作用 | 依赖 |
|---|---|---|---|
| 1 | 口播内容复刻 | 视频 → 逐字稿 → 结构分析 → 选题共创 → 优化分镜 + 纯字幕 | 无（调用 4） |
| 2 | 自媒体内容入库 | 逐字稿批量沉淀为知识库资产（十段拆解、七库、总纲） | 飞书知识库 + lark-cli |
| 3 | 自媒体内容蒸馏 | 链接 → 逐字稿 → 拆解 → 资产 → 总纲，端到端流水线 | 2 + 4 + 飞书 + lark-cli |
| 4 | 视频逐字稿提取 | 抖音/B站/YouTube/TikTok/快手/视频号 → 带时间戳逐字稿 | Python 3.10+，可选 Node 18+ |

技能为**提示词 + 脚本**形态，由 Trae 识别调用，不是独立可执行程序。

---

## 一、目录结构

```
新媒体运营skill/
├── README.md               # 本文件
├── install.ps1             # Windows 一键安装
├── install.sh              # macOS / Linux 一键安装
└── skills/
    ├── 口播内容复刻/        # SKILL.md + references + templates + examples
    ├── 自媒体内容入库/      # SKILL.md + references/vault-template（建库模板）
    ├── 自媒体内容蒸馏/      # SKILL.md
    └── 视频逐字稿提取/      # SKILL.md + DEPLOY.md + scripts + requirements.txt
        └── .runtime/       # 仅含便携的 node_modules（playwright-core）
```

包内已剔除与机器绑定的运行时：Python venv（约 416MB）、抖音/元宝登录态（约 236MB）、
缓存与历史产出、日志。这些由安装脚本在新机器上重建，因此整包约 14MB。

---

## 二、环境要求

### 必备

| 项 | 版本 | 检查命令 | 说明 |
|---|---|---|---|
| Windows 10/11 或 macOS/Linux | — | — | 路径含中文已适配 |
| Python | 3.10 及以上 | `python --version` | 建 venv、跑 ASR 与元信息 |
| Trae | 当前版本 | — | 技能宿主，负责识别与调用 |

### 强烈建议

| 项 | 版本 | 用途 |
|---|---|---|
| Node.js | 18 及以上（含 npm） | 抖音/视频号浏览器路线；包内已带 playwright-core，仅 Node 缺失时才需要补 |
| Edge 或 Chrome | 任意近期版本 | 抖音详情拦截、视频号预览（Windows 自带 Edge 即可） |
| FFmpeg | 任意 | 可选；核心抽音轨已由 imageio-ffmpeg 自带二进制覆盖 |
| 网络 | 首次需联网 | 装 pip 依赖 + 下载 whisper small 模型（约 500MB） |
| 磁盘 | 预留 2GB+ | venv + 模型 + 临时视频缓存 |

### 账号与外部服务

| 项 | 说明 |
|---|---|
| 飞书账号 + lark-cli | 技能 2/3/4 的产物写入飞书知识库；需 `lark-cli auth login` 完成用户授权 |
| 两个飞书知识库 | 「逐字稿原文库」「自媒体运营库」，**必须由当前飞书账号创建** |
| 微信（视频号原片） | 仅在视频号 `--yuanbao` 路线需要，首次扫码一次 |

> 关键：技能 2/3 中写死了两个知识库的 `space_id`。换到**不同飞书账号**时必须改。
> 详见「五、换机注意事项」。

---

## 三、一键安装（推荐）

### Windows

在包目录打开 PowerShell，执行：

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

脚本会依次：环境检查 → 备份同名旧技能 → 复制 4 套技能到
`%USERPROFILE%\.trae-cn\skills\` → 重建 Python 环境 → 运行环境自检 → 输出结果。

常用参数：

```powershell
.\install.ps1 -Verify              # 只检查环境与包完整性，不做任何写入
.\install.ps1 -SkipBootstrap       # 只复制技能，跳过 pip 安装（离线/快速部署）
.\install.ps1 -TargetDir "D:\my-skills"   # 安装到自定义目录
```

### macOS / Linux

```bash
chmod +x ./install.sh
./install.sh
# 可选：./install.sh --verify | --skip-bootstrap | --target ~/my-skills
```

### 安装后必做

1. 安装并授权飞书命令行：`lark-cli auth login`（按 Trae 飞书插件指引）。
2. **完全退出并重开 Trae**，让它重新扫描技能目录。
3. 在 Trae 会话里说「列出可用技能」，确认四套技能已加载。

---

## 四、手动安装（不使用脚本）

```powershell
# 1. 复制技能（Windows）
$dest = "$env:USERPROFILE\.trae-cn\skills"
New-Item -ItemType Directory -Force -Path $dest | Out-Null
Copy-Item ".\skills\*" $dest -Recurse -Force

# 2. 重建 视频逐字稿提取 的 Python 环境
cd "$dest\视频逐字稿提取"
python scripts\bootstrap.py
python scripts\bootstrap.py --verify
python scripts\env_check.py
```

macOS/Linux 把 `python` 换成 `python3`，`$env:USERPROFILE\.trae-cn\skills` 换成
`~/.trae-cn/skills`。

---

## 五、换机注意事项

1. **飞书知识库与 space_id**
   技能 2/3 固定引用：
   - `逐字稿原文库`：`7707877683643813058`
   - `自媒体运营库`：`7707873403117505771`

   换成同一个飞书账号，直接可用；换成**另一个人的账号**，需新账号分别创建同名知识库，
   把新 `space_id` 替换到 `skills\自媒体内容入库\SKILL.md` 与
   `skills\自媒体内容蒸馏\SKILL.md` 中，并在运营库补齐 7 个固定一级页面。

2. **登录态不随包迁移**
   抖音/元宝的浏览器登录态、飞书授权都在 `.runtime` 或 Trae 凭据里。新机首次运行会
   重新扫码/授权，属正常现象。脚本会在执行前提示你做好准备。

3. **whisper 模型不随包迁移**
   首次 ASR 自动下载 small 模型（约 500MB），国内会自动切 hf-mirror 镜像。

4. **不要把 venv 拷过去**
   venv 含绝对路径，跨机器直接拷会失效。始终用 `bootstrap.py` 重建。

5. **路径含中文**
   `D:\桌面文档\个人项目\` 这类中文路径已适配；但部分 Python 包对特殊符号敏感，
   建议装到 `%USERPROFILE%\.trae-cn\skills`（默认行为）。

---

## 六、四个技能怎么用

### 1）视频逐字稿提取

```powershell
cd "$env:USERPROFILE\.trae-cn\skills\视频逐字稿提取"
.\.runtime\venv\Scripts\python.exe scripts\transcript.py "<视频链接>" --out-dir out\
```

- 抖音：AI 逐字稿 → 官方字幕轨 → ASR 兜底，三级自动降级，无需登录
- B站/YouTube/TikTok/快手：yt-dlp 下载 + 字幕探测，无字幕转 ASR
- 视频号：默认取平台文案；加 `--yuanbao` 拿原片做 ASR（首次需微信扫码）
- 批量：把单个链接换成博主主页链接，走 `scripts\batch_creator.py`

也可以直接在 Trae 里丢链接说「提取逐字稿 / 扒字幕 / 看这条视频讲了什么」。

### 2）自媒体内容入库

在 Trae 里说「把这些逐字稿入库 / 做十段拆解 / 建内容资产库」。
产出直接写入飞书「自媒体运营库」，本地不留副本。模板与规则见
`skills\自媒体内容入库\references\vault-template\`。

### 3）自媒体内容蒸馏

丢一条视频或博主主页链接，说「帮我蒸馏这条内容」。全程自动：
提取 → 写飞书原文库 → 十段拆解 → 七库沉淀 → 整篇覆盖总纲。

### 4）口播内容复刻

丢视频链接，说「复刻这条口播」。流程含强制交互点：**选题未经你确认，不会产出字幕**。
最终交付两份文件：原内容逐字稿分析 md + 纯字幕 txt。

---

## 七、常见问题

| 现象 | 处理 |
|---|---|
| `No matching distribution found` | pip 源问题。`python scripts\bootstrap.py --index-url https://pypi.org/simple` |
| 浏览器路线报没有 chromium | 装 Edge/Chrome，或 `npx playwright-core install chromium` |
| 模型下载慢/失败 | 先设 `set HF_ENDPOINT=https://hf-mirror.com` 再运行 |
| 元宝二维码过期 | 重跑带 `--yuanbao` 的命令，约 1–2 分钟自动刷新 |
| `av` 相关 TypeError | 依赖须为 `av>=10,<16`，重新跑 bootstrap 即可 |
| Trae 里看不到技能 | 确认技能在 `.trae-cn\skills\<技能名>\SKILL.md`，然后完全重启 Trae |
| 飞书写入 403/未授权 | `lark-cli auth login` 重新授权，并确认知识库由本人创建 |

---

## 八、卸载与回滚

安装脚本覆盖同名技能前会自动备份为 `<技能名>.bak-<时间戳>`，卸载即删除对应目录：

```powershell
Remove-Item "$env:USERPROFILE\.trae-cn\skills\口播内容复刻" -Recurse -Force
```

需要回滚时，把 `<技能名>.bak-<时间戳>` 改回原名即可。知识库内容不会被删除，
如需清理请在飞书中手动操作。

---

## 九、安全与隐私

- 包内**不含**任何登录态、Cookie、浏览器用户目录、API Key 或历史产出。
- 逐字稿与拆解内容只写入你自己的飞书知识库。
- ASR 缓存的视频在任务完成后自动删除，不在磁盘留存原片。
- 密钥与授权信息不写入技能目录，也不出现在对话中。

---

版本：套件 1.0（技能版本：口播内容复刻 0.2.4 / 视频逐字稿提取 0.4.0）
打包日期：2026-11-23
