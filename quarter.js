/* 短线形态的两个例子，和“练一个季度”。行情在 quarter-data.js，规则和 tools/bounce.py、tools/breakout.py 相同 */
(() => {
  const K = window.KQ, $ = id => document.getElementById(id);
  if (!K || !$('shapes')) return;
  const n = K.o.length, O = [], H = [], L = [], C = [], DAY = [], DAYS = 63, COST = .001, SHARE = {dip:.5, night:.25}, KEY = 'kantu-quarter';
  let last = 100, date = Date.parse(K.from+'T00:00:00Z');
  for (let i = 0; i < n; i++) {
    O.push(last*(1+K.o[i]/1e4)); H.push(last*(1+K.h[i]/1e4)); L.push(last*(1+K.l[i]/1e4)); C.push(last*(1+K.c[i]/1e4));
    date += K.gap[i]*864e5; DAY.push(new Date(date).toISOString().slice(0,10)); last = C[i];
  }
  const rsi = i => K.r[i]/10, over = i => K.a[i]==='1', num = (x, d=1) => x.toFixed(d), sign = (x, d=1) => { const v = +(100*x).toFixed(d); return (v>0?'+':v<0?'−':'')+Math.abs(v).toFixed(d)+'%'; }, size = x => Math.abs(100*x).toFixed(1)+'%';
  const cn = d => `${+d.slice(0,4)} 年 ${+d.slice(5,7)} 月 ${+d.slice(8)} 日`, el = (tag, html, cls) => { const x = document.createElement(tag); x.innerHTML = html; if (cls) x.className = cls; return x; };

  /* ---- the rule ---- */
  const falls = i => rsi(i)<5 && !over(i), lower = i => C[i]<C[i-1], half = i => (H[i]-L[i])/2;
  const right = (i, pos) => pos?.kind==='dip' ? (over(i) || pos.days>=10 ? 'sell' : 'hold') : falls(i) ? 'buy' : lower(i) ? 'order' : 'none';
  /* one session: what was decided after the close of day i happens on day i+1 */
  function play(g, choice) {
    const i = g.i, j = i+1, told = [];
    const sell = price => {
      const r = price/g.pos.paid-1-COST, share = SHARE[g.pos.kind];
      g.money *= 1+share*r; g.trades.push({kind:g.pos.kind, from:g.pos.at, to:j, paid:g.pos.paid, price, r, share}); told.push({sold:g.trades.at(-1)}); g.pos = null;
    };
    if (g.pos?.kind==='night') sell(O[j]);
    if (g.pos?.kind==='dip' && choice==='sell') sell(O[j]);
    if (!g.pos && choice==='buy') { g.pos = {kind:'dip', paid:O[j], at:j, days:0}; told.push({bought:O[j]}); }
    g.level = null;
    if (!g.pos && choice==='order') {
      g.level = O[j]+half(i);
      if (H[j]>=g.level) g.pos = {kind:'night', paid:g.level, at:j};
      told.push({level:g.level, hit:!!g.pos});
    }
    if (g.pos?.kind==='dip') g.pos.days++;
    g.i = j;
    return told;
  }
  const begin = s => ({s, i:s, money:1, pos:null, trades:[], level:null});
  const worth = g => g.pos ? g.money*(1+SHARE[g.pos.kind]*(C[g.i]/g.pos.paid-1)) : g.money;
  /* what is still held after the last day is sold at the next opening */
  const deepest = v => { let top = 0, low = 0; for (const x of v) { top = Math.max(top, x); low = Math.min(low, x/top-1); } return low; };
  const finish = g => { if (g.pos) play(g, 'sell'); return g; };
  const byRule = (s, days=DAYS) => { const g = begin(s); for (let k = 0; k < days; k++) play(g, right(g.i, g.pos)); return finish(g); };

  /* ---- the chart ---- */
  function draw(svg, from, to, o={}) {
    const W = Math.max(300, svg.clientWidth || 600), Hh = o.height || 300, left = 4, rightPad = o.pad ?? 62, top = 26, low = Hh-22, k = o.scale || 1, step = (W-left-rightPad)/(to-from+1+(o.room || 0));
    const mean = i => (C[i]+C[i-1]+C[i-2]+C[i-3]+C[i-4])/5; let hi = -1/0, lo = 1/0;
    for (let i = from; i <= to; i++) { hi = Math.max(hi, H[i]); lo = Math.min(lo, L[i]); }
    for (const m of o.lines || []) { hi = Math.max(hi, m.y); lo = Math.min(lo, m.y); }
    const space = (hi-lo)*.06 || 1, x = i => left+(i-from+.5)*step, y = p => top+(hi+space-p)/(hi-lo+2*space)*(low-top), w = Math.max(2, Math.min(18, step*.62)), out = [];
    for (let q = 0; q < 4; q++) { const p = lo+(hi-lo)*q/3; out.push(`<line x1="${left}" x2="${W-rightPad+4}" y1="${y(p)}" y2="${y(p)}" stroke="var(--line)"/>`+(o.lines?.length ? '' : `<text x="${W-rightPad+10}" y="${y(p)+4}" fill="var(--soft)">${num(p*k, p*k<1000?1:0)}</text>`)); }
    out.push(`<path d="${Array.from({length:to-from+1}, (_, q) => (q?'L':'M')+num(x(from+q))+' '+num(y(mean(from+q)))).join('')}" fill="none" stroke="var(--blue)" stroke-width="1.6"/>`);
    for (let i = from; i <= to; i++) {
      const color = C[i]>=O[i] ? 'var(--up)' : 'var(--dn)', a = y(Math.max(O[i], C[i])), b = y(Math.min(O[i], C[i]));
      out.push(`<g fill="${color}" stroke="${color}"><line x1="${x(i)}" x2="${x(i)}" y1="${y(H[i])}" y2="${y(L[i])}" stroke-width="1.4"/><rect x="${x(i)-w/2}" y="${a}" width="${w}" height="${Math.max(1.5, b-a)}" stroke="none"/></g>`);
    }
    for (const m of o.lines || []) out.push(`<line x1="${x(m.from)-step/2}" x2="${W-rightPad+4}" y1="${y(m.y)}" y2="${y(m.y)}" stroke="var(--mag)" stroke-width="1.8" stroke-dasharray="5 4"/><text x="${W-rightPad+8}" y="${y(m.y)+4}" fill="var(--mag)" font-weight="700">${m.text}</text>`);
    for (const m of o.ranges || []) { const at = x(m.i)-w/2-7; out.push(`<path d="M${at+5} ${y(H[m.i])}H${at}V${y(L[m.i])}H${at+5}" fill="none" stroke="var(--brown)" stroke-width="2"/><text class="pin" x="${at-5}" y="${(y(H[m.i])+y(L[m.i]))/2+4}" text-anchor="end" fill="var(--brown)" font-weight="700">${m.text}</text>`); }
    for (const m of o.marks || []) {
      const up = m.up, yy = m.y!=null ? y(m.y) : up ? y(L[m.i])+8 : y(H[m.i])-8, d = up ? 9 : -9, wide = 13*m.text.length, at = Math.max(left+wide/2, Math.min(W-wide/2-2, x(m.i)));
      out.push(m.y!=null ? `<circle cx="${x(m.i)}" cy="${yy}" r="5" fill="${m.color || 'var(--mag)'}" stroke="var(--bg,var(--land))" stroke-width="2"/>` : `<path d="M${x(m.i)} ${yy}l-5 ${d}h10z" fill="${m.color || 'var(--ink)'}"/>`);
      const ty = m.y!=null ? (up ? y(L[m.i])+20 : y(H[m.i])-9) : yy+(up ? 22 : -13);
      out.push(`<text class="pin" x="${m.y!=null ? at : Math.max(wide, x(m.i)+6)}" y="${Math.max(12, Math.min(Hh-6, ty))}" text-anchor="${m.y!=null ? 'middle' : 'end'}" font-weight="700" fill="${m.color || 'var(--ink)'}">${m.text}</text>`);
    }
    svg.setAttribute('viewBox', `0 0 ${W} ${Hh}`); svg.setAttribute('height', Hh); svg.innerHTML = out.join('');
  }

  /* ---- the two lessons ---- */
  const money = 38.77/C[DAY.indexOf('2026-12-24')], price = p => num(p*money, 2), find = d => DAY.indexOf(d);
  const LESSON = {
    dip: {name:'急跌反弹', good:'2026-11-05', bad:'2026-11-19', stat:'2010 年以来 210 次，70% 赚，平均 +2.6%，最差一次 −28%。一年只有十几次。',
      rules:[['1. 跌得急','半导体基金 SMH 连着跌，两日 RSI 收在 5 以下，还在 5 日线下面。QQQ 也一样看，买的是 TQQQ。'],['2. 第二天开盘买','不等它再便宜，也不看盘中。用一半的钱。'],['3. 收回 5 日线就卖','SMH 收在 5 日线上面，下一个开盘卖。最多拿 10 天。']]},
    night: {name:'突破单', good:'2026-12-23', bad:'2026-10-08', stat:'SOXL 2010 年以来 782 次，62% 赚，平均 +0.98%，最差一次 −19%。一年四五十次。',
      rules:[['1. 昨天收跌','收盘比前一天低。收涨的日子不做，那种平均只赚 0.3%。'],['2. 今天涨过触发价才买','触发价 = 今天开盘价 + 昨天波幅的一半。波幅就是最高减最低。没碰到就不买。'],['3. 只拿一晚','下一个开盘就卖，赚亏都卖。用四分之一的钱。']]}
  };
  let shape = 'dip', which = 'good';
  function lesson() {
    const A = LESSON[shape], i = find(A[which]), svg = $('shsvg'), many = svg.clientWidth<520 ? 13 : 19;
    let marks, lines = [], ranges = [], end, say;
    if (shape==='dip') {
      const g = begin(i); play(g, 'buy'); while (g.pos) play(g, right(g.i, g.pos));
      const t = g.trades[0]; end = Math.min(n-1, t.to+2);
      marks = [{i, up:true, text:`急跌 RSI ${num(rsi(i))}`, color:'var(--brown)'}, {i:t.from, y:t.paid, up:true, text:'买'}, {i:t.to, y:t.price, text:'卖'}];
      say = `<strong>${cn(DAY[i])}收盘</strong>，SMH 的两日 RSI 只有 ${num(rsi(i))}。第二天开盘 ${price(t.paid)} 买 SOXL，${cn(DAY[t.to]).slice(7)}开盘 ${price(t.price)} 卖，<strong>${sign(t.r)}</strong>。`+(which==='good' ? '急着卖的人卖完了，价格弹回来，5 日线一收回就走，不贪。' : `同样的急跌，这次买进后又往下砸。规则没有做错，大约三次里有一次是这样。只用一半的钱，账户是 ${sign(t.r*t.share)}。`);
    } else {
      const g = begin(i-1); play(g, 'order'); const lev = g.level, t = finish(g).trades[0]; end = Math.min(n-1, i+2);
      marks = [{i, y:lev, up:true, text:'买'}, {i:i+1, y:t.price, text:'卖'}]; lines = [{from:i-1, y:lev, text:'触发价'}]; ranges = [{i:i-1, text:'波幅 '+price(2*half(i-1))}];
      say = `<strong>前一天收跌</strong>，波幅 ${price(2*half(i-1))}，一半是 ${price(half(i-1))}。<strong>${cn(DAY[i])}</strong>开盘 ${price(O[i])}，触发价就是 ${price(lev)}。盘中碰到，买进。第二天开盘 ${price(t.price)} 卖，<strong>${sign(t.r)}</strong>。`+(which==='good' ? '前一天还在跌，今天能涨这么多，说明买的人回来了。' : '涨上去又没守住，隔天低开，照样卖。五次里大约有两次会亏，所以每次只用四分之一的钱。');
    }
    draw(svg, i-many+5, end, {marks, lines, ranges, scale:money, height:310});
    $('shsay').innerHTML = say; $('shstat').textContent = A.stat;
    $('shrule').innerHTML = A.rules.map(r=>`<div><h3>${r[0]}</h3><p>${r[1]}</p></div>`).join('');
    for (const b of document.querySelectorAll('#shape button')) b.setAttribute('aria-pressed', b.dataset.v===shape);
    for (const b of document.querySelectorAll('#which button')) b.setAttribute('aria-pressed', b.dataset.v===which);
  }
  $('shape').onclick = e => { const b = e.target.closest('button'); if (b) { shape = b.dataset.v; lesson(); } };
  $('which').onclick = e => { const b = e.target.closest('button'); if (b) { which = b.dataset.v; lesson(); } };

  /* ---- a quarter, day by day ---- */
  const NAME = {buy:'开盘买', order:'挂突破单', none:'不动', hold:'继续拿', sell:'开盘卖'}, KIND = {dip:'急跌反弹', night:'突破单'};
  const WRONG = {'buy':'急跌没有买','order':'收跌没有挂单','none':'没有形态却动手','hold':'拿的时候卖早了','sell':'该卖没有卖'};
  let S = {done:[]}, g = null, note = '', base = 1;
  try { const saved = JSON.parse(localStorage.getItem(KEY)); if (Array.isArray(saved?.done)) S = saved; } catch {}
  const keep = () => { try { localStorage.setItem(KEY, JSON.stringify(S)); } catch {} };
  const p1 = p => num(p*base);
  function reason(i, pos) {
    const change = C[i]/C[i-1]-1, what = right(i, pos), value = num(rsi(i));
    return {buy:`SMH 两日 RSI 只有 ${value}，低于 5，又在 5 日线下面，这是急跌。`, order:`SOXL 收跌 ${size(change)}，但 SMH 两日 RSI 是 ${value}，还不算急跌。等它明天自己涨上来。`,
      none:`SOXL ${change>0 ? '收涨 '+size(change) : '没有收跌'}，两种形态都没有。`, hold:`SMH 还没收回 5 日线，才拿了 ${pos?.days} 天。`, sell:over(i) ? 'SMH 收回 5 日线上面了。' : '已经拿满 10 天。'}[what];
  }
  const start = (s, moves=[]) => {
    g = begin(s); base = 100/C[s]; g.moves = []; g.curve = [1]; g.good = 0; g.judged = 0; g.miss = {}; note = '';
    for (const m of moves) decide(m, true);
    S.cur = {s, moves:g.moves}; keep(); show();
  };
  const fresh = () => { let s; do s = K.first+Math.floor(Math.random()*(n-K.first-DAYS-2)); while (S.done.slice(-20).some(x=>Math.abs(x.s-s)<30)); start(s); };
  function decide(code, again) {
    const skipped = code[0]==='~', choice = skipped ? code.slice(1) : code, i = g.i, pos = g.pos, best = right(i, pos), why = reason(i, pos), told = play(g, choice);
    g.moves.push(code); g.curve.push(worth(g));
    if (!skipped) { g.judged++; if (choice===best) g.good++; else g.miss[best] = (g.miss[best] || 0)+1; }
    const lines = [];
    if (!skipped) lines.push(choice===best ? `<strong>对。</strong>${why}` : `<strong>按规则该${NAME[best]}。</strong>${why}`);
    for (const t of told) {
      if (t.sold) lines.push(`${KIND[t.sold.kind]}：${p1(t.sold.paid)} 买，开盘 ${p1(t.sold.price)} 卖，<strong>${sign(t.sold.r)}</strong>，账户 ${sign(t.sold.r*t.sold.share, 2)}。`);
      if (t.bought) lines.push(`开盘 ${p1(t.bought)} 买进，收在 ${p1(C[g.i])}。`);
      if (t.level) lines.push(t.hit ? `开盘 ${p1(O[g.i])}，触发价 ${p1(t.level)}，最高 ${p1(H[g.i])}，碰到了，买进。明天开盘自动卖。` : `最高 ${p1(H[g.i])}，没碰到触发价 ${p1(t.level)}，这单作废，没有花钱。`);
    }
    note = lines.map(x=>`<p>${x}</p>`).join('');
    if (!again) { S.cur = {s:g.s, moves:g.moves}; if (g.i-g.s>=DAYS) end(); keep(); show(); }
  }
  /* moves on by itself until the rule wants something done */
  function jump() {
    let k = 0;
    while (g.i-g.s<DAYS && ['none','hold'].includes(right(g.i, g.pos))) { const before = g.i; decide('~'+right(g.i, g.pos), true); k++; if (g.i===before) break; }
    note = `<p>走过了 ${k} 天，这几天按规则都不用动手。</p>`+note;
    S.cur = {s:g.s, moves:g.moves}; if (g.i-g.s>=DAYS) end(); keep(); show();
  }
  function end() {
    if (g.over) return;
    const last = g.i, me = finish(g), rule = byRule(g.s); g.i = last; g.over = true;
    const one = {s:g.s, me:me.money-1, rule:rule.money-1, hold:C[last]/C[g.s]-1, good:g.good, judged:g.judged};
    g.fall = [deepest(g.curve), deepest(C.slice(g.s, last+1))];
    S.done.push(one); S.done = S.done.slice(-60); S.cur = null; g.last = one; g.rule = rule;
  }
  function show() {
    const i = g.i, day = i-g.s, svg = $('kqsvg'), count = svg.clientWidth<520 ? 30 : 46, pos = g.pos, busy = !g.over;
    const marks = g.trades.flatMap(t=>[{i:t.from, y:t.paid, up:true, text:'买'}, {i:t.to, y:t.price, text:'卖'}]).concat(pos ? [{i:pos.at, y:pos.paid, up:true, text:'买'}] : []).filter(m=>m.i>i-count && m.i<=i);
    draw(svg, i-count+1, i, {marks, scale:base, room:2, pad:44, height:300});
    $('kqread').textContent = g.over ? '63 天走完了。' : `第 ${day} / ${DAYS} 天收盘后。起点的 SOXL 算 100，蓝线是它的 5 日线。`;
    const facts = [['你的账户', num(100*worth(g))], ['SOXL 今天', sign(C[i]/C[i-1]-1)], ['今天波幅的一半', num(half(i)*base, 2)], ['SMH 两日 RSI', num(rsi(i))], ['SMH 收在', over(i) ? '5 日线上面' : '5 日线下面']];
    $('kqfacts').innerHTML = facts.map(f=>`<div><small>${f[0]}</small><b>${f[1]}</b></div>`).join('');
    const buttons = pos?.kind==='dip' ? ['hold','sell'] : ['buy','order','none'];
    $('kqact').innerHTML = busy ? buttons.map(b=>`<button data-c="${b}">${NAME[b]}</button>`).join('') : '<button class="go" data-c="new">再练一段</button>';
    for (const id of ['kqmore','kqfacts','kqres']) $(id).style.display = busy ? '' : 'none';
    $('kqres').innerHTML = note || `<p>${busy ? '看图和下面几个数，决定下一场怎么做。' : ''}</p>`;
    if (pos?.kind==='night' && busy) $('kqres').innerHTML += '<p>手上的突破单明天开盘自动卖掉。现在选的是再下一单。</p>';
    $('kqtally').innerHTML = `<div>判断对<b>${g.good} / ${g.judged}</b></div><div>买卖<b>${g.trades.length} 次</b></div><div>赚钱<b>${g.trades.filter(t=>t.r>0).length} 次</b></div>`;
    $('kqend').hidden = !g.over;
    if (g.over) {
      const x = g.last, T = g.trades, mean = T.length ? T.reduce((a, t)=>a+t.r, 0)/T.length : 0, daily = (1+x.me)**(1/DAYS)-1, R = g.rule.trades;
      const miss = Object.entries(g.miss).sort((a, b)=>b[1]-a[1]).map(([k, v])=>`${WRONG[k]} ${v} 次`).join('，'), all = S.done, avg = k => all.reduce((a, d)=>a+d[k], 0)/all.length;
      $('kqend').innerHTML = `<h3>这个季度：你 ${sign(x.me)}，按规则 ${sign(x.rule)}，一直拿 SOXL ${sign(x.hold)}</h3>`+
        `<p>途中从高点最多跌过：你 ${sign(g.fall[0])}，一直拿 ${sign(g.fall[1])}。这一段是 ${cn(DAY[g.s])}到 ${cn(DAY[i])}。</p><p>你买卖了 ${T.length} 次，赚 ${T.filter(t=>t.r>0).length} 次${T.length ? `，平均每次 ${sign(mean, 2)}` : ''}。摊到每个交易日是 ${sign(daily, 2)}。按规则是 ${R.length} 次，赚 ${R.filter(t=>t.r>0).length} 次。</p>`+
        (g.judged ? `<p>自己判断的 ${g.judged} 天里对了 ${g.good} 天。${miss ? '错在：'+miss+'。' : ''}</p>` : '')+
        (all.length>1 ? `<p>你一共练了 ${all.length} 段，平均每个季度 ${sign(avg('me'))}，按规则是 ${sign(avg('rule'))}。按规则做，${all.filter(d=>d.rule>0).length} 段赚钱，${all.filter(d=>d.rule<=0).length} 段不赚。</p>` : '<p>一段看不出好坏，多练几段再比。</p>');
    }
  }
  $('kqact').onclick = e => { const c = e.target.closest('button')?.dataset.c; if (!c) return; if (c==='new') fresh(); else decide(c); };
  $('kqhint').onclick = () => { $('kqres').innerHTML = `<p><strong>提示：该${NAME[right(g.i, g.pos)]}。</strong>${reason(g.i, g.pos)}</p>`; };
  $('kqjump').onclick = jump;
  $('kqnew').onclick = fresh;

  const all = () => { lesson(); if (g) show(); };
  const ok = S.cur && Number.isInteger(S.cur.s) && S.cur.s>=K.first && S.cur.s<n-DAYS-2 && Array.isArray(S.cur.moves) && S.cur.moves.length<DAYS && S.cur.moves.every(m=>typeof m==='string' && NAME[m.replace('~','')]);
  if (ok) start(S.cur.s, S.cur.moves); else fresh();
  lesson();
  let wait; new ResizeObserver(() => { clearTimeout(wait); wait = setTimeout(all, 120); }).observe($('shapes'));
  window.kantuQuarter = {byRule, begin, play, right, finish, days:DAY, first:K.first, size:n};       // for the tests
})();
