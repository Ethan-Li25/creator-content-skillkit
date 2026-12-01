# 平台实测结论（速查）

> 反爬会变，遇到失效先看「失效征兆」再决定换路。结论均来自 2026-11-03 实测。

## 分发总表

| 平台 | 路线 | 逐字稿来源 | 登录 | 稳定度 |
|---|---|---|---|---|
| 抖音 | dy_transcript.js（浏览器拦详情接口） | AI逐字稿→官方字幕轨→ASR | 否 | ★★★☆ |
| B站 | yt-dlp + player/v2 | CC/AI字幕→ASR | 公开视频否 | ★★★★ |
| YouTube | yt-dlp + info | 平台字幕→ASR | 国内需代理 | ★★★ |
| TikTok | yt-dlp | 字幕→ASR | 区域限制 | ★★☆ |
| 快手 | yt-dlp | 字幕→ASR（不稳） | 否 | ★★☆ |
| 视频号 | sph_fetch.js（免费） / sph_media.js（--yuanbao --headed 元宝原片） | 元宝原片 → ASR；或平台文案 | 元宝档需微信扫一次码（有头弹窗） | ★★★ |
| 小红书 | — | 不支持，转人工素材 | 强反爬 | ★ |

---

## 抖音

- **详情接口不需要登录**：浏览器打开视频页 → 拦页面自己的 `aweme/v1/web/aweme/detail/`
  响应即 200（页面 JS 自带签名）。手拼 page.evaluate fetch 在主页上下文会 403、
  视频页上下文能 200——所以用拦截，别手拼
- CDN 地址（`douyinvod.com`）直接 curl 可下载，无水印，最高 1080P。
  记得带 `Referer: https://www.douyin.com/` 和 `Range: bytes=0-`，校验文件头 `ftyp`
- 快路（`video_text` / `video.subtitle`）未登录普遍为空（实测 2/2）→ ASR 是默认兜底
- `recommend_chapter_info`（AI 章节要点）不需要登录就有，没逐字稿时能交付结构
- **风控会波动**：同一天实测，早些时候全站 403/验证码中间页，晚些复测全部恢复。
  一次失败不要下结论，间隔一段时间或换线路再试
- 遗留接口 `web/api/v2/aweme/iteminfo` 已废弃（200 但空 body）

## B站

- **字幕检测走播放器接口**：`GET x/player/v2?aid=<aid>&cid=<cid>` → `data.subtitle.subtitles[]`，
  每条含 `lan` / `lan_doc` / `subtitle_url`。yt-dlp `--list-subs` 只列 CC 和弹幕，看不到 AI 字幕
- `subtitles` 为空就退 ASR，别犹豫——实测排行榜 5/5 样本为空，**B站字幕是稀缺品**
- `aid`/`cid` 从 `x/web-interface/view?bvid=` 拿；T0 元信息也走这个接口（字段最全）
- 1080P 高码率 / 4K 要大会员，普通 1080P 及以下公开可下
- API 直连偶发返回风控 HTML；带 `Accept-Encoding: gzip` + Referer 重试即可；
  视频页 HTML 的 `__INITIAL_STATE__` 可作备用数据源
- 字幕探测接口也会 412（Precondition Failed，风控）——实测 2026-11-03 一条 56 秒视频
  player/v2 探测直接 412，transcript.py 自动降级 yt-dlp 下载 + ASR，一次通过不用干预
- 分P 视频要指定 `?p=`，否则默认 P1

## 视频号

- 免费档（sph_fetch.js）：渲染 `finder-preview` 页拦 `get_feed_info`，拿文案+互动数据+封面，无需登录
- **原片档（sph_media.js，元宝解析，免费）**：预览页没有 `<video>`、没有 m3u8、没有 decodeKey，
  yt-dlp 直接 Unsupported URL——视频地址是加密的且页面根本不下发。元宝用它服务端的权限
  换了个有 token 的播放页，三步拿到无水印直链：
  1. 元宝站内同源 `POST /api/weixin/get_parse_result`，body `{type:'video_channel_url', url, scene:1}`
     → `data.playable_url`
  2. 打开 `playable_url` 读 `<video>` 元素的 `src`。**不要**拿 `exportId` 去调 `get_feed_info`，
     预览页会返回「此内容暂时无法播放」
  3. 直链必须带 `Referer: https://channels.weixin.qq.com/` 和 `Range: bytes=0-` 下载，
     否则 HTTP 200 但 0 字节；校验文件头 `ftyp`
- 登录：元宝要微信扫码，登录态存 `.runtime/yuanbao-profile`，扫一次长期有效。
  **一律用 `--headed` 有头模式**：弹出真实 Edge 窗口显示元宝登录页，用户在窗口里手机微信扫码
  或桌面微信在线时点「快捷登录」，脚本每 3 秒轮询登录态成功后自动继续；有头下二维码刷新
  放宽到 110 秒，避免打断用户正在扫的码。**无头截图搬运是坏路，实测别走**（qr.png → 本地
  http.server 展示会挂 → 浏览器桥打不开 localhost → base64 会话内渲染慢且每次过期都要重新
  截图裁剪转码；headless 截的是整页还要按比例裁剪二维码区域）
- **Windows 沙箱/后台坑**：后台 shell 跑 playwright 必挂——EPERM mkdir profile 目录、
  `Executable doesn't exist ... chromium_headless_shell`，且 msedge→chrome→bundled 循环
  只抛 lastErr 掩盖真实原因。正解：前台预建 `.runtime/yuanbao-profile` 目录 +
  `Start-Process` 分离启动（out/err 重定向到 `.runtime/sph_out.log` / `sph_err.log`，
  心跳「二维码已刷新/已等待 Ns」在 err 里，成功/超时 JSON 在 out 里）
- 实测（2026-11-03）`--yuanbao` 全链路通：40 秒方言叫卖视频——headed 扫码 → 元宝解析 →
  原片 1.8MB（带 Referer+Range 下载，ftyp 校验过）→ ASR 5 段 249 字；首段 30 秒长段出现
  同句重复 2.5 遍的循环幻觉，交付前已去重；东北方言个别句转写不准，如实标注
- 元宝接口是内部接口，随时可能改版或加签名；失败时明确报错，不静默降级
- 短链 `weixin.qq.com/sph/<id>` 会跳到 `channels.weixin.qq.com/finder-preview/pages/sph?id=<id>`（SPA）

## YouTube / TikTok

- YouTube oEmbed 只有标题/频道/封面；国内需代理
- yt-dlp info 的 `subtitles` / `automatic_captions` 有轨就拉，没有就 ASR
- TikTok 区域限制，失败转人工素材

## 快手 / 小红书 / 其他

- 快手 yt-dlp 时好时坏，成功率明显低于抖音，失败就转人工素材
- 小红书强反爬需登录态，**不要承诺能自动拿到内容**。两条路：用户给登录态浏览器，
  或「截图/文案/视频文件给我，照样能拆」
- 营销落地页：og / meta / `<video>` / m3u8 探测，常能拿到主卖点与 CTA；
  SPA 站点静态抓取只有空壳，交 yt-dlp 试

---

## 通用坑

- **ASR 错字集中在品牌名/英文术语**（workbuddy→workbody、理光GR→李光众、Deepseek harness→Deep SIGHARNY、
  徕卡→莱卡、理光→李光、直出预设包→直输与时报），交付前必须人工校对；有 AI 章节要点（抖音）时可交叉校验内容框架
- **长段循环幻觉**：whisper small 对 30 秒级无停顿长段会整句重复 2-3 遍（实测 40 秒视频首段
  同句 ×2.5），交付前按语义去重并注明；方言口语个别句转不准，如实标注不硬猜
- 质检「末尾无结束标点」不一定是截断——口语视频本身可能就这么收尾，对照时长判断再下结论
- transcript.py 跑新任务会清掉 cache 目录全部残留（含之前任务的 txt/json 逐字稿留档），
  要留档的内容交付后立即复制出去
- whisper 默认爱输出繁体，transcribe.py 已用 initial_prompt + zhconv 繁→简后处理双重兜底
- HuggingFace 下不动模型时自动切 hf-mirror；镜像站不支持 Xet，已设 `HF_HUB_DISABLE_XET=1`
- PyAV 必须 `av<16`（16+ 去掉了 metadata_errors 参数，faster-whisper 1.2.x 直接 TypeError）
- 音视频分轨的站点，yt-dlp 已用 `bv*+ba/b` + ffmpeg 合轨；仍没音轨就换档位
