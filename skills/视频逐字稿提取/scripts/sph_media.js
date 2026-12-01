// 视频号原片提取（元宝解析链路，免费）——逐字稿管线的原片档
//
// 预览页（finder-preview）只给封面和文案，没有 mp4/m3u8，拿不到原片就做不了 ASR。
// 元宝用它服务端的权限换一个有 token 的播放页，从而拿到无水印直链。
//
// 原理（复刻自「视频号下载」技能，三步）：
//   1. 元宝站内同源调用 POST /api/weixin/get_parse_result
//      body {type:'video_channel_url', url:'<sph链接>', scene:1}
//      → 返回 data.playable_url（带 token 的 feed 播放页）
//   2. 打开 playable_url，等渲染后读 video 元素 → 无水印直链
//      ⚠ 不要用 exportId 直接调 get_feed_info，预览页会返回「此内容暂时无法播放」
//   3. 直链必须带 Referer: https://channels.weixin.qq.com/ 和 Range: bytes=0-，
//      否则 HTTP 200 但 0 字节
//
// 登录：元宝需要微信扫码。登录态保存在 .runtime/yuanbao-profile，
//       扫一次之后长期有效，不用每次扫。
//
// 用法（通常不直接跑，由 transcript.py --yuanbao 调用）：
//   node scripts/sph_media.js "<sph链接>"                    # 只拿直链
//   node scripts/sph_media.js "<sph链接>" --qr qr.png --wait 300
//   node scripts/sph_media.js "<sph链接>" --download out.mp4
//
// 退出码：0 成功；1 未登录/超时；2 其他错误

const fs = require('fs');
const path = require('path');
const https = require('https');
const http = require('http');
const { chromium } = require('playwright-core');

const TARGET = process.argv[2];
if (!TARGET || !/^https?:/i.test(TARGET)) {
  console.error('usage: node sph_media.js "<sph url>" [--qr qr.png] [--wait 300] [--download out.mp4] [--json]');
  process.exit(1);
}

function arg(name, def) {
  const i = process.argv.indexOf('--' + name);
  if (i > -1 && process.argv[i + 1] && !process.argv[i + 1].startsWith('--')) return process.argv[i + 1];
  return def;
}
const QR_PATH = arg('qr', null);
const WAIT = parseInt(arg('wait', '300'), 10);
const DOWNLOAD = arg('download', null);
const HEADED = process.argv.includes('--headed'); // 有头模式：弹出真实浏览器窗口，用户直接在窗口里扫码/快捷登录

const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36';
const PROFILE = path.join(__dirname, '..', '.runtime', 'yuanbao-profile');

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function launch() {
  const opts = [
    { channel: 'msedge' },
    { channel: 'chrome' },
    {},
  ];
  let lastErr;
  for (const o of opts) {
    try {
      return await chromium.launchPersistentContext(PROFILE, { ...o, headless: !HEADED, args: ['--no-sandbox'] });
    } catch (e) {
      lastErr = e;
    }
  }
  throw new Error('无法启动浏览器：' + (lastErr && lastErr.message));
}

function emit(obj) {
  console.log(JSON.stringify(obj, null, 2));
}

async function tryParse(page) {
  return page.evaluate(async (url) => {
    try {
      const r = await fetch('/api/weixin/get_parse_result', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ type: 'video_channel_url', url, scene: 1 }),
        credentials: 'include',
      });
      const t = await r.text();
      let j = null;
      try { j = JSON.parse(t); } catch (e) { j = { raw: t.slice(0, 300) }; }
      return { status: r.status, body: j };
    } catch (e) {
      return { status: 0, body: { err: String(e) } };
    }
  }, TARGET);
}

function download(url, out) {
  return new Promise((resolve, reject) => {
    const u = new URL(url);
    const mod = u.protocol === 'https:' ? https : http;
    const req = mod.request(url, {
      method: 'GET',
      headers: {
        'User-Agent': UA,
        Referer: 'https://channels.weixin.qq.com/',
        Range: 'bytes=0-',
      },
    }, (res) => {
      if (res.statusCode >= 300 && res.statusCode < 400 && res.headers.location) {
        return resolve(download(res.headers.location, out));
      }
      const chunks = [];
      res.on('data', (c) => chunks.push(c));
      res.on('end', () => {
        const buf = Buffer.concat(chunks);
        const head = buf.slice(4, 8).toString('latin1');
        if (buf.length < 1000 || head !== 'ftyp') {
          return reject(new Error(`文件异常（${buf.length} 字节，头 ${head}），疑似空文件`));
        }
        fs.writeFileSync(out, buf);
        resolve({ path: out, size: buf.length });
      });
    });
    req.on('error', reject);
    req.end();
  });
}

async function captureQR(page) {
  // 二维码有时效（约 1-2 分钟），过期后必须重新截一张。
  // 直接截图整页最稳：登录弹窗有时不会自动弹出，先尝试点「登录」唤出。
  const qrPath = QR_PATH || path.join(path.dirname(PROFILE), 'yuanbao_qr.png');
  let el = await page.$('.qrcode img, .qr-code img, .login-qrcode img, img[src*="qrcode"], img[src*="qr"], canvas');
  if (!el) {
    for (const sel of ['button:has-text("登录")', 'text=登录', '.login-btn']) {
      try {
        await page.click(sel, { timeout: 2500 });
        break;
      } catch (e) {
        /* 换下一个选择器 */
      }
    }
    await page.waitForTimeout(1500);
  }
  await page.screenshot({ path: qrPath, fullPage: false });
  return qrPath;
}

(async () => {
  const ctx = await launch();
  const page = await ctx.pages()[0] || (await ctx.newPage());

  await page.goto('https://yuanbao.tencent.com/chat', { waitUntil: 'domcontentloaded', timeout: 60000 }).catch(() => {});

  // 1) 先直接试，可能已经登录过（profile 里有 cookie）
  await page.waitForTimeout(2500);
  let res = await tryParse(page);

  // 2) 没登录 → 存二维码，等用户扫码（二维码约 1-2 分钟过期，需定时刷新）
  if (res.status !== 200 || (res.body && res.body.error)) {
    let qrSaved = null;
    try {
      qrSaved = await captureQR(page);
    } catch (e) {
      /* 截图失败不阻塞，继续等 */
    }
    console.error(`[sph_media] 未登录，二维码已保存：${qrSaved}（过期会自动刷新）`);

    const deadline = Date.now() + WAIT * 1000;
    let lastQrAt = Date.now();
    let waited = 0;
    while (Date.now() < deadline) {
      await sleep(3000);
      waited += 3;
      try {
        res = await tryParse(page);
      } catch (e) {
        continue;
      }
      if (res.status === 200 && !(res.body && res.body.error)) break;

      // 每 45 秒换一张新二维码（有头模式 110 秒，避免打断用户正在扫的码），并给一次心跳
      if (Date.now() - lastQrAt > (HEADED ? 110000 : 45000)) {
        lastQrAt = Date.now();
        try {
          await page.goto('https://yuanbao.tencent.com/chat', { waitUntil: 'domcontentloaded', timeout: 60000 }).catch(() => {});
          await page.waitForTimeout(1200);
          qrSaved = await captureQR(page);
          console.error(`[sph_media] 二维码已刷新：${qrSaved}（已等待 ${waited}s）`);
        } catch (e) {
          /* 刷新失败就下一轮再试 */
        }
      }
    }

    if (res.status !== 200 || (res.body && res.body.error)) {
      emit({
        ok: false,
        stage: 'login',
        error: `等待微信扫码超时（${WAIT} 秒）`,
        qr: qrSaved,
        api_response: res.body,
        hint: '二维码约 1-2 分钟过期，脚本会自动刷新；用微信扫最新的二维码登录元宝，登录态会保存在 .runtime/yuanbao-profile',
      });
      await ctx.close();
      process.exit(1);
    }
  }

  const data = (res.body && res.body.data) || {};
  const playable = data.playable_url;
  if (!playable) {
    emit({ ok: false, stage: 'parse', error: '元宝未返回 playable_url', api_response: res.body });
    await ctx.close();
    process.exit(2);
  }

  // 3) 打开播放页，读 video 元素
  const p2 = await ctx.newPage();
  await p2.goto(playable, { waitUntil: 'domcontentloaded', timeout: 60000 }).catch(() => {});
  let videoUrl = null;
  for (let i = 0; i < 24; i++) {
    await sleep(1000);
    videoUrl = await p2.evaluate(() => {
      const v = document.querySelector('video');
      if (!v) return null;
      return v.currentSrc || v.src || null;
    }).catch(() => null);
    if (videoUrl) break;
  }
  await p2.close();

  if (!videoUrl) {
    emit({ ok: false, stage: 'playable', error: '播放页未渲染出 video 元素', playable_url: playable });
    await ctx.close();
    process.exit(2);
  }

  const out = {
    ok: true,
    platform: 'wechat_channels',
    source: 'yuanbao:get_parse_result + finder.video.qq.com',
    url: TARGET,
    desc: data.desc || null,
    cover_url: data.cover_url || null,
    wx_export_id: data.wx_export_id || null,
    playable_url: playable,
    video_url: videoUrl,
  };

  if (DOWNLOAD) {
    try {
      const dl = await download(videoUrl, DOWNLOAD);
      out.download = dl;
    } catch (e) {
      out.download_error = String(e.message || e);
    }
  }

  emit(out);
  await ctx.close();
  process.exit(0);
})();
