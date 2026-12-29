/* 练盯盘：看真实的开盘头两个小时，自己决定买不买、什么时候买，隔天开盘卖。行情在 watching-data.js */
(() => {
  const D = window.KW, $ = id => document.getElementById(id);
  if (!D?.nights?.length || !$('watching')) return;
  const KEY = 'kantu-watching', COST = .001, SPEED = [600, 220], BAR = 3, NAMES = {over:'涨过买点', above:'没涨过买点，在均价上方', below:'没涨过买点，在均价下方', deep:'从今晚高点跌了 5% 以上'};
  const pct = (x, d=1) => { const v = +(100*x).toFixed(d); return (v>0?'+':v<0?'−':'')+Math.abs(v).toFixed(d)+'%'; }, num = x => x.toFixed(2);
  /* prices are in hundredths, with yesterday's close at 100.00. Each bar is BAR minutes long. The buying level is the opening plus half of yesterday's range */
  function open(n) {
    const bars = [], average = []; let last = 10000, v = 10000;
    for (let i = 0; i < n.b.length; i += 4) { const o = last+n.b[i], c = o+n.b[i+1]; bars.push([o, Math.max(o, c)+n.b[i+2], Math.min(o, c)-n.b[i+3], c].map(x=>x/100)); last = c; }
    for (const a of n.a) { v += a; average.push(v/100); }
    let r = last; const rest = n.r.map(x => (r += x)/100), [yo, yh, yl] = n.y.map(x=>x/100);
    return {bars, average, rest, next:n.n/100, yo, yh, yl, fell:!!n.f, days:n.s, level:bars[0][0]+(yh-yl)/2, day:n.d};
  }
  const state = (g, i) => { const p = g.bars[i][3], high = Math.max(...g.bars.slice(0, i+1).map(b=>b[1])); return p>=g.level ? 'over' : p<=.95*high ? 'deep' : p>=g.average[i] ? 'above' : 'below'; };
  /* what made such a purchase better in the past, known at the opening */
  const plus = g => [g.days>=2 && `连跌 ${g.days} 天`, g.bars[0][0]<=97 && `低开 ${(100-g.bars[0][0]).toFixed(1)}%`].filter(Boolean);
  /* what it brought by the next opening: paid is a price, null means nothing was bought */
  const worth = (g, paid) => paid==null ? null : g.next/paid-1-COST;
  const byRule = g => { if (!g.fell) return null; const i = g.bars.findIndex(b=>b[1]>=g.level); return i<0 ? null : {i, paid:Math.max(g.level, g.bars[i][0])}; };

  let S = {used:[], log:[]}, g = null, i = 0, timer = 0, speed = 0, done = null;
  try { const saved = JSON.parse(localStorage.getItem(KEY)); if (Array.isArray(saved?.used) && Array.isArray(saved.log)) S = saved; } catch {}
  const keep = () => { try { localStorage.setItem(KEY, JSON.stringify(S)); } catch {} };

  function draw() {
    const svg = $('wsvg'), W = Math.max(300, svg.clientWidth || 600), Hh = 340, right = 92, top = 14, low = Hh-16, total = g.bars.length, tail = done ? 26 : 0, step = (W-right-30)/(total+tail), B = g.bars, to = done ? total-1 : i;
    const lines = [[g.level, '买点', 'var(--mag)', 1], [100, '昨收', 'var(--soft)'], [g.yh, '昨高', 'var(--soft)'], [g.yl, '昨低', 'var(--soft)']];
    let hi = -1/0, lo = 1/0; for (let k = 0; k <= to; k++) { hi = Math.max(hi, B[k][1]); lo = Math.min(lo, B[k][2]); }
    for (const [p, , , must] of lines) if (must || Math.abs(p/B[0][0]-1)<.05) { hi = Math.max(hi, p); lo = Math.min(lo, p); }
    if (done) { hi = Math.max(hi, g.next, ...g.rest); lo = Math.min(lo, g.next, ...g.rest); }
    const room = (hi-lo)*.05 || 1, x = k => 26+(k+.5)*step, y = p => top+(hi+room-p)/(hi-lo+2*room)*(low-top), w = Math.max(1.6, step*.66), out = [];
    /* yesterday as one candle on the left */
    const yc = 100>=g.yo ? 'var(--up)' : 'var(--dn)', clip = p => Math.max(top, Math.min(low, y(p))); out.push(`<g fill="${yc}" stroke="${yc}" opacity=".75"><line x1="11" x2="11" y1="${clip(g.yh)}" y2="${clip(g.yl)}" stroke-width="2"/><rect x="5" y="${clip(Math.max(g.yo, 100))}" width="12" height="${Math.max(2, clip(Math.min(g.yo, 100))-clip(Math.max(g.yo, 100)))}" stroke="none"/></g>`);
    let taken = []; for (const [p, name, color, must] of [...lines].sort((m, n)=>n[0]-m[0])) { const yy = y(p); if (yy<top-2 || yy>low+2) continue; let ty = yy+4; while (taken.some(t=>Math.abs(t-ty)<14)) ty += 14; taken.push(ty); out.push(`<line x1="24" x2="${W-right+4}" y1="${yy}" y2="${yy}" stroke="${color}" stroke-width="${must ? 1.8 : 1}" stroke-dasharray="${must ? '6 4' : '2 4'}"/><text x="${W-right+8}" y="${ty}" fill="${color}" font-weight="${must ? 700 : 400}">${name} ${p.toFixed(1)}</text>`); }
    out.push(`<path d="${g.average.slice(0, to+1).map((p, k)=>(k?'L':'M')+x(k).toFixed(1)+' '+y(p).toFixed(1)).join('')}" fill="none" stroke="var(--blue)" stroke-width="1.8"/>`);
    for (let k = 0; k <= to; k++) { const [o, h, l, c] = B[k], color = c>=o ? 'var(--up)' : 'var(--dn)', a = y(Math.max(o, c)); out.push(`<g fill="${color}" stroke="${color}"${done && k>done.at ? ' opacity=".5"' : ''}><line x1="${x(k)}" x2="${x(k)}" y1="${y(h)}" y2="${y(l)}" stroke-width="1"/><rect x="${x(k)-w/2}" y="${a}" width="${w}" height="${Math.max(1, y(Math.min(o, c))-a)}" stroke="none"/></g>`); }
    if (done) {
      const X = k => x(total-1)+(k+1)*(tail-4)*step/g.rest.length; out.push(`<path d="M${x(total-1)} ${y(B[total-1][3])}${g.rest.map((p, k)=>`L${X(k).toFixed(1)} ${y(p).toFixed(1)}`).join('')}" fill="none" stroke="var(--ink)" stroke-width="1.4" opacity=".6"/>`);
      const mark = (xx, p, text, color, up) => out.push(`<circle cx="${xx}" cy="${y(p)}" r="5" fill="${color}" stroke="var(--bg,var(--land))" stroke-width="2"/><text class="pin" x="${xx}" y="${y(p)+(up ? 19 : -10)}" text-anchor="middle" font-weight="700" fill="${color}">${text}</text>`);
      if (done.rule) mark(x(done.rule.i), done.rule.paid, '规则', 'var(--mag)', false); if (done.paid) mark(x(done.at), done.paid, '你买', 'var(--ink)', true); mark(x(total+tail-1.5), g.next, '隔天开盘', 'var(--brown)', false);
    }
    svg.setAttribute('viewBox', `0 0 ${W} ${Hh}`); svg.setAttribute('height', Hh); svg.innerHTML = out.join('');
  }
  const minute = k => { const m = 60+BAR*(k+1); return `${Math.floor(m/60)}:${String(m%60).padStart(2,'0')}`; };
  function show() {
    draw();
    const p = g.bars[i][3], a = g.average[i];
    $('wread').textContent = done ? '' : `${minute(i)}（开盘 ${BAR*(i+1)} 分钟）。昨天${g.fell ? g.days>1 ? `收跌，连跌 ${g.days} 天` : '收跌' : '收涨'}。现价 ${num(p)}，均价 ${num(a)}，买点 ${num(g.level)}，${p>=g.level ? '已经涨过' : '还差 '+(100*(g.level/p-1)).toFixed(1)+'%'}。`;
    $('wact').innerHTML = done ? '<button class="go" data-c="next">下一晚</button>' : '<button class="go" data-c="buy">买</button><button data-c="pass">今晚不买</button>';
    $('wplay').style.display = done ? 'none' : ''; $('wgo').textContent = timer ? '暂停' : i ? '继续' : '开始'; $('wgo').setAttribute('aria-pressed', !!timer); $('wstep').disabled = !!timer; $('wspeed').textContent = speed ? '慢一点' : '快一点';
    const L = S.log, bought = L.filter(z=>z.me!=null), mean = (A, k) => A.reduce((s, z)=>s+z[k], 0)/A.length, ruled = L.filter(z=>z.rule!=null);
    $('wtally').innerHTML = `<div>练了<b>${L.length} 晚</b></div><div>你买了<b>${bought.length} 次</b></div><div>赚钱<b>${bought.filter(z=>z.me>0).length} 次</b></div><div>平均每次<b>${bought.length ? pct(mean(bought, 'me')) : '—'}</b></div><div>同一批晚上，规则<b>${ruled.length ? `${ruled.length} 次 ${pct(mean(ruled, 'rule'))}` : '—'}</b></div>`;
  }
  const stop = () => { clearInterval(timer); timer = 0; };
  const step = () => { if (i>=g.bars.length-1) { stop(); decide(false); return; } i++; show(); };
  const play = () => { stop(); timer = setInterval(step, SPEED[speed]); show(); };
  function line(s, fell) { const t = D.table[fell ? 'fell' : 'rose'][s]; return `${t.n} 个晚上，${t.won}% 赚，平均 ${pct(t.mean/100, 2)}`; }
  function decide(buy) {
    stop(); const paid = buy ? g.bars[i][3] : null, rule = byRule(g), s = state(g, i), me = worth(g, paid), other = rule ? worth(g, rule.paid) : null;
    done = {at:i, paid, rule}; S.log.push({k:g.k, me, rule:other, s:buy ? s : null, f:g.fell, i}); S.log = S.log.slice(-400); keep();
    const say = [];
    if (buy) {
      say.push(`<h3>${minute(i)} 买，隔天开盘卖：${pct(me)}</h3>`);
      say.push(`<p><b>你买的位置：</b>昨天${g.fell ? '收跌' : '收涨'}，${NAMES[s]}。历史上同样的位置：${line(s, g.fell)}。</p>`);
      if (!g.fell) say.push(`<p><b>先看昨天。</b>${s==='deep' ? '昨天涨、今晚又急跌，是最差的一种，千万别接。' : '昨天收涨的晚上，怎么买平均都不太赚，可以直接去睡。'}</p>`);
      else if (s==='over') { const extra = rule ? paid/rule.paid-1 : 0, has = plus(g); say.push(`<p><b>买点对。</b>昨天跌，今晚自己涨过买点，说明买的人回来了。${extra>.005 ? `不过比刚涨过时贵了 ${(100*extra).toFixed(1)}%，早点动手更好。` : ''}${has.length ? `这晚还有加分项：${has.join('、')}。` : ''}</p>`); }
      else if (s==='deep') say.push('<p><b>这是接下跌的刀。</b>昨天收跌时，这样买平均也能赚一点，但亏的时候更狠：平均亏 5%，等涨过买点再买是 4%。</p>');
      else say.push(`<p><b>${s==='below' ? '买早了。</b>价格还在均价下方，这种位置比较弱。' : '比规则早。</b>在均价上方这样买，SOXL 上不差，换到别的 ETF 就不赚了。'}${rule && rule.i>i ? '后来真的涨过了买点，提前买会便宜一些，但当时没法知道。' : rule ? '前面涨过买点，又跌回来了。' : '今晚一直没涨过买点。这种晚上一开盘就买，平均亏 0.8%。等一等，就是为了躲开它。'}</p>`);
    } else say.push(`<h3>没有买</h3><p>${g.fell ? rule ? `今晚 ${minute(rule.i)} 涨过了买点，是该买的一晚。` : '昨天收跌，但 3:00 前一直没涨过买点。不买是对的。' : '昨天收涨，不买是对的。'}</p>`);
    say.push(`<p>同一晚的别的做法：${[rule ? `规则 ${minute(rule.i)} 买 ${pct(other)}` : '规则不买', `开盘就买 ${pct(worth(g, g.bars[0][0]))}`, `头两个小时的最低点买 ${pct(worth(g, Math.min(...g.bars.map(b=>b[2]))))}（事后才知道）`].join('，')}。这是 ${g.day.slice(0,4)} 年 ${+g.day.slice(5,7)} 月 ${+g.day.slice(8)} 日的 SOXL。</p>`);
    const groups = Object.keys(NAMES).map(k=>[k, S.log.filter(z=>z.s===k && z.f)]).concat([['rose', S.log.filter(z=>z.s && !z.f)]]).filter(z=>z[1].length>1);
    if (S.log.length>=10 && groups.length) say.push(`<p><b>你的习惯：</b>${groups.map(([k, A])=>`${k==='rose' ? '昨天收涨还买' : '收跌后，'+NAMES[k]} ${A.length} 次，平均 ${pct(A.reduce((a, z)=>a+z.me, 0)/A.length)}`).join('；')}。</p>`);
    $('wres').innerHTML = say.join(''); show();
  }
  function fresh() {
    stop(); let left = D.nights.map((_, k)=>k).filter(k=>!S.used.includes(k)); if (!left.length) { S.used = []; left = D.nights.map((_, k)=>k); }
    const k = left[Math.floor(Math.random()*left.length)]; S.used.push(k); keep(); g = {...open(D.nights[k]), k}; i = 0; done = null; $('wres').innerHTML = ''; show();
  }
  $('wact').onclick = e => { const c = e.target.closest('button')?.dataset.c; if (c==='next') { fresh(); play(); } else if (c) decide(c==='buy'); };
  $('wgo').onclick = () => { if (timer) { stop(); show(); } else play(); };
  $('wstep').onclick = step;
  $('wspeed').onclick = () => { speed = 1-speed; if (timer) play(); else show(); };
  document.addEventListener('visibilitychange', () => { if (document.hidden && timer) { stop(); show(); } });
  new IntersectionObserver(x => { if (!x[0].isIntersecting && timer) { stop(); show(); } }).observe($('wsvg'));
  let wait; new ResizeObserver(() => { clearTimeout(wait); wait = setTimeout(draw, 120); }).observe($('watching'));
  fresh();
  window.kantuWatching = {open, state, byRule, worth, plus, size:D.nights.length};      // for the tests
})();
