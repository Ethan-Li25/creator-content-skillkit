// 视频号信息提取（免费路线）
//
// 原理：weixin.qq.com/sph/<id> 会跳到 channels.weixin.qq.com/finder-preview/pages/sph?id=<id>，
// 这是个 SPA，数据由 /finder-preview/api/feed/get_feed_info 返回。用真实浏览器渲染并拦截该响应，
// 就能拿到作者、完整文案、发布时间、点赞/收藏/转发/评论、封面。
//
// 注意：预览页只给封面和文案，不给可播放的 mp4（页面提示「可前往微信观看」）。
// 要原片仍需付费接口或用户手动保存。
//
// 依赖：playwright-core（npm i playwright-core）+ 本机 Chrome/Edge 或 ms-playwright 缓存
// 用法：node sph_fetch.js "https://weixin.qq.com/sph/AMAx5KogRL"
//      node sph_fetch.js "<url>" --json

const { chromium } = require('playwright-core');

const TARGET = process.argv[2];
if (!TARGET) {
  console.error('usage: node sph_fetch.js "<sph url>"');
  process.exit(1);
}

const UA =
  'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 ' +
  '(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1';

function num(s) {
  if (s === undefined || s === null || s === '') return null;
  const t = String(s).trim();
  if (/^\d+$/.test(t)) return parseInt(t, 10);
  const m = t.match(/^([\d.]+)\s*(万|w|W|亿)?$/);
  if (!m) return null;
  const n = parseFloat(m[1]);
  if (m[2] === '万' || m[2] === 'w' || m[2] === 'W') return Math.round(n * 10000);
  if (m[2] === '亿') return Math.round(n * 100000000);
  return Math.round(n);
}

async function launch() {
  const opts = [
    { channel: 'msedge', headless: true },
    { channel: 'chrome', headless: true },
    { headless: true },
  ];
  let lastErr;
  for (const o of opts) {
    try {
      return await chromium.launch({ ...o, args: ['--no-sandbox'] });
    } catch (e) {
      lastErr = e;
    }
  }
  throw new Error('无法启动浏览器：' + (lastErr && lastErr.message));
}

(async () => {
  let browser;
  try {
    browser = await launch();
  } catch (e) {
    console.log(JSON.stringify({ ok: false, error: e.message }, null, 2));
    process.exit(2);
  }

  const ctx = await browser.newContext({ viewport: { width: 414, height: 896 }, userAgent: UA, locale: 'zh-CN' });
  const page = await ctx.newPage();

  let feed = null;
  page.on('response', async (res) => {
    if (/get_feed_info/i.test(res.url()) && !feed) {
      try {
        const j = JSON.parse(await res.text());
        if (j && j.data) feed = j;
      } catch (e) {
        /* 非 JSON 就忽略 */
      }
    }
  });

  let gotoErr = null;
  try {
    await page.goto(TARGET, { waitUntil: 'domcontentloaded', timeout: 45000 });
  } catch (e) {
    gotoErr = e.message;
  }

  // 等接口回来，最多 15 秒
  for (let i = 0; i < 30 && !feed; i++) await page.waitForTimeout(500);

  const dom = await page.evaluate(() => {
    const items = Array.from(document.querySelectorAll('.operate .operate-item')).map((el) => {
      const icon = el.querySelector('i');
      const cls = icon ? (icon.getAttribute('class') || '') : '';
      const txt = el.querySelector('.operate-item-text');
      return { icon: cls, text: txt ? txt.textContent.trim() : null };
    });
    return {
      url: location.href,
      title: document.title,
      text: (document.body.innerText || '').replace(/\n{2,}/g, '\n').trim().slice(0, 1500),
      operates: items,
    };
  }).catch(() => ({ url: TARGET, title: null, text: null, operates: [] }));

  await browser.close();

  if (!feed) {
    console.log(JSON.stringify({
      ok: false,
      platform: 'wechat_channels',
      url: dom.url,
      error: gotoErr || '未捕获到 get_feed_info 响应（可能已失效或被风控）',
      dom_text: dom.text,
    }, null, 2));
    process.exit(1);
  }

  const d = feed.data || {};
  const a = d.authorInfo || {};
  const f = d.feedInfo || {};
  const desc = (f.description || '').trim();

  // 互动数按「页面图标」取值，不按接口字段名硬套。
  // 视频号预览页图标语义（已核对）：大拇指=点赞、分享=转发、心形=收藏、气泡=评论。
  // 接口字段名与之并不对应（拇指数在 favCountFmt、心形数在 likeCountFmt），按名字套会标反。
  const ICON_MAP = { thumb: 'like', share: 'share', heart: 'favorite', bubble: 'comment' };
  const stats = { like: null, favorite: null, share: null, comment: null, view: null };
  let statsSource = null;
  for (const it of dom.operates || []) {
    const m = (it.icon || '').match(/i-weui:([a-z\-]+?)-regular/);
    const key = m && ICON_MAP[m[1]];
    if (key && stats[key] === null) {
      stats[key] = num(it.text);
      statsSource = 'dom:operate-icon';
    }
  }
  if (stats.like === null && stats.share === null) {
    // DOM 结构变了才退到接口字段（按位置对应：fav=拇指=点赞，like=心形=收藏）
    stats.like = num(f.favCountFmt);
    stats.favorite = num(f.likeCountFmt);
    stats.share = num(f.forwardCountFmt);
    stats.comment = num(f.commentCountFmt);
    statsSource = 'api:field-position';
  }

  const out = {
    ok: true,
    platform: 'wechat_channels',
    label: '微信视频号',
    source: 'wechat_channels:finder-preview/get_feed_info',
    stats_source: statsSource,
    url: dom.url,
    title: desc ? desc.split('\n')[0].slice(0, 80) : null,
    author: a.nickname || null,
    description: desc || null,
    cover: f.coverUrl || null,
    avatar: a.headImgUrl || null,
    duration_sec: null,
    publish_time: f.createtime || null,
    stats,
    extras: {
      is_ad: f.isHardAd === true,
      hashtags: (desc.match(/#[^\s#]+/g) || []),
      dynamic_export_id: (d.sceneInfo || {}).dynamicExportId || null,
      video_playable: false,
      raw_stats_fields: {
        favCountFmt: f.favCountFmt,
        likeCountFmt: f.likeCountFmt,
        forwardCountFmt: f.forwardCountFmt,
        commentCountFmt: f.commentCountFmt,
      },
      note: '预览页只提供封面与文案，可播放 mp4 需走微信客户端或付费接口',
    },
  };
  console.log(JSON.stringify(out, null, 2));
})();
