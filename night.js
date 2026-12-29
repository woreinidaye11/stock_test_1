/* 练一晚：真实的纳指期货五分钟线，涨跌都能做。行情在 night-data.js，由 tools/practice_data.py --night 生成 */
(() => {
  const N = window.KN, $ = id => document.getElementById(id);
  if (!N?.length || !$('night')) return;
  const SPLIT = 186, ALL = 264, FEE = 1, DOLLARS = 2, KEY = 'kantu-night', SPEED = [900, 350];        // FEE: points for each side
  const clock = zone => { const f = new Intl.DateTimeFormat('zh-CN', {timeZone:zone, hour:'2-digit', minute:'2-digit', hourCycle:'h23'}); return t => f.format(t*1000); };
  const home = clock('Australia/Adelaide'), york = clock('America/New_York'), day = new Intl.DateTimeFormat('zh-CN', {timeZone:'America/New_York', year:'numeric', month:'long', day:'numeric'});
  const sign = (x, d=1) => { const v = +x.toFixed(d); return (v>0?'+':v<0?'−':'')+Math.abs(v).toLocaleString('en-US', {minimumFractionDigits:d, maximumFractionDigits:d}); };
  const plain = x => x.toLocaleString('en-US', {minimumFractionDigits:2, maximumFractionDigits:2});
  /* prices come in quarter points: opening against the close before, close against the opening, both shadows */
  function bars(night) {
    const out = []; let last = night.p;
    for (let i = 0; i < night.b.length; i += 4) {
      const [a, b, c, d] = night.b.slice(i, i+4), o = last+a, k = o+b;
      out.push([o/4, (Math.max(o, k)+c)/4, (Math.min(o, k)-d)/4, k/4]); last = k;
    }
    return out;
  }
  let S = {used:[], nights:0, up:0, n:0, wins:0, sum:0, squares:0, gross:0}, g = null, timer = 0, speed = 0, part = 'night';
  try { const saved = JSON.parse(localStorage.getItem(KEY)); if (saved && Object.keys(S).every(k => k==='used' ? Array.isArray(saved.used) : Number.isFinite(saved[k]))) S = saved; } catch {}
  const keep = () => { try { localStorage.setItem(KEY, JSON.stringify(S)); } catch {} };

  /* ---- trading ---- */
  const begin = (k, which) => ({k, part:which, bars:bars(N[k]), i:which==='night' ? 17 : SPLIT-1, end:which==='night' ? SPLIT-1 : ALL-1, pos:0, paid:0, at:0, trades:[], low:0, over:false});
  const now = g => g.bars[g.i][3], open = g => g.pos*(now(g)-g.paid);
  function close(g) {
    if (!g.pos) return;
    const gross = open(g); g.trades.push({side:g.pos, from:g.at, to:g.i, paid:g.paid, price:now(g), gross, net:gross-2*FEE}); g.pos = 0;
  }
  function order(g, side) {
    if (g.over || side===g.pos) return;
    close(g);
    if (side) { g.pos = side; g.paid = now(g); g.at = g.i; }
  }
  function step(g) {
    if (g.over) return;
    g.i++;
    if (g.pos) g.low = Math.min(g.low, g.pos>0 ? g.bars[g.i][2]-g.paid : g.paid-g.bars[g.i][1]);
    if (g.i>=g.end) { close(g); g.over = true; }
  }
  const total = (g, what) => g.trades.reduce((a, t)=>a+t[what], 0);

  /* ---- drawing ---- */
  function draw() {
    const svg = $('knsvg'), W = Math.max(300, svg.clientWidth || 600), Hh = 320, count = W<520 ? 38 : 72, B = g.bars, to = g.i, from = Math.max(0, to-count+1), pad = 74, top = 14, low = Hh-14, step = (W-pad-6)/(count+1);
    let hi = -1/0, lo = 1/0; for (let i = from; i <= to; i++) { hi = Math.max(hi, B[i][1]); lo = Math.min(lo, B[i][2]); }
    if (g.pos) { hi = Math.max(hi, g.paid); lo = Math.min(lo, g.paid); }
    const room = Math.max(6, (hi-lo)*.06), x = i => 6+(i-from+.5)*step, y = p => top+(hi+room-p)/(hi-lo+2*room)*(low-top), w = Math.max(2, step*.62), out = [];
    for (let q = 0; q < 4; q++) { const p = lo+(hi-lo)*q/3; out.push(`<line x1="6" x2="${W-pad+4}" y1="${y(p)}" y2="${y(p)}" stroke="var(--line)"/><text x="${W-pad+8}" y="${y(p)+4}" fill="var(--soft)">${Math.round(p).toLocaleString('en-US')}</text>`); }
    const mean = i => { let a = 0; for (let j = i-19; j <= i; j++) a += B[j][3]; return a/20; }, line = []; for (let i = Math.max(from, 19); i <= to; i++) line.push((line.length?'L':'M')+x(i).toFixed(1)+' '+y(mean(i)).toFixed(1));
    if (line.length>1) out.push(`<path d="${line.join('')}" fill="none" stroke="var(--blue)" stroke-width="1.5"/>`);
    for (let i = from; i <= to; i++) { const [o, h, l, c] = B[i], color = c>=o ? 'var(--up)' : 'var(--dn)', a = y(Math.max(o, c)); out.push(`<g fill="${color}" stroke="${color}"><line x1="${x(i)}" x2="${x(i)}" y1="${y(h)}" y2="${y(l)}" stroke-width="1.2"/><rect x="${x(i)-w/2}" y="${a}" width="${w}" height="${Math.max(1.2, y(Math.min(o, c))-a)}" stroke="none"/></g>`); }
    const mark = (i, p, side, text) => { if (i<from) return; const color = side>0 ? 'var(--up)' : side<0 ? 'var(--dn)' : 'var(--ink)'; out.push(`<circle cx="${x(i)}" cy="${y(p)}" r="4.5" fill="${color}" stroke="var(--bg,var(--land))" stroke-width="2"/><text class="pin" x="${x(i)}" y="${side>0 ? Math.min(Hh-4, y(B[i][2])+17) : Math.max(12, y(B[i][1])-7)}" text-anchor="middle" font-weight="700" fill="${color}">${text}</text>`); };
    for (const t of g.trades) { mark(t.from, t.paid, t.side, t.side>0 ? '多' : '空'); mark(t.to, t.price, 0, '平'); }
    if (g.pos) { mark(g.at, g.paid, g.pos, g.pos>0 ? '多' : '空'); out.push(`<line x1="${x(Math.max(from, g.at))}" x2="${W-pad+4}" y1="${y(g.paid)}" y2="${y(g.paid)}" stroke="var(--mag)" stroke-width="1.6" stroke-dasharray="5 4"/>`); }
    svg.setAttribute('viewBox', `0 0 ${W} ${Hh}`); svg.setAttribute('height', Hh); svg.innerHTML = out.join('');
  }
  function show() {
    const t = N[g.k].t+300*(g.i+1), playing = !!timer, live = g.pos ? open(g) : 0, net = total(g, 'net');
    draw();
    $('knread').textContent = g.over ? '这一晚走完了。' : `阿德莱德 ${home(t)}，美东 ${york(t)}。现价 ${plain(now(g))}。`+(g.pos ? `手上是${g.pos>0 ? '多' : '空'}单，${sign(live)} 点，${sign(live*DOLLARS, 0)} 美元。` : '手上没有单。');
    for (const b of $('knact').children) { b.disabled = g.over || +b.dataset.c===g.pos; }
    $('kngo').textContent = g.over ? '再练一晚' : playing ? '暂停' : g.i===(g.part==='night' ? 17 : SPLIT-1) ? '开始' : '继续';
    $('kngo').setAttribute('aria-pressed', playing); $('knstep').disabled = playing || g.over; $('knspeed').textContent = speed ? '慢一点' : '快一点';
    for (const b of $('knpart').children) b.setAttribute('aria-pressed', b.dataset.v===g.part);
    $('kntally').innerHTML = `<div>做了<b>${g.trades.length} 笔</b></div><div>赚钱<b>${g.trades.filter(t=>t.net>0).length} 笔</b></div><div>行情上<b>${sign(total(g, 'gross'))} 点</b></div><div>成本<b>${2*FEE*g.trades.length} 点</b></div><div>合计<b>${sign(net*DOLLARS, 0)} 美元</b></div>`;
  }
  const stop = () => { clearInterval(timer); timer = 0; };
  function advance() { step(g); if (g.over) { stop(); finish(); } show(); }
  const play = () => { stop(); timer = setInterval(advance, SPEED[speed]); show(); };
  function verdict() {
    const mean = S.sum/S.n, sd = Math.sqrt(Math.max(1e-9, S.squares/S.n-mean*mean)), t = mean/sd*Math.sqrt(S.n);
    return S.n<30 ? '次数还太少，练到 100 笔再看。' : t>2 ? '这已经比运气好，值得继续练。' : t<-2 ? '这样做是稳定地亏，先别用真钱。' : '目前和抛硬币分不开。';
  }
  function finish() {
    const T = g.trades, net = total(g, 'net'), gross = total(g, 'gross'), first = g.part==='night' ? 0 : SPLIT, seen = g.bars.slice(first, g.end+1), wide = Math.max(...seen.map(b=>b[1]))-Math.min(...seen.map(b=>b[2]));
    S.nights++; S.up += net>0; S.n += T.length; S.wins += T.filter(t=>t.net>0).length; S.sum += net; S.gross += gross; S.squares += T.reduce((a, t)=>a+t.net*t.net, 0); keep();
    $('knend').hidden = false;
    $('knend').innerHTML = `<h3>这一晚：${T.length ? sign(net*DOLLARS, 0)+' 美元' : '没有动手，0 美元'}</h3>`+
      (T.length ? `<p>做了 ${T.length} 笔，赚 ${T.filter(t=>t.net>0).length} 笔。行情上 ${sign(gross)} 点，成本 ${2*FEE*T.length} 点，合计 ${sign(net)} 点，平均每笔 ${sign(net/T.length)} 点。手上最多浮亏过 ${Math.abs(g.low).toFixed(1)} 点，也就是 ${Math.round(Math.abs(g.low)*DOLLARS)} 美元。</p>` : '<p>上面 96 种做法里有 84 种，十年下来还不如不做。</p>')+
      `<p>这是${day.format(N[g.k].t*1000)}开始的${g.part==='night' ? '夜盘' : '那一场，只做美股时段'}，最高和最低差 ${Math.round(wide)} 点。</p>`+
      (S.n ? `<p>你一共练了 ${S.nights} 晚、${S.n} 笔，${Math.round(100*S.wins/S.n)}% 赚钱，平均每笔 ${sign(S.sum/S.n)} 点，${S.up} 晚赚钱。${verdict()}</p>` : '');
  }
  function fresh() {
    stop(); let left = N.map((_, i)=>i).filter(i=>!S.used.includes(i)); if (!left.length) { S.used = []; left = N.map((_, i)=>i); }
    const k = left[Math.floor(Math.random()*left.length)]; S.used.push(k); keep();
    g = begin(k, part); $('knend').hidden = true; show();
  }
  $('knact').onclick = e => { const b = e.target.closest('button'); if (b && !b.disabled) { order(g, +b.dataset.c); show(); } };
  $('kngo').onclick = () => { if (g.over) fresh(); else if (timer) { stop(); show(); } else play(); };
  $('knstep').onclick = advance;
  $('knspeed').onclick = () => { speed = 1-speed; if (timer) play(); else show(); };
  $('knnew').onclick = fresh;
  $('knpart').onclick = e => { const v = e.target.closest('button')?.dataset.v; if (v && v!==g.part) { part = v; fresh(); } };
  /* the keys only work while a night is running, so they do not get in the way of scrolling */
  addEventListener('keydown', e => {
    if (!timer || e.ctrlKey || e.metaKey || e.altKey || /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName)) return;
    const side = {ArrowUp:1, ArrowDown:-1, ' ':0}[e.key];
    if (side===undefined) return;
    e.preventDefault(); order(g, side); show();
  });
  document.addEventListener('visibilitychange', () => { if (document.hidden && timer) { stop(); show(); } });
  new IntersectionObserver(x => { if (!x[0].isIntersecting && timer) { stop(); show(); } }).observe($('knsvg'));
  let wait; new ResizeObserver(() => { clearTimeout(wait); wait = setTimeout(draw, 120); }).observe($('night'));
  fresh();
  window.kantuNight = {bars, begin, order, step, total, size:N.length};      // for the tests
})();
