// 抖音逐字稿三级管线（复刻自开源项目 songshi-douyin-transcript 的逐字稿能力）
//
// 开源项目原做法（豆包工作环境）：
//   浏览器采集列表/详情 → web.fetch 视频页 → 页面内容含完整逐字稿 → 分页读到完整
// 本脚本的落地改造（不依赖豆包 web.fetch，全部本地可跑）：
//   获取顺序（最快优先，ASR 只做兜底）：
//   ① 官方字幕轨 subtitleInfos：只拉字幕文件，带时间戳，不发 ASR
//   ② AI 逐字稿 video_text：详情接口直出，零错字，无时间戳
//   ③ ASR 兜底：下载原片 → 本地 faster-whisper 完整播放转写（带时间戳）
//   附赠 chapter_info：AI 章节要点（有摘要有章节，无逐字稿时也能交付结构）
//
// 实测结论（2026-11-03，未登录态）：
//   - 详情接口走浏览器页面拦截即可 200，不需要登录
//   - video_text / subtitleInfos 在未登录下常为空；登录态下更稳定
//   - 因此顺序固定为「字幕 → AI 逐字稿 → ASR」，不预先下载视频
//
// 用法：
//   node scripts/dy_transcript.js <链接或aweme_id>                    # 只探测，报告能拿到哪档
//   node scripts/dy_transcript.js <链接或aweme_id> --asr              # 无快路时自动下载+ASR
//   node scripts/dy_transcript.js <链接或aweme_id> --asr --out-dir out/  # 顺带写 Markdown（开源项目同款格式）
//   node scripts/dy_transcript.js <链接或aweme_id> --save-json d.json --download v.mp4
//
// 退出码：0 拿到逐字稿；1 参数；3 详情接口失败；4 无逐字稿且未开 --asr；5 ASR 失败

const fs = require('fs');
const path = require('path');
const http = require('http');
const https = require('https');
const { execFileSync } = require('child_process');
const { chromium } = require('playwright-core');

const HERE = __dirname;
const RUNTIME = path.join(HERE, '..', '.runtime');
// 允许用环境变量覆盖 profile 目录（共享 profile 被占用时换新目录，无需登录）
const PROFILE = process.env.DY_PROFILE || path.join(RUNTIME, 'douyin-profile');

const UA_PC = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36';

function arg(name, def) {
  const i = process.argv.indexOf('--' + name);
  if (i > -1 && process.argv[i + 1] && !process.argv[i + 1].startsWith('--')) return process.argv[i + 1];
  return def;
}
const has = (name) => process.argv.includes('--' + name);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// ---------- 短链展开 ----------
// v.douyin.com/xxx/ → 302 → iesdouyin.com/share/video/<id>/?...
function expandShortLink(url) {
  return new Promise((resolve, reject) => {
    const req = https.request(url, { method: 'GET', headers: { 'User-Agent': UA_PC } }, (res) => {
      if (res.statusCode >= 300 && res.statusCode < 400 && res.headers.location) {
        res.resume();
        return resolve(res.headers.location);
      }
      res.resume();
      resolve(url); // 没跳转就当普通链接用
    });
    req.on('error', reject);
    req.setTimeout(15000, () => { req.destroy(); reject(new Error('短链展开超时')); });
    req.end();
  });
}

function parseAwemeId(input) {
  const m = input.match(/(?:\/video\/|modal_id=|aweme_id=)(\d{6,})/);
  if (m) return m[1];
  if (/^\d{6,}$/.test(input)) return input;
  return null;
}

// ---------- 浏览器 ----------
async function launch() {
  const opts = [{ channel: 'msedge' }, { channel: 'chrome' }, {}];
  let lastErr;
  for (const o of opts) {
    try { return await chromium.launchPersistentContext(PROFILE, { ...o, headless: true, args: ['--no-sandbox', '--mute-audio'] }); }
    catch (e) { lastErr = e; }
  }
  throw new Error('无法启动浏览器：' + (lastErr && lastErr.message));
}

// 打开视频页，拦截页面自己发出的 aweme/detail 响应（页面 JS 带签名，比手拼 fetch 稳）
async function captureDetail(ctx, id) {
  const page = await ctx.pages()[0] || await ctx.newPage();
  let captured = null;
  page.on('response', async (r) => {
    const u = r.url();
    if (/aweme\/v1\/web\/aweme\/detail\//.test(u) && !captured) {
      try {
        const t = await r.text();
        if (t.includes('aweme_detail')) captured = { status: r.status, text: t };
      } catch (e) { /* 忽略 */ }
    }
  });
  await page.goto(`https://www.douyin.com/video/${id}`, { waitUntil: 'domcontentloaded', timeout: 60000 }).catch(() => {});
  // 给页面一点时间把详情接口发出来
  for (let i = 0; i < 20 && !captured; i++) await sleep(1000);
  return { page, captured };
}

// ---------- 字段提取 ----------
function fmtDateTime(ts) {
  if (!ts) return null;
  const d = new Date(ts * 1000);
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

function pickBestVideo(detail) {
  const gears = [];
  for (const br of ((detail.video || {}).bit_rate || [])) {
    for (const p of ((br.play_addr || {}).url_list || [])) {
      gears.push({ gear: br.gear_name, w: br.width, h: br.height, url: p });
    }
  }
  gears.sort((a, b) => (b.w * b.h) - (a.w * b.h));
  return gears[0] || null;
}

function httpGet(url, headers, maxBytes) {
  return new Promise((resolve, reject) => {
    const u = new URL(url);
    const mod = u.protocol === 'https:' ? https : http;
    const req = mod.request(url, { method: 'GET', headers }, (res) => {
      if (res.statusCode >= 300 && res.statusCode < 400 && res.headers.location) {
        res.resume();
        return resolve(httpGet(res.headers.location, headers, maxBytes));
      }
      const chunks = [];
      let size = 0;
      res.on('data', (c) => {
        size += c.length;
        if (maxBytes && size > maxBytes) { req.destroy(); return reject(new Error('响应超过大小上限')); }
        chunks.push(c);
      });
      res.on('end', () => resolve(Buffer.concat(chunks)));
    });
    req.on('error', reject);
    req.end();
  });
}

// ---------- Tier 2：官方字幕轨解析 ----------
// subtitleInfos[].Url 指向字幕文件，常见两种格式：
//   a) JSON {"document":[{"index":1,"start_time":0,"end_time":2400,"text":"..."}]}（毫秒）
//   b) WebVTT / SRT
function parseCaptionFile(buf) {
  const text = buf.toString('utf-8');
  const trimmed = text.trim();
  if (trimmed.startsWith('{') || trimmed.startsWith('[')) {
    try {
      const j = JSON.parse(trimmed);
      const doc = j.document || j.data || j;
      if (Array.isArray(doc)) {
        const segs = doc.map((d) => ({
          start: ((d.start_time || 0) / 1000),
          end: ((d.end_time || 0) / 1000),
          text: String(d.text || '').trim(),
        })).filter((s) => s.text);
        if (segs.length) return { format: 'json', segments: segs };
      }
    } catch (e) { /* 不是 JSON，按文本格式继续试 */ }
  }
  // WebVTT
  if (/^WEBVTT/m.test(text)) {
    const segs = [];
    const blocks = text.split(/\n\n+/);
    for (const b of blocks) {
      const m = b.match(/(\d{2}:\d{2}:\d{2}[.,]\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}[.,]\d{3})[\s\S]*?\n([\s\S]+)$/);
      if (m) segs.push({ start: vttTs(m[1]), end: vttTs(m[2]), text: m[3].replace(/<[^>]+>/g, '').replace(/\n/g, ' ').trim() });
    }
    if (segs.length) return { format: 'vtt', segments: segs };
  }
  // SRT
  if (/\d{2}:\d{2}:\d{2}[.,]\d{3}\s*-->/.test(text)) {
    const segs = [];
    const blocks = text.split(/\n\n+/);
    for (const b of blocks) {
      const m = b.match(/(\d{2}:\d{2}:\d{2}[.,]\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}[.,]\d{3})[\s\S]*?\n([\s\S]+)$/);
      if (m) segs.push({ start: vttTs(m[1]), end: vttTs(m[2]), text: m[3].replace(/\n/g, ' ').trim() });
    }
    if (segs.length) return { format: 'srt', segments: segs };
  }
  return null;
}

function vttTs(s) {
  const m = s.match(/(\d{2}):(\d{2}):(\d{2})[.,](\d{3})/);
  if (!m) return 0;
  return (+m[1]) * 3600 + (+m[2]) * 60 + (+m[3]) + (+m[4]) / 1000;
}

// ---------- 质量校验（复刻开源项目的完整性原则） ----------
// 注意：只匹配「整句占位」类短语，不能用单字（「略」会误伤「战略」「策略」，「省略」会误伤「省略号」）
const PLACEHOLDER_RE = /(完整内容|web\.fetch|已通过[^。]{0,12}获取|内容已获取|内容太长|此处省略|以下省略|占位符)/;
function validateTranscript(text) {
  const problems = [];
  if (!text) return { ok: false, problems: ['逐字稿为空'] };
  if (text.length < 50) problems.push(`长度仅 ${text.length} 字（<50，短视频口播通常至少几十字）`);
  if (PLACEHOLDER_RE.test(text)) problems.push('包含占位符文字');
  if (!/[。！？…!?\.]$/.test(text.trim())) problems.push('末尾不是结束标点，可能在句子中间被截断');
  return { ok: problems.length === 0, problems };
}

// ---------- Markdown 输出（开源项目同款结构） ----------
function writeMarkdown(outDir, idx, rec) {
  const pad = idx < 10 ? String(idx) : String(idx).padStart(2, '0');
  const file = path.join(outDir, `${pad}_${rec.aweme_id}.md`);
  const lines = [
    `# ${rec.title || '(无标题)'}`,
    '',
    '## 基本信息',
    `- **账号名称**：${rec.author || ''}`,
    `- **发表日期**：${rec.publish_time || ''}`,
    `- **视频链接**：${rec.url}`,
    `- **点赞**：${rec.stats.like ?? ''}`,
    `- **评论**：${rec.stats.comment ?? ''}`,
    `- **转发**：${rec.stats.share ?? ''}`,
    `- **逐字稿来源**：${rec.transcript_source}`,
    '',
    '## 介绍/文案',
    rec.caption || '',
    '',
  ];
  if (rec.chapters && rec.chapters.length) {
    lines.push('## 章节要点（AI 生成）', '');
    if (rec.chapter_abstract) lines.push(rec.chapter_abstract, '');
    for (const c of rec.chapters) {
      const mm = Math.floor(c.timestamp / 60000), ss = Math.floor((c.timestamp % 60000) / 1000);
      lines.push(`- **${String(mm).padStart(2, '0')}:${String(ss).padStart(2, '0')}** ${c.desc}：${c.detail}`);
    }
    lines.push('');
  }
  lines.push('## 逐字稿', '', rec.transcript || '', '');
  fs.writeFileSync(file, lines.join('\n'), 'utf-8');
  return file;
}

// ---------- 主流程 ----------
(async () => {
  const input = process.argv[2];
  if (!input || input.startsWith('--')) {
    console.error('用法: node dy_transcript.js <链接或aweme_id> [--asr] [--out-dir DIR] [--download out.mp4] [--save-json d.json]');
    process.exit(1);
  }

  // 1. 链接归一化
  let realUrl = input;
  if (/^https?:\/\//.test(input) && /v\.douyin\.com/.test(input)) {
    try { realUrl = await expandShortLink(input); } catch (e) { console.error('[warn] 短链展开失败，按原样继续: ' + e.message); }
  }
  const id = parseAwemeId(realUrl);
  if (!id) {
    console.error(JSON.stringify({ ok: false, error: '无法从输入解析出 aweme_id：' + input }));
    process.exit(1);
  }

  // 2. 浏览器拦截详情
  const ctx = await launch();
  const { page, captured } = await captureDetail(ctx, id);
  if (!captured) {
    console.error(JSON.stringify({ ok: false, stage: 'detail', aweme_id: id, error: '未拦截到详情接口响应（页面可能被风控或改版）' }));
    await ctx.close();
    process.exit(3);
  }
  const detail = JSON.parse(captured.text).aweme_detail;
  if (!detail) {
    console.error(JSON.stringify({ ok: false, stage: 'detail', aweme_id: id, error: '详情响应缺少 aweme_detail' }));
    await ctx.close();
    process.exit(3);
  }

  // 3. 提取字段
  const st = detail.statistics || {};
  const vid = detail.video || {};
  const rec = {
    ok: true,
    platform: 'douyin',
    aweme_id: id,
    url: `https://www.douyin.com/video/${id}`,
    title: detail.desc || '',
    caption: detail.caption || '',
    author: (detail.author || {}).nickname || null,
    author_id: (detail.author || {}).sec_uid || null,
    publish_time: fmtDateTime(detail.create_time),
    duration_sec: (vid.duration || 0) / 1000 || null,
    stats: {
      like: st.digg_count, comment: st.comment_count,
      share: st.share_count, collect: st.collect_count,
    },
    hashtags: (detail.text_extra || []).map((t) => t.hashtag_name).filter(Boolean),
    transcript_source: null,
    transcript: null,
    transcript_segments: null,
    quality: null,
  };
  const rc = detail.recommend_chapter_info || null;
  if (rc) {
    rec.chapter_abstract = rc.chapter_abstract || null;
    rec.chapters = (rc.recommend_chapter_list || []).map((c) => ({ desc: c.desc, detail: c.detail, timestamp: c.timestamp }));
  }

  // 4. 分级决策：字幕优先（零 ASR、无需下载视频），其次 AI 逐字稿，最后 ASR
  const videoText = String(detail.video_text || '').trim();
  const subtitleInfos = ((vid.subtitle || {}).subtitleInfos) || [];

  if (subtitleInfos.length) {
    const allSegs = [];
    const tracks = [];
    for (const si of subtitleInfos) {
      if (!si.Url) continue;
      tracks.push({ lang: si.LanguageCodeName || si.LanguageCode || '?', url: si.Url });
      try {
        const buf = await httpGet(si.Url, { 'User-Agent': UA_PC, Referer: 'https://www.douyin.com/' }, 20 * 1024 * 1024);
        const parsed = parseCaptionFile(buf);
        if (parsed) {
          allSegs.push(...parsed.segments);
          rec.subtitle_format = parsed.format;
        }
      } catch (e) {
        console.error('[warn] 字幕文件拉取失败: ' + e.message);
      }
    }
    rec.subtitle_tracks = tracks;
    if (allSegs.length) {
      allSegs.sort((a, b) => a.start - b.start);
      rec.transcript_source = 'tier2_official_subtitle';
      rec.transcript_segments = allSegs;
      rec.transcript = allSegs.map((s) => s.text).join('');
    } else {
      rec.transcript_note = '有字幕轨声明但字幕文件解析失败，改用下一优先级';
    }
  }

  if (!rec.transcript && videoText) {
    rec.transcript_source = 'tier1_video_text';
    rec.transcript = videoText;
    rec.transcript_note = '抖音 AI 逐字稿，详情接口直出，未经 ASR 无转写错误，无时间戳';
  }

  if (!rec.transcript) {
    rec.transcript_source = 'tier3_asr_required';
  }

  // 5. Tier 3 ASR 兜底
  if (rec.transcript_source === 'tier3_asr_required' && has('asr')) {
    const best = pickBestVideo(detail);
    if (!best) {
      console.error(JSON.stringify({ ...rec, ok: false, error: '拿不到视频地址，无法 ASR' }));
      await ctx.close();
      process.exit(5);
    }
    const workDir = arg('work-dir', path.join(RUNTIME, 'cache'));
    fs.mkdirSync(workDir, { recursive: true });
    const mp4 = arg('download', path.join(workDir, `dy_${id}.mp4`));
    if (!fs.existsSync(mp4) || fs.statSync(mp4).size < 1024) {
      console.error('[asr] 下载原片: ' + mp4);
      try {
        const buf = await httpGet(best.url, { 'User-Agent': UA_PC, Referer: 'https://www.douyin.com/', Range: 'bytes=0-' }, 500 * 1024 * 1024);
        if (buf.length < 1024 || buf.slice(4, 8).toString('latin1') !== 'ftyp') throw new Error('文件异常（' + buf.length + ' 字节）');
        fs.writeFileSync(mp4, buf);
        rec.download = { path: mp4, size: buf.length, gear: best.gear };
      } catch (e) {
        console.error(JSON.stringify({ ...rec, ok: false, error: '原片下载失败: ' + e.message }));
        await ctx.close();
        process.exit(5);
      }
    }
    // 调技能 venv 里的 transcribe.py
    const venvPy = process.platform === 'win32'
      ? path.join(RUNTIME, 'venv', 'Scripts', 'python.exe')
      : path.join(RUNTIME, 'venv', 'bin', 'python');
    if (!fs.existsSync(venvPy)) {
      console.error(JSON.stringify({ ...rec, ok: false, error: '找不到 venv 解释器，先跑 scripts/bootstrap.py' }));
      await ctx.close();
      process.exit(5);
    }
    const outPrefix = mp4.replace(/\.[^.]+$/, '');
    console.error('[asr] 转写中（faster-whisper，完整播放）...');
    try {
      execFileSync(venvPy, [path.join(HERE, 'transcribe.py'), mp4, '--out', outPrefix], { stdio: ['ignore', 'ignore', 'inherit'] });
    } catch (e) {
      console.error(JSON.stringify({ ...rec, ok: false, error: 'ASR 执行失败: ' + (e.message || e) }));
      await ctx.close();
      process.exit(5);
    }
    const asrJson = outPrefix + '.json';
    if (!fs.existsSync(asrJson)) {
      console.error(JSON.stringify({ ...rec, ok: false, error: 'ASR 未产出结果（可能无音轨/无人声）' }));
      await ctx.close();
      process.exit(5);
    }
    const asr = JSON.parse(fs.readFileSync(asrJson, 'utf-8'));
    rec.transcript_source = 'tier3_asr';
    rec.transcript_segments = asr.segments;
    rec.transcript = asr.segments.map((s) => s.text).join('');
    rec.asr_meta = { model: asr.model, language: asr.language, duration_sec: asr.duration_sec, segments: asr.segments.length };
    rec.transcript_note = '本地 faster-whisper 完整播放转写，ASR 必有错字，交付前需人工校对';
  }

  rec.quality = validateTranscript(rec.transcript);

  // 6. 保存
  const sj = arg('save-json', null);
  if (sj) fs.writeFileSync(sj, JSON.stringify(detail, null, 2), 'utf-8');

  const outDir = arg('out-dir', null);
  if (outDir && rec.transcript) {
    fs.mkdirSync(outDir, { recursive: true });
    rec.markdown = writeMarkdown(outDir, 1, rec);
  }

  console.log(JSON.stringify(rec, null, 2));

  // 7. 退出码
  await ctx.close();
  if (!rec.transcript) {
    if (!has('asr')) {
      console.error('[hint] 无 AI 逐字稿/官方字幕轨。加 --asr 可下载原片用本地 whisper 兜底转写。');
      process.exit(4);
    }
    process.exit(5);
  }
  process.exit(0);
})().catch((e) => {
  console.error('FATAL: ' + (e && e.message ? e.message : e));
  process.exit(1);
});
