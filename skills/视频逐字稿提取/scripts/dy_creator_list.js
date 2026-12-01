// 抖音博主主页作品列表抓取（浏览器拦截 aweme/post，免登录、不逆向签名）
//
// 用法：
//   node scripts/dy_creator_list.js <博主主页链接或 sec_user_id>
//   node scripts/dy_creator_list.js <url> --max 200
//
// 输出（stdout JSON）：
//   {"ok": true, "sec_user_id": "...", "nickname": "...",
//    "works_count": 主页作品总数（取自主页 user.aweme_count，权威值）,
//    "collected_count": 实抓条数, "complete": 是否抓全, "capped": 是否被 --max 截断,
//    "profile": {"nickname","signature","ip_location","follower_count","following_count","total_favorited","aweme_count","avatar"},
//    "videos": [
//      {"aweme_id","desc","digg_count","comment_count","share_count","collect_count",
//       "play_count","create_time","duration","cover","is_top","video_url"}
//   ]}
// 注意：total 仅为实抓条数（兼容旧调用），作品数量请用 works_count。
//
// 退出码：0 成功；1 参数；3 浏览器/抓取失败；4 未拿到作品

const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright-core');

const HERE = __dirname;
const RUNTIME = path.join(HERE, '..', '.runtime');
const PROFILE = path.join(RUNTIME, 'douyin-profile');

const arg = (name, def) => {
  const i = process.argv.indexOf('--' + name);
  if (i > -1 && process.argv[i + 1] && !process.argv[i + 1].startsWith('--')) return process.argv[i + 1];
  return def;
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function log(msg) { process.stderr.write('[dy_creator_list] ' + msg + '\n'); }

async function launch() {
  const opts = [{ channel: 'msedge' }, { channel: 'chrome' }, {}];
  let lastErr;
  for (const o of opts) {
    try {
      return await chromium.launchPersistentContext(PROFILE, {
        ...o, headless: true,
        args: ['--no-sandbox', '--mute-audio', '--disable-blink-features=AutomationControlled'],
      });
    } catch (e) { lastErr = e; }
  }
  throw new Error('无法启动浏览器：' + (lastErr && lastErr.message));
}

function isCaptcha(page) {
  const u = page.url();
  if (/verify/i.test(u)) return true;
  // 标题里含「验证码」也算
  return false;
}

function parseAweme(a) {
  const stats = a.statistics || {};
  const video = a.video || {};
  const covers = (video.cover && video.cover.url_list) || [];
  const awemeId = a.aweme_id || '';
  return {
    aweme_id: awemeId,
    desc: (a.desc || '').replace(/\n/g, ' ').trim(),
    digg_count: stats.digg_count || 0,
    comment_count: stats.comment_count || 0,
    share_count: stats.share_count || 0,
    collect_count: stats.collect_count || 0,
    play_count: stats.play_count || 0,
    create_time: a.create_time || 0,
    duration: video.duration ? Math.round(video.duration / 100) / 10 : 0,
    cover: covers[0] || '',
    is_top: !!a.is_top,
    video_url: 'https://www.douyin.com/video/' + awemeId,
  };
}

async function main() {
  const input = process.argv[2];
  if (!input) {
    process.stderr.write('用法: dy_creator_list.js <博主主页链接或 sec_user_id> [--max N]\n');
    process.exit(1);
  }
  const max = parseInt(arg('max', '1000'), 10) || 1000;

  // 支持直接传 sec_user_id
  let url = input;
  if (!/^https?:/i.test(input)) {
    url = 'https://www.douyin.com/user/' + input;
  }

  const ctx = await launch();
  const page = ctx.pages()[0] || await ctx.newPage();
  // 注意：不要用 setExtraHTTPHeaders 覆盖 UA，否则 aweme/post 响应体读不到（len=0）

  const items = new Map();
  let hasMore = true;
  let nickname = '';
  let profile = {};
  let worksCount = 0;

  // 主页资料接口：作品总数以 aweme_count 为准，不能用实抓条数替代
  page.on('response', (r) => {
    const u = r.url();
    if (!/aweme\/v1\/web\/user\/profile\//.test(u) || r.status() !== 200) return;
    r.text().then((text) => {
      try {
        if (!text || !text.startsWith('{')) return;
        const data = JSON.parse(text);
        const user = data.user || (data.data && data.data.user) || {};
        if (!user || !Object.keys(user).length) return;
        worksCount = parseInt(user.aweme_count, 10) || worksCount;
        profile = {
          nickname: user.nickname || '',
          signature: (user.signature || '').replace(/\n/g, ' ').trim(),
          ip_location: user.ip_location || '',
          follower_count: parseInt(user.follower_count, 10) || 0,
          following_count: parseInt(user.following_count, 10) || 0,
          total_favorited: parseInt(user.total_favorited, 10) || 0,
          aweme_count: worksCount,
          avatar: ((user.avatar_larger || user.avatar_thumb || {}).url_list || [])[0] || '',
        };
        if (!nickname && profile.nickname) nickname = profile.nickname;
        log('主页资料：作品总数=' + worksCount + '，粉丝=' + profile.follower_count);
      } catch (e) { /* ignore */ }
    }).catch(() => {});
  });

  page.on('response', (r) => {
    const u = r.url();
    if (!/aweme\/v1\/web\/aweme\/post\//.test(u) || r.status() !== 200) return;
    // 响应体必须在事件回调内读，延迟读会被浏览器丢弃（长度变 0）
    r.text().then((text) => {
      try {
        if (!text || !text.startsWith('{')) return;
        const data = JSON.parse(text);
        hasMore = !!data.has_more;
        const list = data.aweme_list || [];
        for (const a of list) {
          const id = a.aweme_id;
          if (id && !items.has(id)) {
            items.set(id, parseAweme(a));
            const nick = (a.author && a.author.nickname) || '';
            if (nick && !nickname) nickname = nick;
          }
        }
        log('解析一批：累计 ' + items.size + ' 条，has_more=' + hasMore);
      } catch (e) {
        process.stderr.write('[dy_creator_list] parse skip: ' + (e && e.message) + '\n');
      }
    }).catch(() => {});
  });

  log('打开主页：' + url);
  await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 60000 }).catch(() => {});
  await sleep(4000);

  // 解析 sec_user_id
  const m = page.url().match(/\/user\/([A-Za-z0-9_-]+)/);
  const secUid = m ? m[1] : (url.match(/\/user\/([A-Za-z0-9_-]+)/) || [])[1] || '';
  if (!secUid) {
    log('解析不到 sec_user_id，当前地址：' + page.url());
    await ctx.close();
    process.exit(3);
  }

  // 兜底：主页资料接口没拦到时，从页面「作品 N」标签读取总数（仍优先用接口值）
  if (!worksCount) {
    try {
      const domCount = await page.evaluate(() => {
        const txt = (document.body && document.body.innerText) || '';
        const mm = txt.match(/作品\s*[\(（]?\s*([0-9.]+)([万wW]?)\s*[\)）]?/);
        if (!mm) return 0;
        const n = parseFloat(mm[1]);
        if (!isFinite(n)) return 0;
        return Math.round(/[万wW]/.test(mm[2]) ? n * 10000 : n);
      });
      if (domCount > 0) {
        worksCount = domCount;
        log('主页资料接口未命中，改用页面「作品」标签：' + worksCount);
      }
    } catch (e) { /* ignore */ }
  }

  // 翻页滚动：有主页作品总数时以它为终止目标；无则按 --max。目标每轮重算，避免接口晚到导致多滚
  await page.mouse.move(640, 520);
  let idle = 0, last = items.size;
  while (idle < 10) {
    const target = worksCount ? Math.min(max, worksCount) : max;
    if (items.size >= target) break;
    if (isCaptcha(page)) {
      log('遇到验证码页面，无头模式无法处理，请稍后重试或在有头环境登录后再跑');
      break;
    }
    await page.mouse.wheel(0, 3200);
    await sleep(1800);
    if (items.size === last) idle += 1; else { idle = 0; last = items.size; }
    if (!hasMore && items.size > 0) { log('has_more=false，已到底'); break; }
  }

  // 拿不到昵称就从页面标题取
  if (!nickname) {
    try {
      const t = await page.title();
      const nm = t.match(/^(.+?)\s*[-–—]\s*抖音/);
      if (nm) nickname = nm[1].trim();
    } catch (e) { /* ignore */ }
  }

  await ctx.close();

  if (items.size === 0) {
    log('未采集到任何作品');
    process.exit(4);
  }

  // 按发布时间倒序
  const videos = Array.from(items.values()).sort((a, b) => b.create_time - a.create_time);
  const collected = videos.length;
  const complete = worksCount ? collected >= worksCount : null;
  if (worksCount && !complete) {
    log('注意：主页作品总数 ' + worksCount + ' 条，实抓 ' + collected + ' 条，未抓全（可能是私密/审核中/滚动中断）');
  }
  process.stdout.write(JSON.stringify({
    ok: true,
    sec_user_id: secUid,
    nickname: nickname || '',
    works_count: worksCount || 0,
    collected_count: collected,
    complete,
    capped: !!(worksCount && collected < worksCount && collected >= max),
    profile,
    total: collected,
    videos,
  }, null, 2));
  process.exit(0);
}

main().catch((e) => {
  process.stderr.write('[dy_creator_list] 失败：' + (e && e.message || e) + '\n');
  process.exit(3);
});
