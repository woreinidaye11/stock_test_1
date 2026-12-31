'use strict';

const $ = id => document.getElementById(id);
const text = (id, value) => { $(id).textContent = value; };
const valid = Number.isFinite;
const fmt = v => valid(v) ? v.toFixed(2) : '—';
const signed = v => valid(v) ? (v > 0 ? '+' : '') + fmt(v) : '—';
const pct = v => valid(v) ? signed(v) + '%' : '—';
const direction = v => v > 0 ? 'up' : v < 0 ? 'down' : '';
const compact = n => n >= 1e8 ? fmt(n/1e8)+' 亿' : n >= 1e4 ? fmt(n/1e4)+' 万' : String(n);
const labels = {SOXL: '半导体每日 3 倍做多', SOXS: '半导体每日 3 倍做空'};
const sessions = {regular:'常规', post:'盘后', night:'隔夜', pre:'盘前', closed:'休市'};
const observationLabels = {next:'等待开盘', waiting:'尚未触及', hit:'已触及高点', both:'高低均触及',
  expired:'未触及，已到期', unknown:'等待有效行情'};
const levels = item => '高 '+fmt(item.high)+' · 低 '+fmt(item.low);
const etDay = new Intl.DateTimeFormat('zh-CN',{timeZone:'America/New_York',month:'numeric',day:'numeric'});
let phaseChoice = '', activePhase = 'regular';
// Yahoo only shows the latest overnight trade. Its samples have no volume, open, high or low.
const nightSample = d => !d.extra?.night && board?.selected===d.symbol && board.night?.detail || null;
const phaseData = (d, phase) => phase==='regular' ? d : d.extra?.[phase] || (phase==='night' ? nightSample(d) : null);
const activeData = d => phaseData(d, activePhase) || d;
const ny = 'America/New_York';
const clockFmt = (zone, seconds) => new Intl.DateTimeFormat('zh-CN', {
  timeZone: zone, hourCycle: 'h23', hour: '2-digit', minute: '2-digit', ...(seconds && {second:'2-digit'})
});
const et = clockFmt(ny, false), etSeconds = clockFmt(ny, true), local = clockFmt(undefined, true);
const localFull = new Intl.DateTimeFormat('zh-CN', {
  month:'numeric', day:'numeric', weekday:'short', hourCycle:'h23', hour:'2-digit', minute:'2-digit'
});
let board, selected = '', mode = 'day', timer, controller, offline = false;
let streaming = false, queued = false, pushTimer;
let span = 0;               // sessions in the daily chart, chosen by the owner
try {
  selected = localStorage.getItem('watch-symbol') || '';
  const saved = localStorage.getItem('watch-period');
  if (['day','1','5','15'].includes(saved)) mode = saved;
  const wide = localStorage.getItem('watch-span');
  if (['63','126','252','1260'].includes(wide)) span = Number(wide);
} catch {}
function remember(key, value) {
  try { localStorage.setItem(key, value); } catch {}
}

// Parts of the account for a dip and for a breakout, and the same while QQQ is under its 200-day average.
// The owner picks one in the sizing panel. Without a pick the sizes of the rules stay.
const SIZES = {calm:[.25,.25,.25,.25], weak:[.25,.25,.5,.5], 1:[.5,.25,.5,.25], cash:[.5,.5,.5,.5]};
let sizing = null;
try { const saved = localStorage.getItem('kantu-size'); if (SIZES[saved]) sizing = saved; } catch {}
function pickSize(plan) {
  sizing = SIZES[plan] ? plan : null;
  try { if (sizing) localStorage.setItem('kantu-size',sizing); else localStorage.removeItem('kantu-size'); } catch {}
}
function pickedSize() {
  const p = SIZES[sizing], idle = board?.dips?.idle, weak = idle && !idle.hold;
  return p ? {dip:p[weak ? 2 : 0], breakout:p[weak ? 3 : 1]} : null;
}
// TQQQ gets half of what the other breakouts get.
const breakPart = (row, part) => row?.half ? part/2 : part;
const dipDivisor = () => Math.round(1/(pickedSize()?.dip ?? 1/Number($('dipShare').value)));

function groupMinutes(bars, width) {
  if (width === 1) return bars.slice();
  const out = [];
  for (const [time, o, h, l, c, v, avg] of bars) {
    const bucket = Math.floor(time / (width*60)) * width*60;
    const last = out.at(-1);
    if (!last || last[0] !== bucket) out.push([bucket, o,h,l,c,v,avg]);
    else {
      last[2] = Math.max(last[2],h);
      last[3] = Math.min(last[3],l);
      last[4] = c;
      last[5] += v;
      last[6] = avg;
    }
  }
  return out;
}

// Only local numeric series and fixed labels are used in the SVG markup.
function spark(prices) {
  const lo = Math.min(...prices), span = Math.max(...prices)-lo;
  const pts = prices.map((v,i) => `${i*60/(prices.length-1)},${span ? 22-(v-lo)/span*20 : 12}`).join(' ');
  return `<svg viewBox="0 0 60 24" aria-hidden="true"><polyline points="${pts}" stroke="currentColor" fill="none" stroke-width="1.6" stroke-linejoin="round"/></svg>`;
}

// Sampled prices are joined by a line and placed by time. Pauses in the feed stay open.
function renderSamples(svg, w, h, d, q) {
  const pts = q.points, edge = w-61, bottom = h-34;
  const from = pts[0][0], span = Math.max(pts.at(-1)[0]-from, 600);
  const x = t => 6+(t-from)/span*(edge-12);
  const all = [...pts.map(p=>p[1]), q.ref];
  const lo = Math.min(...all), hi = Math.max(...all), room = Math.max(.01,(hi-lo)*.08);
  const y = p => 12+(hi+room-p)/(hi-lo+2*room)*(bottom-12);
  const color = q.change>=0 ? 'var(--up)' : 'var(--down)', level = y(q.price), base = y(q.ref);
  let body = '';
  for (let k=0; k<=4; k++) {
    const p = hi+room-k*(hi-lo+2*room)/4;
    body += `<path d="M0 ${y(p)}H${edge}" stroke="var(--line)"/>`;
    if (Math.abs(y(p)-level)>=18) body += `<text x="${w-2}" y="${y(p)+4}" fill="var(--soft)" text-anchor="end">${fmt(p)}</text>`;
  }
  const ticks = Math.max(2,Math.min(6,Math.floor(edge/98)));
  for (let k=0; k<ticks; k++) {
    const t = from+span*k/(ticks-1);
    body += `<text x="${Math.max(21,Math.min(edge-21,x(t)))}" y="${h-4}" fill="var(--soft)" text-anchor="middle">${et.format(t*1000)}</text>`;
  }
  body += `<path d="M0 ${base}H${edge}" stroke="var(--soft)" stroke-dasharray="2 5"/>
    <text x="4" y="${base+(base<30?14:-5)}" fill="var(--soft)">常规收盘 ${fmt(q.ref)}</text>`;
  let line = '';
  pts.forEach(([t,p],i) => { line += (i && t-pts[i-1][0]<=600 ? 'L' : 'M')+x(t)+' '+y(p); });
  body += `<path d="${line}" fill="none" stroke="${color}" stroke-width="1.8" stroke-linejoin="round"/>`;
  if (pts.length<40) for (const [t,p] of pts) body += `<circle cx="${x(t)}" cy="${y(p)}" r="2.4" fill="${color}"/>`;
  body += `<rect x="${edge}" y="${level-10}" width="61" height="20" rx="4" fill="${color}"/>
    <text x="${edge+30}" y="${level+4}" text-anchor="middle" fill="var(--card)" font-weight="bold">${fmt(q.price)}</text>
    <path id="hair" stroke="var(--soft)" stroke-dasharray="3 3" fill="none"/>`;
  svg.setAttribute('viewBox', `0 0 ${w} ${h}`);
  svg.setAttribute('aria-label', `${d.symbol} 隔夜采样价格走势，没有成交量`);
  svg.innerHTML = body;
  $('legend').innerHTML = `<b>采样 ${pts.length} 次</b>`;
  function read(i) {
    const [t,p] = pts[i ?? pts.length-1];
    text('readout', `${etSeconds.format(t*1000)} 美东　价 ${fmt(p)}　较常规收盘 ${pct(100*(p/q.ref-1))}　只有成交价，没有 K 线和成交量`);
    $('hair').setAttribute('d', i == null ? '' : `M${x(t)} 0V${bottom} M0 ${y(p)}H${edge}`);
  }
  read(null);
  svg.onpointermove = svg.onpointerdown = e => {
    const at = e.clientX-svg.getBoundingClientRect().left;
    read(pts.reduce((best,[t],i) => Math.abs(x(t)-at)<Math.abs(x(pts[best][0])-at) ? i : best, 0));
  };
  svg.onpointerleave = () => read(null);
}

// What the daily chart starts with: a year, or three months where a year of candles would not fit. chart.js draws it.
const daySpan = () => span || ($('plot').clientWidth<500 ? 63 : 252);

function renderList() {
  const list = $('list');
  const focus = list.contains(document.activeElement) ? document.activeElement.dataset.symbol : null;
  const scroll = list.scrollLeft;
  list.replaceChildren();
  let gain=0, loss=0, delayed=0;
  const phase = board.clock.phase, outside = !['regular','closed'].includes(phase);
  const current = [];
  text('priceLabel',outside ? sessions[phase]+' / 常规' : '常规价');
  for (const button of document.querySelectorAll('.usShortcuts button[data-symbol]')) {
    button.hidden = !board.quotes.some(q=>q.symbol===button.dataset.symbol);
    button.setAttribute('aria-pressed',button.dataset.symbol===selected);
  }
  for (const row of board.quotes) {
    const guess = phase==='night' && !row.outer && !row.error && !offline ? board.night?.estimate?.[row.symbol] : undefined;     // the source has no overnight trades of SOXL and SOXS
    const q = row.outer ? {...row,...row.outer,stale:row.outer.late} : valid(guess) ? {...row,price:row.price*(1+guess/100),change:guess} : row;
    const btn = document.createElement('button');
    btn.className = 'stock';
    btn.dataset.symbol = q.symbol;
    btn.setAttribute('aria-pressed', q.symbol === selected);
    const hint = q.error ? (q.price ? '缓存' : '异常') : valid(guess) ? '估算' : outside && !q.outer ? '常规价' : q.stale ? '滞后' :
      q.outer ? sessions[phase] :
      q.side==='short' ? (board.clock.open?'偏空暂估':'反弹失败') :
      q.signal ? (q.signal === 'look' ? '回踩符合' : '回踩待定') :
      q.symbol === 'SOXL' ? '3× 多' : q.symbol === 'SOXS' ? '3× 空' : '';
    if (q.error || q.stale || !valid(q.asOf) || (outside && !row.outer)) delayed++;
    else {
      current.push(q.asOf);
      if (q.change>0) gain++;
      if (q.change<0) loss++;
    }
    const sym = document.createElement('b');
    sym.textContent = q.symbol;
    if (hint) {
      const note = document.createElement('small');
      note.textContent = hint;
      if (q.error || q.stale || (outside && !q.outer)) note.className = 'warn';
      sym.append(note);
    }
    const sparkline = document.createElement('span');
    sparkline.className = direction(row.change);
    if (q.spark) sparkline.innerHTML = spark(q.spark);
    const value = document.createElement('span');
    value.textContent = (valid(guess) ? '≈ ' : '')+fmt(q.price);
    const change = document.createElement('span');
    change.textContent = pct(q.change);
    change.className = direction(q.change);
    btn.append(sym,sparkline,value,change);
    btn.title = q.error || (valid(guess) ? `行情源没有 ${q.symbol} 的隔夜价，这是按 ${board.night.estimate.by} 涨跌的 3 倍推算的，不是成交价` : '') || labels[q.symbol] || q.symbol;
    list.append(btn);
    if (q.symbol === focus) btn.focus({preventScroll:true});
  }
  list.scrollLeft = scroll;
  text('count', board.quotes.length);
  const caption = phase==='closed' ? '收盘' : sessions[phase];
  const stamp = current.length ? '最新 '+etSeconds.format(Math.max(...current)*1000)+' 美东' : '暂无新报价';
  text('usStatus',caption+'有效 '+current.length+'/'+board.quotes.length+' · '+stamp);
  $('usStatus').className = current.length ? '' : 'warn';
  text('breadth',current.length ? `${gain} 上涨　${loss} 下跌${delayed?'　'+delayed+' 待更新':''}` :
    caption+'暂无有效报价 · 暂停涨跌统计');
}

function renderSessions(d) {
  const current = board.clock.phase, panel = $('sessions');
  const auto = board.quotes.find(q=>q.symbol===d.symbol)?.outer?.phase;
  const wanted = phaseChoice || auto;
  activePhase = phaseData(d, wanted) ? wanted : 'regular';
  if (activePhase !== 'regular' && mode === 'day') mode = '5';
  panel.replaceChildren();
  for (const phase of ['regular','post','night','pre']) {
    const value = phaseData(d, phase);
    const btn = document.createElement('button');
    btn.dataset.phase = phase;
    btn.disabled = !value;
    btn.setAttribute('aria-pressed', phase===activePhase);
    const label = document.createElement('span'), time = document.createElement('small');
    const price = document.createElement('b'), change = document.createElement('span');
    label.textContent = sessions[phase];
    time.textContent = value ? etDay.format(value.asOf*1000)+' '+et.format(value.asOf*1000) : '无数据';
    price.textContent = fmt(value?.price);
    change.textContent = pct(value?.change);
    change.className = direction(value?.change);
    btn.append(label,time,price,change);
    panel.append(btn);
  }
  const q = activeData(d), notes = [];
  if (q.points) {
    const [high, low] = d.regularRange || [], line = d.daily.at(-1)?.[7];
    const place = q.price>high ? '，高于前一常规盘高点' : q.price<low ? '，低于前一常规盘低点' : valid(high) ? '，在前一常规盘高低点之间' : '';
    notes.push(`${q.source} 最新成交价，定时采样。隔夜采样区间 ${fmt(q.low)}–${fmt(q.high)}，较常规收盘 ${fmt(q.ref)} 变动 ${pct(q.change)}${place}${
      valid(line) ? `，较常规 EMA21 ${pct(100*(q.price/line-1))}` : ''}。`);
    if (current==='night' && q.late) notes.push('两分钟内没有新成交。');
  } else if (q !== d) {
    const level = q.price>q.refHigh?'高于前一常规盘高点':q.price<q.refLow?'低于前一常规盘低点':'在前一常规盘高低点之间';
    const gap = q.ema ? `，较常规 EMA21 ${pct(100*(q.price/q.ema-1))}` : '';
    notes.push(`${q.source}${q.source==='Alpaca BOATS'?'（至少延迟 15 分钟）':''} · ${sessions[activePhase]}区间 ${fmt(q.low)}–${fmt(q.high)}，较常规收盘 ${fmt(q.ref)} 变动 ${pct(q.change)}，${level}${gap}。`);
    if (q.missing) notes.push(`缺 ${q.missing} 根分钟线。`);
    if (activePhase===current && board.now-q.asOf>120) notes.push('本时段报价滞后。');
  }
  if (!phaseData(d,'night')) notes.push(current!=='night' ? '隔夜报价在美东 20:00–04:00 更新。' :
    ({paused:'隔夜报价源限流，十分钟后自动重试。', failed:'隔夜报价读取失败，一分钟后重试。', waiting:'正在读取隔夜报价…'})[board.night?.state] ||
    '行情源没有这只的隔夜成交价。'+(valid(board.night?.estimate?.[d.symbol]) ? `按 ${board.night.estimate.by} 涨跌的 3 倍推算，现在约 ${fmt(d.price*(1+board.night.estimate[d.symbol]/100))}（${pct(board.night.estimate[d.symbol])}），不是成交价，下单看 IBKR 的报价。` : labels[d.symbol] ? '等 SOXX 有新成交后按它推算。' : ''));
  if (d.extraError) notes.push(d.extraError);
  $('sessionNote').hidden = !notes.length;
  text('sessionNote',notes.join(' '));
}

// Everything that has a price tonight, for the reader of a stock that has none. LABU is left out while the owner pauses it.
function signals() {
  const found = [], s = board?.dips?.short;
  for (const r of board?.breakout?.rows || []) if (r.step && r.fund!=='LABU')
    found.push(r.state==='hit' ? `${r.fund} 突破已触发` : `${r.fund} 突破 ${valid(r.level) ? fmt(r.level) : '开盘价加 '+fmt(r.step)}`);
  for (const r of board?.large || []) if (r.action==='buy') found.push(`${r.symbol} 急跌，按规则要买`);
  for (const r of board?.dips?.rows || []) if (r.action==='buy') found.push(`${r.fund} 急跌，下一个开盘买`);
    else if (r.action==='wait' && valid(r.buyAt)) found.push(`${r.fund} 抄底，等 ${r.index} 收在 ${fmt(r.buyAt)} 或更低`);
  if (s?.action==='buy') found.push('SQQQ 做空，下一个开盘买');
  else if (s?.action==='wait' && valid(s.buyAt)) found.push(`SQQQ 做空，等 QQQ 收在 ${fmt(s.buyAt)} 或更高`);
  return found;
}
// What to do with a stock in this state, long and short. The odds are those of ten years of tech stocks, docs/scan.md.
function verdict(d) {
  const s = d.scan, p = d.check, idle = board?.dips?.idle, weak = idle && !idle.hold;
  if (!s || !p) return null;
  const up = s.fifty>0 && s.long>0 && p.g[2]>=30, down = s.fifty<0 && s.long<0 && p.g[2]<=-30, hot = up && p.ago===0 && p.g[0]>=25;
  const l = board?.large?.find(r=>r.symbol===d.symbol);         // one of the twenty most traded: the rule of the dip counts for it
  const own = l && {buy:['按规则要买。',`昨天收盘跌够了，开盘买，每只 25%。收盘高过 ${fmt(l.sellAbove)}，再下一个开盘卖。大公司急跌 1,416 次，65% 赚钱，平均 +1.0%。`],
    hold:['买过的继续拿。',`第 ${l.held} 天。收盘高过 ${fmt(l.sellAbove)}，再下一个开盘卖。`], sell:['买过的开盘卖。','急跌已经弹回来了。'],
    wait:d.price<=l.buyAt ? ['盘中到价了。',`收盘还在 ${fmt(l.buyAt)} 或更低，下一个开盘就买，用 25%。`] : ['等便宜再买。',`收盘跌到 ${fmt(l.buyAt)} 或更低，下一个开盘买，还差 ${(100*(1-l.buyAt/d.price)).toFixed(1)}%。这样的大公司急跌 1,416 次，65% 赚钱，平均 +1.0%。`]}[l.action];
  const long = own || (s.pick==='dip' ? ['跌到价了。',weak ? '但 QQQ 在 200 日均线下方，先看，钱留给 SOXL 和 TQQQ。' : '收盘确认后，下一个开盘买，每只最多一成，跌 20% 就卖。66% 赚钱，平均 +1.06%。'] :
    s.pick==='near' ? ['不追，等便宜。',`收盘跌到 ${fmt(s.buyAt)} 或更低，才是急跌买点，还差 ${Math.abs(s.fall).toFixed(1)}%。`] :
    up ? ['没有买点。','强势，但平时波动太小，或跌到买点时已经破了均线。'] : ['不买。','不是强势股，这里测不出优势。']);
  const short = s.pick==='pop' ? ['只看。','弱势股反抽后做空，66% 赚钱，但按天平均只有 +0.18%，最差一笔亏 87%。'] :
    hot ? ['不做。','一个月涨 25% 以上又在新高的，做空 5 天 2,244 次，赚亏各半，平均 −0.54%，最差一笔亏 115%。'] :
    ['不做。',`${up?'强势股':down?'弱势股':'这类股票'}做空 5 天，平均 ${up?'−0.56%':down?'−0.57%':'−0.50%'}。`];
  return {long, short, pill:l ? {buy:'要买',hold:'拿着',sell:'要卖',wait:d.price<=l.buyAt ? '盘中到价' : '等便宜'}[l.action] : s.pick==='dip' ? '跌到价' : s.pick==='pop' ? '只看' : hot ? '不追也不空' : s.pick==='near' ? '等便宜' : '不动'};
}
function analysis(d, provisional) {
  const p = d.check, b = d.daily.at(-1);
  const flag = !p ? '日线不足' : d.side==='short' ? '偏空 · 反弹失败' :
    d.signal === 'look' ? '偏多 · 回踩回升' : d.signal === 'soon' ? '反弹待确认' : '未满足';
  const view = labels[d.symbol] || board.behind ? null : verdict(d);
  text('signal', (provisional ? '暂估 · ' : '') + (view ? view.pill : flag));
  $('signal').className = 'pill' + (view ? d.scan.pick==='dip' ? ' match' : '' : d.side || d.signal ? ' match' : '');
  const live = view && d.scan.pick!=='dip' ? signals() : [];
  $('verdict').replaceChildren(...(view ? [['做多',view.long],['做空',view.short],...(live.length ? [['信号',['现在有信号的：',live.join('；')+'。']]] : [])] : []).map(([side,[head,why]]) => {
    const row = document.createElement('div'), name = document.createElement('b'), say = document.createElement('span'), strong = document.createElement('strong');
    name.textContent = side;
    strong.textContent = head;
    say.append(strong,why);
    row.append(name,say);
    return row;
  }));
  text('lukState',`原来的回踩条件 · ${flag}`+(p ? `（5 项过 ${[p.strong,p.trend,p.touch,p.rebound,p.liquid].filter(Boolean).length} 项）` : ''));
  const m = d.levels;
  text('bearCheck',valid(m?.ema9) ? `偏空 · ${m.bearTrend?'空头排列':'未呈空头排列'}，EMA9 ${fmt(m.ema9)}，距低点 ${m.troughAge} 天，1 / 3 / 6 月最低涨幅 ${pct(m.worst)}。` : '');
  $('longTerm').hidden = !valid(d.ma200) || !!board.behind || !!labels[d.symbol];
  if (valid(d.ma200)) text('longTerm',`长线参考 · ${provisional?'盘中暂估，':'收盘'}${d.price>=d.ma200?'高于':'低于'} 200 日均线 ${fmt(d.ma200)}（${pct(100*(d.price/d.ma200-1))}）。`);
  const checks = $('checks');
  checks.replaceChildren();
  if (p) {
    const items = [
      ['强度', p.strong, `1 / 3 / 6 月　${p.g.map(pct).join(' · ')}`],
      ['均线', p.trend, p.trend ? 'EMA10 > EMA21 > EMA50' : '10 / 21 / 50 日均线未呈多头排列'],
      ['回踩', p.touch, `距高点 ${p.ago} 天，最低 ${fmt(b[3])}，21 日线 ${fmt(b[7])}`],
      ['回升', p.rebound, `较 21 日线 ${pct(p.gap)}，${d.price>b[1]?'高于':'未高于'}开盘价`],
      ['量价', p.liquid, `日均振幅 ${fmt(p.adr)}%，成交额 ${compact(p.turnover)}`],
    ];
    for (const [title, ok, message] of items) {
      const el = document.createElement('div'), label = document.createElement('b'), note = document.createElement('span');
      label.className = ok ? 'up' : '';
      label.textContent = (ok?'✓　':'–　') + title;
      note.textContent = message;
      el.append(label,note);
      checks.append(el);
    }
  } else checks.textContent = '至少需要 131 根日线才能套用练习中的回踩规则。';
  text('rule','1、3、6 个月涨幅任一达到 30%，EMA10 > EMA21 > EMA50。距近 21 个交易日最高收盘价 3 至 10 天，最低价不高于 EMA21 的 100.5%，现价高于 EMA21 及开盘价。另需股价至少 5 美元，近 20 日日均振幅至少 5%、日均成交额至少 5000 万美元。');
  d = activeData(d);
  text('minuteTitle',sessions[activePhase]+'分钟走势');
  const gap = d.vwap && d.minutes ? 100*(d.minutes.at(-1)[4]/d.vwap-1) : null;
  const stats = [['近 5 分钟',pct(d.m5),d.m5], ['近 30 分钟',pct(d.m30),d.m30],
    ['RSI (14)',d.rsi?.toFixed(1) ?? '—',null], ['相对 VWAP',pct(gap),gap]];
  $('stats').innerHTML = stats.map(([label,value,v]) => `<div><small>${label}</small><b class="${direction(v)}">${value}</b></div>`).join('');
  text('minuteStamp', d.points ? etSeconds.format(d.asOf*1000)+' 美东 · 采样价' : et.format(d.minutes.at(-1)[0]*1000)+' 美东 · 1 分钟线');
  const trend = d.m5 == null || d.m30 == null ? '分钟数据还不足以比较两个周期' :
    d.m5>0 && d.m30>0 ? '两个周期均上涨' : d.m5<0 && d.m30<0 ? '两个周期均下跌' :
    d.m5*d.m30<0 ? '近 5 分钟与 30 分钟方向相反' : '有一个周期持平';
  text('momentum', trend+'。'+(d.points ? '隔夜只有成交价，没有成交量，不计算 RSI、VWAP 和分钟反转。' :
    d.vwap ? `按分钟线估算的时段 VWAP 为 ${fmt(d.vwap)}。` : '行情源未提供有效成交量，无法计算 VWAP。'));
}

function renderDetail() {
  const d = board.detail, q = board.quotes.find(row => row.symbol === board.selected);
  $('detail').hidden = !d;
  $('empty').hidden = !!d;
  if (!d) {
    $('empty').querySelector('h2').textContent = selected;
    $('empty').querySelector('p').textContent = q.error || '正在拉取日线和分钟线…';
    return;
  }
  text('symbol', d.symbol);
  text('name', labels[d.symbol] || d.name);
  const latest = q.outer || d;
  const ref = q.outer ? d.price : d.prev;
  text('price',fmt(latest.price));
  text('change', valid(latest.change) ? `${signed(latest.price-ref)} (${pct(latest.change)})` : '—');
  $('change').className = direction(latest.change);
  $('fund').hidden = !labels[d.symbol];
  const stock = board.behind;
  $('behind').hidden = !stock || !!labels[d.symbol];
  if (stock) {
    const names = {strong:'强度',trend:'均线',liquid:'量价',touch:'回踩位置',rebound:'回升'};
    const reset = '这只 ETF 每天重置，不要长期拿。';
    text('behind', !stock.failed ? (stock.symbol ? `它跟踪 ${stock.symbol}，买卖看正股。` : '')+reset : stock.failed.length ?
      `按「回踩」的条件，${stock.day.slice(5).replace('-','/')} 收盘后 ${stock.symbol} 没有买入信号（没过：${stock.failed.map(k=>names[k]).join('、')}）。${reset}` :
      `按 ${stock.day.slice(5).replace('-','/')} 日线，${stock.symbol} 符合回踩条件。${reset}`);
    $('behind').className = stock.failed?.length ? 'warn' : '';
  }
  $('tv').href = 'https://www.tradingview.com/chart/?symbol=' + encodeURIComponent(d.symbol.replace('-','.'));
  const open = board.clock.open && board.clock.day === d.day;
  const quoteTime = etSeconds.format(latest.asOf*1000);
  const day = q.outer ? etDay.format(latest.asOf*1000) : d.day;
  const period = q.outer ? sessions[q.outer.phase]+' · 较常规收盘' : open ? '常规盘' : '收盘回看';
  const late = q.error || (q.outer ? q.outer.late : q.stale);
  text('stamp',day+' '+quoteTime+' 美东 · '+period+(late?' · 滞后':''));
  $('stamp').className = late ? 'warn' : '';
  const notes = [];
  if (q.error) notes.push(`${q.error}，显示本机缓存。`);
  if (q.stale) notes.push('常规报价滞后，以下分析仅对应标注时间。');
  if (d.asOf-d.minutes.at(-1)[0] > 120) notes.push('分钟线落后于最新报价，请查看分钟走势时间。');
  if (d.missing) notes.push(`行情源缺少 ${d.missing} 根分钟线，走势仅使用已返回的数据。`);
  $('caution').hidden = !notes.length;
  text('caution',notes.join(' '));
  renderSessions(d);
  document.querySelectorAll('[data-mode]').forEach(b => b.setAttribute('aria-pressed',b.dataset.mode === mode));
  $('spans').hidden = mode!=='day';
  document.querySelectorAll('[data-span]').forEach(b => b.setAttribute('aria-pressed',Number(b.dataset.span) === daySpan()));
  analysis(d, open || q.stale || !!q.error || d.asOf<board.clock.close);
  renderTurns();
  renderChart();
}

function renderTurns() {
  const data = activeData(board.detail);
  const labels = {long:'向上',short:'向下'};
  text('turnSession',sessions[activePhase]+' · 美东');
  const grid = $('turnGrid');
  grid.replaceChildren();
  for (const width of [1,5]) {
    const r = data.entries?.[width];
    const item = document.createElement('button');
    item.dataset.period = width;
    item.setAttribute('aria-pressed', mode===String(width));
    const heading = document.createElement('strong'), tag = document.createElement('b');
    const detail = document.createElement('span'), anchors = document.createElement('small');
    heading.textContent = width+' 分钟'+(r ? ' · '+et.format(r.end*1000) : '');
    const reason = data.points ? '不判断' : {warmup:'等待满 30 分钟', gap:'分钟线有缺口', volume:'成交量不完整'}[r?.reason];
    tag.textContent = reason || (r?.side ? labels[r.side]+'反转确认' : r?.turn ? labels[r.turn]+'反转待确认' : '未见反转');
    tag.className = r?.side==='long'?'up':r?.side==='short'?'down':'';
    if (r?.low) {
      detail.textContent = '量比 '+fmt(r.ratio)+'× · 收盘 '+fmt(r.price)+(r.side ? ' · 止损参考 '+fmt(r.stop) : '');
      anchors.textContent = '低锚 '+fmt(r.low.value)+' ('+et.format(r.low.start*1000)+')　高锚 '+fmt(r.high.value)+' ('+et.format(r.high.start*1000)+')';
    } else {
      detail.textContent = data.points ? '隔夜只有采样价格' : r?.turn ? '价格'+labels[r.turn]+'反转，缺少量能验证' : '数据不足，暂停确认';
      anchors.textContent = '需要连续且有成交量的分钟线';
    }
    item.append(heading,tag,detail,anchors);
    grid.append(item);
  }
  turnStatus(Date.now()/1000);
}

function turnStatus(now) {
  const data = activeData(board.detail);
  const q = board.quotes.find(q=>q.symbol===board.selected);
  const active = board.clock.phase===activePhase && now<board.clock.boundary;
  const stale = q?.error || now-data.asOf>120 || now<data.asOf ||
    (activePhase==='regular' ? q?.stale : board.detail.extraError);
  text('turnState',offline?'断线 · 缓存':data.points?'没有成交量':!active?'历史时段':stale?'报价滞后 · 仅回看':'已收线 · 仅供观察');
  $('turnState').className = 'pill'+(active && !stale && !offline && !data.points?' match':'');
}
$('turnGrid').onclick = e => {
  const period = e.target.closest('[data-period]')?.dataset.period;
  if (period) document.querySelector('[data-mode="'+period+'"]').click();
};

// Descriptive intraday readings are separate from the daily signal replay.
function regularPulse(d, clock, now, error) {
  if (error) return ['暂停更新', '行情读取异常，缓存价格不产生动量信号。'];
  if (!clock.open || now>=clock.close)
    return ['等待常规盘', '盘前、盘后和隔夜仅作参考。常规盘使用 5 分钟、30 分钟涨跌和估算 VWAP 判断方向。'];
  const bars = d.minutes.slice(-31);
  const latest = bars.at(-1)?.[0];
  if (d.day!==clock.day || !valid(latest) || now-d.asOf>120 || now-latest>120 || d.asOf>now+120)
    return ['报价滞后', '常规报价或分钟线超过两分钟未更新，暂不显示方向。'];
  if (bars.length<31 || latest-bars[0][0]!==1800 || !valid(d.m5) || !valid(d.m30) || !valid(d.vwap))
    return ['等待数据', '需要连续 31 根常规盘分钟线和有效成交量。'];
  const above = d.price>d.vwap, below = d.price<d.vwap;
  const rising = d.m5>0 && d.m30>0 && above;
  const falling = d.m5<0 && d.m30<0 && below;
  const tag = rising ? '动量向上' : falling ? '动量向下' : '方向未一致';
  const note = `${d.symbol} · 5 分钟 ${pct(d.m5)}，30 分钟 ${pct(d.m30)}，现价${above?'高于':below?'低于':'等于'}估算 VWAP ${fmt(d.vwap)}。美东 ${et.format(latest*1000)}`;
  return [tag, note, rising?'up':falling?'down':''];
}

const adelaideMinutes = clockFmt('Australia/Adelaide', false);
const adelaideTime = stamp => adelaideMinutes.format(stamp*1000);
let trendDrawn = '';
function riskNotice(source, symbol, day) {
  const row = board?.guards?.[[source,symbol,'long',''].join('|')];
  if (!row || row.day!==day) return '等待当日日线风险核对';
  return row.why.join('、');
}

function renderTrend() {
  const t = board?.trend, now = Date.now()/1000;
  $('trend').hidden = !t;
  if (!t) return;
  const input = $('dipBudget'), money = input.validity.valid && input.valueAsNumber>0 ? input.valueAsNumber : 0;
  const quote = board.quotes.find(q=>q.symbol==='QQQ'), price = board.clock.open && quote && !quote.error && !quote.stale ? quote.price : null;
  const awake = t.checks.filter(c=>!c.quiet), first = awake[0], next = awake.find(c=>c.time===t.next);
  const s = t.signal, given = s && awake.find(c=>c.time===s.time);
  const busy = t.busy?.double ? 'SOXL 翻倍单在进行' : t.busy?.round ? '本轮计划有持仓或没核对的单' : t.busy?.funds?.length ? `急跌反弹手上有 ${t.busy.funds.join('、')}` : '';
  const home = adelaideTime(now), muted = home>='03:00' && home<'07:00';
  const state = offline || Math.abs(now-board.now)>90 ? 'old' :
    busy && ['waiting','loading','watching','signal'].includes(t.state) ? 'busy' :
    t.state==='signal' && (muted || now>=t.late || !given) ? 'late' :
    t.state==='signal' && now-s.asOf>120 ? 'stale' : t.state;
  const guard = state==='signal' && riskNotice('trend',s.fund,t.day);
  const key = JSON.stringify([{...t,now:0}, money, price, state, guard, next && now>=next.time]);
  if (key===trendDrawn) return;
  trendDrawn = key;
  const when = stamp => `美东 ${et.format(stamp*1000)}（阿德莱德 ${adelaideTime(stamp)}）`;
  const dollars = x => x.toLocaleString('en-US',{style:'currency',currency:'USD',maximumFractionDigits:0});
  const account = s && valid(s.net) ? `按规则估算账户 ${pct(100*s.part*s.net)}。` : '';
  const exit = t.sell.map(adelaideTime).join('–');
  const missing = awake.filter(c=>c.side===null).length;
  text('trendDay', `美东 ${t.day.slice(5).replace('-','/')}`+(t.state==='short' ? ' · 半日市' : ` · 最多 ${awake.length} 次`));
  text('trendSchedule', (t.state==='short' ? '' : `阿德莱德 ${awake.map(c=>adelaideTime(c.time)).join('、')} 检查。`)+
    '03:00–07:00 静音，跳过新入场，已有记录继续跟踪。');
  $('trendExitWarning').hidden = !t.quietExit || t.state==='short';
  text('trendExitWarning', `退出时段 ${exit}（阿德莱德）在睡眠时间内。看板不会提醒或自动平仓，无法处理退出时请跳过。`);
  text('trendState', {old:'等待更新', busy:'已有计划', short:'今天不做', waiting:'等待开盘', loading:'读取中', watching:'等信号',
    signal:s?.fund+' 触发', stale:'报价待核对', late:'入场已结束', stopped:'触及止损', closed:'跟踪结束', none:missing?'部分缺行情':'未触发'}[state]);
  $('trendState').className = 'pill'+(state==='signal' ? ' up' : ['old','busy','stale','late','stopped'].includes(state) ? ' warn' : '');
  const lead = {
    old:() => '页面没有更新，请先核对行情。',
    short:() => '今天提前收盘，跳过早盘顺势。',
    busy:() => busy+'，暂停新入场。',
    waiting:() => `下次检查是${localFull.format(first.time*1000)}（设备时间），美东 ${et.format(first.time*1000)}。`,
    loading:() => '正在读取 QQQ 过去 14 个完整交易日的走势。',
    watching:() => (valid(price) ? `QQQ 现在 ${fmt(price)}。` : '')+(!next || next.time<=now ? '等待判断时点的完整收线。' :
      `下次检查在${when(next.time)}。收在 ${fmt(next.upper)} 和均价上方观察 TQQQ，收在 ${fmt(next.lower)} 和均价下方观察 SQQQ。`),
    signal:() => `${when(s.time)} QQQ 收在 ${fmt(given.price)}，${s.side>0 ? '高于上限 '+fmt(given.upper) : '低于下限 '+fmt(given.lower)}，当天均价 ${fmt(given.average)}。入场观察到阿德莱德 ${adelaideTime(t.late)} 前。`,
    stale:() => `${s.fund} 的行情未更新，暂停入场提示。请在 IBKR 核对持仓和止损。`,
    late:() => `${when(s.time)} 出现过 ${s.fund} 信号，已过入场窗口。已有持仓的止损参考 ${fmt(s.stop)}，退出时段为阿德莱德 ${exit}。`,
    stopped:() => `${s.fund} 在${when(s.at)}触及止损价。${account}请在 IBKR 核对实际成交。`,
    closed:() => `${s.fund} 按收盘价估算 ${pct(100*s.net)}。${account}`,
    none:() => `已完成 ${awake.length-missing} 次有效判断，未触发入场。`+(missing ? `另有 ${missing} 次缺行情。` : '')
  };
  text('trendLead', lead[state]()+(t.warning ? ` 行情读取有问题（${t.warning}），正在重试。` : ''));
  if (guard) {
    text('trendState','仅观察');
    $('trendState').className='pill warn';
    text('trendLead',`${s.fund} ${guard}。保留原模型记录。已有持仓核对止损参考 ${fmt(s.stop)} 及退出时间 ${exit}。`);
  }
  $('trendOrder').hidden = state!=='signal' || !!guard;
  if (state==='signal') {
    const shares = money && valid(s.price) ? Math.floor(money*s.part/s.price) : 0;
    text('trendFund', `${s.fund} ${fmt(s.price)}`);
    text('trendPart', Math.round(100*s.part)+'%'+(shares ? ` · ${dollars(money*s.part)}，约 ${shares} 股` : ''));
    text('trendStop', `${fmt(s.stop)}（${pct(100*(s.stop/s.paid-1))}）`);
    text('trendSell', `阿德莱德 ${exit}`);
    text('trendHow', `${s.fund} 报价截至美东 ${etSeconds.format(s.asOf*1000)}。止损和仓位按信号参考价 ${fmt(s.paid)} 估算。请在 IBKR 核实实时报价和订单，所有交易由你手动处理。`);
  }
  const rows = t.checks.filter(c=>valid(c.upper));
  $('trendTable').hidden = !rows.length;
  $('trendRows').replaceChildren(...rows.map(c => {
    const tr = document.createElement('tr'), small = (tag, main, note) => {
      const cell = document.createElement(tag);
      cell.textContent = main;
      if (note) { const extra = document.createElement('small'); extra.textContent = note; cell.append(extra); }
      return cell;
    };
    const label = c.quiet ? '静音跳过' : c.side===undefined ? (s || c.time>now ? '—' : '…') :
      c.side===null ? '缺行情' : c.side ? (c.side>0 ? 'TQQQ' : 'SQQQ') : '未触发';
    const result = small('td', label);
    if (c.side && !c.quiet && state==='signal') result.className = 'up';
    tr.append(small('th', et.format(c.time*1000), '阿德 '+adelaideTime(c.time)), small('td', c.quiet?'—':fmt(c.lower)), small('td', c.quiet?'—':fmt(c.upper)),
      small('td', fmt(c.price), valid(c.average) ? '均价 '+fmt(c.average) : ''), result);
    return tr;
  }));
  const r = t.record, l = t.last;
  text('trendRecord', (r.trades ? `已跟踪 ${r.trades} 次，${r.won} 次盈利，按规则估算账户 ${pct(100*r.account)}。` : '暂无已完成的信号记录。')+
    (l && valid(l.net) ? `上次是 ${l.day.slice(5).replace('-','/')} 的 ${l.fund}，${pct(100*l.net)}。` : '')+'记录为行情推算，实际成交请在 IBKR 核对。');
}

const shortLabels = {early:'只做头两小时', hold5:'5 分钟确认', range15:'15 分钟突破', reclaim:'跌后收复', all_day:'整场有效', intraday:'11:25 退出'};
function studyCell(row, tag, main, note, color) {
  const cell = document.createElement(tag);
  cell.textContent = main;
  if (color) cell.className = color;
  if (note) {
    const extra = document.createElement('small');
    extra.textContent = note;
    cell.append(extra);
  }
  row.append(cell);
}
function drawTrials(b, old, ended) {
  $('breakStudy').hidden = !b.study;
  if (!b.study) return;
  text('trialNote', `美东 ${b.day}。突破单整场有效，另外三种只看头两小时，到阿德莱德 ${adelaideTime(b.early)}。表内为美东触发时间和基金收益。`);
  $('trialRows').replaceChildren(...['early','hold5','range15','reclaim'].map(name=>{
    const tr = document.createElement('tr');
    studyCell(tr,'th',name==='early' ? '看板的突破单' : shortLabels[name]);
    for (const item of b.rows) {
      const record = b.study[item.fund][name];
      const signal = name==='early' && item.hit ? {...item,time:item.hit} : item.trials?.[name];
      const delayed = signal && (item.late || signal.detected-signal.time>240);
      const label = old ? '等待刷新' : item.state==='loading' ? '读取中' : !item.step ? '未收跌' :
        signal ? `${et.format(signal.time*1000)} · ${fmt(signal.paid)}${delayed?' 回看':''}` :
        ended && name!=='early' ? '未触发' :
        !b.open ? '待开盘' : !item.live ? '等行情' :
        name==='range15' ? (valid(item.rangeLevel) ? '观察 '+fmt(item.rangeLevel) : '等前 15 分钟') :
        name==='hold5' ? '等收线确认' : name==='early' ? '等触价' : '等收复';
      const note = record.count ? `${record.won} 胜 / ${record.count} 笔 · ${pct(record.mean*100)}` : '尚无结算';
      studyCell(tr,'td',label,note,delayed?'warn':'');
    }
    return tr;
  }));
}

async function loadShortHistory() {
  try {
    const reply = await fetch('/watching-results.json');
    if (!reply.ok) return;
    const history = await reply.json();
    function render() {
      const fund = $('studyFund').value, slice = $('studySlice').value, size = $('studySize').value;
      const sample = history[fund+'.'+slice], runs = sample.settings[size], base = runs.all_day;
      text('targetNote',`${fund} 用账户的 ${Number(size)}%，单笔扣费后需涨 ${fmt(200/Number(size))}% 才能让账户涨 2%。整场有效的突破单在 ${sample.days.toLocaleString('en-US')} 个样本日中达到 ${base.plus2} 天（${fmt(100*base.plus2/sample.days)}%），最差一天 ${pct(base.worstDay)}。`);
      $('targetRows').replaceChildren(...Object.entries({all_day:base, ...runs}).map(([key,r])=>{
        const tr = document.createElement('tr');
        studyCell(tr,'th',shortLabels[key]);
        studyCell(tr,'td',r.trades);
        studyCell(tr,'td',(r.accountMean>0?'+':'')+r.accountMean.toFixed(3)+'%',null,direction(r.accountMean));
        studyCell(tr,'td',pct(r.drawdown));
        studyCell(tr,'td',r.plus2+' 天');
        studyCell(tr,'td',r.minus2+' 天');
        return tr;
      }));
      text('targetFoot',`${sample.first} 至 ${sample.last}，${sample.width} 分钟线${fund==='LABU' && slice==='all'?'（抽样月份）':''}，往返成本 ${fmt(sample.costs*100)}%。按入场日归属收益，空仓日计零，回撤按结算后账户计算。除 11:25 退出外均在下一交易日开盘退出。历史表现不保证未来收益。`);
      $('shortHistory').hidden = false;
    }
    for (const id of ['studyFund','studySlice','studySize']) $(id).onchange = render;
    render();
  } catch (error) { console.warn('回测数据未加载',error); }
}
loadShortHistory();

let breakDrawn = '';
let hotDrawn = '';
// Mirror the tracking exclusions in breakout.view. A reconstructed hit is never a fresh entry.
function hotReplay(row) {
  if (row?.late) return true;
  if (!valid(row?.hit)) return false;
  if (row.detected-row.hit>240 || row.seen>=row.hit) return true;
  // Prior-session records inside held do not carry the computed late flag.
  return valid(row.seen) && etDay.format(row.seen*1000)===etDay.format(row.hit*1000)
    && et.format(row.seen*1000)>='09:30';
}

// A fund or stock that is stretched, deep down or under its averages swings more, its breakouts do not earn less (docs/breakout.md).
// So the order stands and the warning goes with it. Only a trigger that was noticed too late is no order.
const missed = row => hotReplay(row) && valid(row.hit);
function caution(source, symbol, day) {
  const row = board?.guards?.[[source,symbol,'long',''].join('|')];
  return row?.day===day ? row.why.filter(w=>w!=='延迟或补录').join('、') : '';
}

function renderHot() {
  const h = board?.hot, b = board?.breakout;
  $('hot').hidden = !h || !b;
  if (!h || !b) return;
  const input = $('dipBudget'), money = input.validity.valid && input.valueAsNumber>0 ? input.valueAsNumber : 0, divisor = dipDivisor(), part = pickedSize()?.breakout ?? b.share;
  const old = offline || Math.abs(Date.now()/1000-board.now)>90;
  const used = (h.busy?.funds?.length || 0)/divisor+b.rows.filter(r=>r.step).reduce((sum, r)=>sum+breakPart(r,part),0), room = !h.busy?.round && used+h.share<=1+1e-9;
  const key = JSON.stringify([{...h,now:0}, board.guards, money, old, room]);
  if (key===hotDrawn) return;
  hotDrawn = key;
  const day = value => value.slice(5).replace('-','/'), next = `美东 ${day(h.sale)} 开盘（阿德莱德 ${adelaideTime(h.next)}）`;
  const first = h.rows.find(r=>r.step && !r.rank), selling = h.rows.map(r=>r.held).filter(x=>x && !valid(x.net)), hit = first?.state==='hit';
  const replay = missed(first), risk = first && caution('hot',first.fund,h.day);
  text('hotState', old ? '等待更新' : selling.length ? '开盘核对' : !first ? h.ready ? '这场没有' : '读取中' : replay ? first.fund+' 仅复盘' : !room ? '没有闲钱' : hit ? first.fund+' 已触发' : first.fund+' 等触发');
  $('hotState').className = 'pill'+(old || selling.length || replay ? ' warn' : first && room ? hit ? ' up' : ' match' : '');
  const lines = [];
  if (old) lines.push('页面没有更新，请先核对行情。');
  if (selling.length) lines.push(`上一场 ${selling.map(x=>x.fund).join('、')} 有触价记录。仅在券商确认实际持仓时，按原规则核对开盘退出。`);
  if (!h.ready && !first) lines.push('收盘 15 分钟后从全市场挑下一场的股票。');
  else if (!first) lines.push(`查了 ${h.checked} 只，没有一只同时符合四个条件，这场不做。`);
  else if (replay) {
    const seen = first.detected || first.seen;
    const trigger = hit ? `美东 ${et.format(first.hit*1000)} 触及 ${fmt(first.paid)}，` : '';
    lines.push(`${first.fund} ${trigger}${valid(seen) ? '美东 '+etSeconds.format(seen*1000)+' 才记录。' : '开盘后才补录。'}仅供复盘，不计入成绩，不按历史价追单。实际成交以券商记录为准。`);
  }
  else if (!room) lines.push(`${first.fund} 符合条件，但钱先给别的规则用，这场不做。`);
  else {
    lines.push(`${first.fund} 一个月涨了 ${Math.round(100*first.gain)}%，上一场收跌。`);
    if (hit) lines.push(`${adelaideTime(first.hit)} 在 ${fmt(first.paid)} 触发，买到的在${next}卖，赚亏都卖。`);
    else lines.push(`${valid(first.level) ? '' : '开盘价出来后，'}按触发价挂买入止损单，当天有效，用账户的 ${100*h.share}%，挂好就可以去睡。`);
    if (risk) lines.push(`风险提示：${risk}。`);
  }
  if (h.warning) lines.push(`行情读取有问题（${h.warning}），正在重试。`);
  text('hotLead', lines.join(''));
  $('hotTable').hidden = !h.rows.length;
  $('hotRows').replaceChildren(...h.rows.map(r => {
    const tr = document.createElement('tr'), add = (...args)=>studyCell(tr,...args), x = r.held, use = r===first && room && !replay && !old;
    const last = x ? valid(x.net) ? `上一场按 ${fmt(x.sold)} 回算，${pct(100*x.net)}` : `上一场 ${fmt(x.paid)} 触价，核对实际持仓` : '';
    const shares = money && valid(r.level) ? Math.floor(money*h.share/r.level) : 0, price = !old && r.live ? r.live.price : null;
    add('th', r.fund);
    add('td', r.step ? pct(100*r.gain) : '—', r.step ? `离最高价 ${(100*r.under).toFixed(1)}%` : '');
    add('td', !r.step ? '—' : valid(r.level) ? fmt(r.level) : '开盘价 + '+fmt(r.step), r.step && valid(r.level) ? '开盘 '+fmt(r.opening) : '');
    add('td', use ? (100*h.share)+'%' : '—', use && shares ? `约 ${shares} 股` : '');
    const now = valid(price) ? `现价 ${fmt(price)}` : '';
    add('td', old ? '等待刷新' : !r.step ? '核对持仓' : r.rank ? '备选，不做' : replay ? '补录，仅复盘' : !room ? '闲钱不够，不做' : {before:'开盘后挂单', opening:'等开盘价', waiting:'等触发', hit:'已触发'}[r.state],
      [r.state==='hit' ? `阿德莱德 ${adelaideTime(r.hit)}，${fmt(r.paid)}` : '', now, last].filter(Boolean).join('，'), use && hit && !old ? 'up' : '');
    return tr;
  }));
  const r = h.record;
  text('hotRecord', (r.trades ? `已跟踪 ${r.trades} 次，${r.won} 次赚钱，按 ${100*h.share}% 仓位估算账户 ${pct(100*r.account)}。` : '还没有走完的记录。')+'满 20 次再决定要不要加仓位。');
}

function renderBreakout() {
  const b = board?.breakout, now = Date.now()/1000;
  $('breakout').hidden = !b;
  if (!b) return;
  const input = $('dipBudget'), money = input.validity.valid && input.valueAsNumber>0 ? input.valueAsNumber : 0;
  const old = offline || Math.abs(now-board.now)>90, divisor = dipDivisor(), part = pickedSize()?.breakout ?? b.share;
  const raw = b.rows.filter(r=>r.step);
  const orders = raw.filter(r=>!missed(r)), fits = [], risks = raw.map(r=>[r.fund,caution('breakout',r.fund,b.day)]).filter(x=>x[1]);
  let left = b.busy?.round ? 0 : 1-(b.busy?.funds?.length || 0)/divisor;
  for (const r of orders) if (breakPart(r,part)<=left+1e-9) { fits.push(r); left -= breakPart(r,part); }
  const room = fits.length;
  const prices = Object.fromEntries(raw.map(r=>{
    const q = board.quotes.find(q=>q.symbol===r.fund);
    return [r.fund, b.open && q && !q.error && !q.stale ? q.price : r.live?.price ?? null];
  }));
  const key = JSON.stringify([{...b,now:0}, board.guards, money, prices, old, room, divisor, part, now>=b.early]);
  if (key===breakDrawn) return;
  breakDrawn = key;
  drawTrials(b, old, now>=b.early);
  const day = value => value.slice(5).replace('-','/'), names = list => list.map(r=>r.fund).join('、');
  const cash = x => x.toLocaleString('en-US',{style:'currency',currency:'USD',maximumFractionDigits:0});
  const opens = `美东 ${day(b.day)} 开盘（阿德莱德 ${adelaideTime(b.start)}）`, next = `美东 ${day(b.sale)} 开盘（阿德莱德 ${adelaideTime(b.next)}）`;
  const held = b.rows.filter(r=>r.held).map(r=>r.held), selling = held.filter(h=>!valid(h.net));
  const waiting = orders.filter(r=>r.state!=='hit'), hits = orders.filter(r=>r.state==='hit'), loading = b.rows.some(r=>r.state==='loading');
  text('breakDay', `美东 ${day(b.day)} · 只拿一晚`);
  const state = old ? '等待更新' : selling.length ? '开盘要卖' : loading ? '读取中' : orders.length && !room ? (b.busy?.round ? '已有计划' : '没有闲钱') : hits.length ? names(hits)+' 已触发' :
    !orders.length ? raw.length ? '仅观察' : '这场不做' : orders.some(r=>valid(r.level)) ? '等触发' : b.open ? '等开盘价' : '开盘后挂单';
  text('breakState', state);
  $('breakState').className = 'pill'+(old || selling.length ? ' warn' : hits.length && room ? ' up' : orders.length && room ? ' match' : '');
  const lines = [], chosen = old ? [] : fits;
  if (old) lines.push('页面没有更新，请先核对行情。');
  if (selling.length) lines.push(`上一场 ${selling.map(h=>h.fund).join('、')} 有触价记录。若确实持有，原规则退出时间为 ${opens}，请核对券商成交。`);
  for (const r of raw) if (missed(r)) lines.push(`${r.fund} 触发时没有及时看到，别追。`);
  if (loading) lines.push('收盘 15 分钟后算出下一场的触发价。');
  else if (!raw.length) lines.push(`${names(b.rows)} 上一场都没有收跌，这场没有突破单。`);
  else if (!orders.length) lines.push('这场没有新单。');
  else if (!room) lines.push(b.busy?.double ? 'SOXL 翻倍单在进行，突破单先不做。' : b.busy?.round ? '本轮计划有持仓或没核对的单，突破单先不做。' : `钱都给急跌反弹的 ${b.busy.funds.join('、')} 用了，这场不挂。`);
  else {
    if (waiting.length) lines.push(waiting.some(r=>valid(r.level)) ? `${names(waiting)} 挂买入止损单，碰到触发价才买。整场有效，不用守，没碰到会自动作废。` :
      `${names(waiting)} 上一场收跌。${b.open ? '开盘价出来后' : opens+'后'}，按下面的触发价挂买入止损单，当天有效，挂好就可以去睡。`);
    if (hits.length) lines.push(`${names(hits)} 已经触价。原模型退出为${next}，实际持仓与风险请在券商核对。`);
    if (orders.length>room) lines.push(`闲钱只够 ${room} 只，先做 ${names(fits)}。`);
    if (risks.length) lines.push(`风险提示：${risks.map(([fund,why])=>`${fund} ${why}`).join('；')}。SOXL 带提示的单 2018 年以来 293 次，60% 赚钱，平均 +1.20%，不比没提示的差，只是一成的单会亏 5% 以上，没提示的是半成。`);
  }
  if (b.warning) lines.push(`行情读取有问题（${b.warning}），正在重试。`);
  text('breakLead', lines.join(''));
  $('breakTable').hidden = loading && !held.length;
  $('breakRows').replaceChildren(...b.rows.map(r => {
    const tr = document.createElement('tr'), add = (...args)=>studyCell(tr,...args);
    const h = r.held, price = prices[r.fund], mine = breakPart(r,part), shares = money && valid(r.level) ? Math.floor(money*mine/r.level) : 0;
    const last = h ? valid(h.net) ? `上一场按 ${fmt(h.sold)} 回算，${pct(100*h.net)}` : `上一场 ${fmt(h.paid)} 触发，核对持仓` : '';
    add('th', r.fund);
    add('td', fmt(r.close), pct(100*(r.close/r.before-1)));
    add('td', !r.step ? '—' : valid(r.level) ? fmt(r.level) : '开盘价 + '+fmt(r.step), r.step && valid(r.level) ? '开盘 '+fmt(r.opening) : '');
    const use = chosen.includes(r);
    add('td', use ? +(100*mine).toFixed(1)+'%' : '—', use && money ? cash(money*mine)+(shares ? ` 约 ${shares} 股` : '') : '');
    const label = old ? '等待刷新' : r.step && missed(r) ? '触发过了，别追' : r.step && !use && r.state!=='hit' ? (b.busy?.round ? '先不挂' : '闲钱不够，不挂') :
      {loading:'等收盘价', none:r.calm ? '只在弱市做' : '没跌，不做', before:'开盘后挂单', opening:'等开盘价',
        waiting:valid(price) ? (price>=r.level ? '到价了，核对成交' : `还差 ${(100*(r.level/price-1)).toFixed(1)}%`) : '等触发', hit:'已触发'}[r.state];
    add('td', label, r.state==='hit' ? `阿德莱德 ${adelaideTime(r.hit)}，${fmt(r.paid)}`+(last ? '。'+last : '') : last, r.state==='hit' && !old && !missed(r) ? 'up' : '');
    return tr;
  }));
  const r = b.record;
  text('breakRecord', (r.trades ? `已跟踪 ${r.trades} 次，${r.won} 次赚钱，按每只 ${Math.round(100*b.share)}% 估算账户 ${pct(100*r.account)}。` : '还没有走完的记录。')+'按行情推算，实际成交以 IBKR 为准。');
}

let pairsOpen = false, pairsDrawn = '';
function renderPairs(d, late) {
  const review = !d.pairs && !!d.review, data = d.pairs || d.review;
  const rows = data?.rows || [], key = JSON.stringify([data, review, late, pairsOpen]);
  if (key === pairsDrawn) return;
  pairsDrawn = key;
  $('pairs').hidden = !data || (review && !rows.length);
  if ($('pairs').hidden) return;
  const up = rows.filter(r=>r.up), down = rows.filter(r=>r.five===-1 && r.one===-1);
  const names = list => list.length ? list.map(r=>r.symbol).join('、') : '无';
  const side = data.index, stamp = t=>et.format(t*1000);
  text('pairTitle', review ? '常规盘复盘 · 1 分钟和 5 分钟' : '1 分钟和 5 分钟方向');
  const time = rows.length ? '美东 '+data.day+' '+stamp(Math.max(...rows.map(r=>r.end))) : '等待完整收线';
  text('pairNote', time+(review ? ' 收盘，仅供回看。' : late ? ' 报价已滞后，仅供回看。' : '。')+
    `向上通过筛选的有 ${up.length} 只（${names(up)}），两个周期都向下的有 ${down.length} 只（${names(down)}）。`+
    (valid(side) ? `QQQ ${side ? (side>0?'高于':'低于') : '等于'}日内均价。` : '等待 QQQ 同期数据。'));
  $('pairMissing').hidden = !data.missing?.length;
  text('pairMissing', '报价滞后或量价数据不全，已跳过 '+(data.missing || []).join('、')+'。');
  text('pairAll', pairsOpen ? (review ? '收起' : '只看方向一致的') : `看全部 ${rows.length} 只`);
  $('pairAll').hidden = !rows.length;
  $('pairAll').setAttribute('aria-expanded', pairsOpen);
  const shown = pairsOpen ? rows : review ? [] : [...up, ...down];       // after the close one sentence is enough
  $('pairTable').hidden = !shown.length;
  const word = v => v>0 ? '向上' : v<0 ? '向下' : '区间内';
  const reasons = {five:'5 分钟未突破', one:'1 分钟未突破', vwap:'未站上均价', sync:'等 QQQ 同步',
    index:'QQQ 未站上均价', inverse:'QQQ 未跌破均价', pass:'方向通过'};
  $('pairRows').replaceChildren(...shown.map(r => {
    const tr = document.createElement('tr'), th = document.createElement('th'), b = document.createElement('button');
    b.textContent = r.symbol;
    b.dataset.symbol = r.symbol;
    b.title = '看 5 分钟图';
    th.append(b);
    tr.append(th);
    function cell(value, detail, cls) {
      const td = document.createElement('td');
      td.textContent = value;
      if (detail) {
        const note = document.createElement('small');
        note.textContent = detail;
        td.append(note);
      }
      if (cls) td.className = cls;
      tr.append(td);
    }
    cell(word(r.five), fmt(r.fiveClose)+' · '+stamp(r.fiveEnd), direction(r.five));
    cell(word(r.one), fmt(r.close)+' · '+stamp(r.end), direction(r.one));
    cell(r.five===-1 && r.one===-1 ? '双线向下' : reasons[r.filter], '', r.up ? 'up' : '');
    cell(fmt(r.lower)+'–'+fmt(r.upper));
    cell(pct(r.gap), '均价 '+fmt(r.vwap), direction(r.gap));
    cell(r.up ? fmt(r.low) : '—', r.up ? pct(100*(r.low/r.close-1)) : '');
    return tr;
  }));
}

// The links stay on screen. Where they have a row of their own only that row does, the name above it scrolls away.
const header = document.querySelector('header'), shortcuts = document.querySelector('.usShortcuts');
function pinLinks() {
  const row = header.querySelector('nav').getBoundingClientRect().top-header.getBoundingClientRect().top;
  const tuck = row>20 ? Math.floor(row) : 0, bar = header.offsetHeight-tuck;
  for (const [name, size] of [['tuck',tuck],['bar',bar],['pinned',bar+shortcuts.offsetHeight]])
    document.documentElement.style.setProperty('--'+name, size+'px');
}
const pins = new ResizeObserver(pinLinks);
pins.observe(header);
pins.observe(shortcuts);

// The link of the part that is being read. Above the first of them it is the board itself.
let looking;
function markPlace() {
  looking = null;
  const root = document.documentElement, line = parseFloat(root.style.getPropertyValue('--pinned') || 96)+60;
  const links = [...document.querySelectorAll('nav a[href^="#"]')], parts = links.map(a => document.querySelector(a.hash));
  const end = root.scrollTop+root.clientHeight>=root.scrollHeight-2;
  let here = links[0], top = -Infinity;
  parts.forEach((part, i) => {
    const y = part.getClientRects().length ? part.getBoundingClientRect().top : Infinity;
    if (y>top && (y<=line || end && y<root.clientHeight)) { here = links[i]; top = y; }
  });
  for (const a of links) {
    a.classList.toggle('active', a===here);
    if (a===here) a.setAttribute('aria-current','location'); else a.removeAttribute('aria-current');
  }
}
addEventListener('scroll', () => { looking ||= requestAnimationFrame(markPlace); }, {passive:true});

// The owner picks the parts of the page. One that is off takes its link in the row with it. A browser without a choice
// starts with the parts of the strategy. The parts that are off are stored, so that one that is added later shows up by
// itself. The card of tonight and the chart are not in the list, they always stay.
const USUAL = ['#leaders','#claude','#briefings','#gearing','#double','#breakout','#bounce'];
const links = ['.usShortcuts a:not(#toTop)','nav a[href="#screen"],nav a[href="#journal"]'].flatMap(s => [...document.querySelectorAll(s)]);
const partOf = a => a.getAttribute('href')[0]==='#' ? document.querySelector(a.hash) : null;
const others = links.map(a => a.getAttribute('href')).filter(h => !USUAL.includes(h));
let off = null;
try { const saved = JSON.parse(localStorage.getItem('kantu-off')); if (Array.isArray(saved)) off = new Set(saved); } catch {}
function showParts() {
  for (const a of links) partOf(a)?.classList.toggle('off',off.has(a.getAttribute('href')));
  let gone = 0;
  for (const a of links) {
    const away = off.has(a.getAttribute('href')) || !!partOf(a)?.closest('.off');       // also inside a part that is off
    a.classList.toggle('off',away);
    gone += away;
  }
  text('pick',gone ? '选栏目 · 已隐藏 '+gone : '选栏目');
  for (const box of $('pickRows').querySelectorAll('input')) box.checked = !links[box.value].classList.contains('off');
}
function keepParts(next) {
  off = new Set(next);
  remember('kantu-off',JSON.stringify([...off]));
  showParts();
}
$('pickRows').append(...links.map((a, i) => {
  const label = document.createElement('label'), box = document.createElement('input');
  box.type = 'checkbox';
  box.value = i;
  label.append(box,a.textContent.replace(/ [·↗].*/,''));
  return label;
}));
$('pickRows').onchange = e => {
  const a = links[e.target.value], next = new Set(off);
  if (!e.target.checked) next.add(a.getAttribute('href'));
  else for (const b of links) if (b===a || partOf(b)?.contains(partOf(a))) next.delete(b.getAttribute('href'));
  keepParts(next);
};
$('pickUsual').onclick = () => keepParts(others);
$('pickAll').onclick = () => keepParts([]);
$('pick').onclick = () => $('picker').showModal();
if (off) showParts(); else keepParts(others);

// A link to something that is folded away opens it first. The browser only does so for what is inside a closed part.
// A part that the owner switched off comes back until the page is loaded again.
function unfold(hash) {
  const part = hash.length>1 && document.getElementById(decodeURIComponent(hash.slice(1))), box = part && part.closest('details');
  for (let el = part; el; el = el.parentElement) el.classList.remove('off');
  if (box) box.open = true;
  return box && part;
}
document.addEventListener('click', e => { const a = e.target.closest?.('a[href^="#"]'); if (a) unfold(a.hash); });
addEventListener('hashchange', () => unfold(location.hash)?.scrollIntoView());
unfold(location.hash);
// The prices that arrive after the page push a linked part down, so go there once more unless the reader has moved already.
if (location.hash.length>1) {
  const again = setTimeout(() => unfold(location.hash)?.scrollIntoView() ?? document.getElementById(location.hash.slice(1))?.scrollIntoView(), 2500);
  for (const kind of ['wheel','touchstart','keydown','pointerdown']) addEventListener(kind, () => clearTimeout(again), {once:true, passive:true});
}

function showChart(name, period='5') {
  if (!name || offline) return;
  selected=name;
  phaseChoice='regular';
  mode=period;
  remember('watch-symbol',name);
  remember('watch-period',mode);
  if (board?.selected===name) renderDetail();
  load();
  $('watch').scrollIntoView({block:'start'});
}
$('pairAll').onclick = () => { pairsOpen = !pairsOpen; renderDayWatch(); };
$('pairRows').onclick = e => showChart(e.target.closest('button')?.dataset.symbol);

function renderDayWatch() {
  const d=board?.intraday;
  renderBreakout();
  renderHot();
  renderTrend();
  $('intraday').hidden=!d && !board?.trend;
  $('oldDay').hidden=!d;
  if (!d) return;
  const stamp = t=>et.format(t*1000);
  const s=d.signal, now=Date.now()/1000;
  const study=d.study, sample=study?.empty;
  $('dayCoverage').hidden=!sample;
  text('dayStudy', sample ?
    `自选 ${Object.keys(study.sessions_by_symbol).length} 只 · 截至 ${study.last} 的 ${sample.days} 个估计空档日，${sample.trades} 次触价，${sample.winners} 次盈利，扣费后平均 ${pct(sample.mean*100)}。仅供观察。` :
    '仅作观察 · 暂无匹配当前自选的日内回测，尚未证明有稳定优势。');
  if (sample) {
    const counts=Object.values(study.sessions_by_symbol);
    text('dayCoverage', `当前自选对照从 ${study.first} 至 ${study.last}。各标的有 ${Math.min(...counts)}–${Math.max(...counts)} 个交易日的行情。估计空档日中有 ${sample.incomplete} 天存在部分分钟数据缺口。单边成本升至 0.10% 时平均 ${pct(sample.high_cost_mean*100)}。本机记录另列。`);
  }
  renderPairs(d, offline || now-board.now>90);
  const late=offline || now-board.now>90 || (s && valid(d.asOf) && now-d.asOf>90) ||
    (d.state==='prepare' && now>=s.fromTime) || (d.state==='retest' && now>=s.until) ||
    (d.state==='tracking' && now>=s.exitBy);
  const key = late ? 'offline' : d.state;
  const labels={waiting:'等待开盘后收线', primary:'主策略优先', dip:'急跌反弹优先', account:'本轮计划优先',
    risk:'本轮限制中', scan:'等待完整扫描', benchmark:'缺少 QQQ', watch:'扫描自选中', missing:'等待完整行情',
    prepare:'等待确认', retest:'观察回踩', tracking:'已触价跟踪', invalid:'已失效', expired:'未触价或跳空',
    stopped:'触及失效价', target:'触及目标', time:'跟踪到期', finished:'观察结束', blocked:'暂停观察',
    storage:'记录暂停', offline:'等待更新'};
  const reasons={
    waiting:`主策略暂无候选。美东 ${stamp(d.first)} 首次判断，按本地时间是 ${localFull.format(d.first*1000)}。`,
    primary:'当天已有回踩候选，日内观察暂停。', dip:'急跌反弹有买入、持有或退出安排，优先处理原计划。',
    account:'已有持仓、挂单或待核对的计划，暂停新增观察。', risk:'冲刺、停手或风险限制期间不追加日内机会。',
    scan:'等待当前交易日的回踩筛选和两只指数基金的完整收盘数据。',
    benchmark:'需要 QQQ 的同步分钟线才能判断方向。可在自选列表加入 QQQ。',
    watch:`截至美东 ${d.asOf ? stamp(d.asOf):'—'}，${d.coverage} / ${d.total} 只可分析。尚未记录符合条件的形态。`,
    missing:'报价延迟、分钟线不全或尚未同步，暂停判断。', storage:'日内记录不可用，暂停新增观察。',
    prepare:'出现形态。先等待一根完整 5 分钟线，触及失效价或目标即取消。',
    retest:'当前只观察回踩。窗口结束后按收线确认是否触价。', tracking:'行情曾触及参考价，跟踪到目标、失效或时间上限。',
    finished:'今天没有记录到日内机会。', blocked:'主策略状态已变化，仅保留此前的观察记录。',
    offline:'数据未更新，暂不显示日内参考价。'
  };
  text('dayWindow',`美东 ${d.day.slice(5)} · ${stamp(d.first)}–${stamp(d.last)}`);
  text('dayState',labels[key] || '等待数据');
  $('dayState').className='pill'+(['missing','storage','offline','blocked'].includes(key)?' warn':'');
  const net=valid(s?.net) ? `，模型扣费后 ${pct(s.net*100)}` : '';
  text('dayReason', reasons[key] || `本次观察已结束${net}。今天不再新增。`);
  if (s && ['prepare','retest','tracking'].includes(key)) {
    const guard=riskNotice('intraday',s.symbol,d.day);
    if (guard) {
      text('dayState','风险观察');
      $('dayState').className='pill warn';
      text('dayReason',guard+'。只记录形态和后续结果，避免追价。');
    }
  }
  const visible=s && !['missing','blocked','offline','storage'].includes(key);
  $('daySetup').hidden=!visible;
  if (visible) {
    text('dayName',s.symbol+' · '+({pullback:'均价回踩',breakout:'开盘区间突破',both:'突破与回踩'}[s.style]));
    text('dayEntry',fmt(s.entry));
    text('dayStop',fmt(s.stop));
    text('dayTarget',fmt(s.target));
    text('dayEnd',stamp(s.exitBy));
    text('dayWhy',`美东 ${stamp(s.end)} 收线 · VWAP ${fmt(s.vwap)} · 成交量为前 5 根均量的 ${fmt(s.volume)} 倍 · QQQ ${s.symbol==='SOXS'?'低于':'高于'}均价`);
    text('dayTime',`回踩窗口 ${stamp(s.fromTime)}–${stamp(s.until)} · ${s.at ? '结束于 '+stamp(s.at) : '最近价 '+fmt(d.price)+'（美东 '+etSeconds.format(d.asOf*1000)+'）'} · 仅记录行情，不代表成交`);
    $('dayChart').hidden=!board.quotes.some(q=>q.symbol===s.symbol);
  }
  text('dayResults', d.records ? `本机保留 ${d.records} 条观察，${d.completed} 条已有结果，${d.won} 条盈利`+
    (valid(d.mean) ? `，平均 ${pct(d.mean*100)}。` : '。') : '本机还没有日内观察记录。');
  $('dayHistory').replaceChildren(...d.recent.map(r=>{
    const p=document.createElement('p');
    p.textContent=[r.day,r.symbol,r.state==='missing' ? '缺少结果' : labels[r.state],valid(r.net)?pct(r.net*100):''].filter(Boolean).join(' · ');
    return p;
  }));
}

$('dayChart').onclick=()=>showChart(board?.intraday?.signal?.symbol);

function renderFlow(now) {
  const f = board.flow;
  text('flowSymbol',board.selected);
  const stale = offline || !f || now>=board.clock.boundary ||
    (board.clock.open && (now-board.detail.asOf>120 || now-f.end>180));
  const state = stale ? 'stale' : f.state;
  $('flowNumbers').hidden = state!=='ready';
  if (state!=='ready') {
    text('flowState',state==='closed' ? '等待美股常规盘。盘前、盘后及夜盘不推算主动买卖。' :
      state==='incomplete' ? '等待连续 5 根已收线且有成交量的 1 分钟线。' : '行情未更新，暂停量价估算。');
    return;
  }
  text('flowState',`美东 ${et.format(f.end*1000)} 收线 · 左侧下跌量较多，右侧上涨量较多`);
  for (const [id,item] of [['flow5',f.five],['flow15',f.fifteen]]) {
    const score = item?.score || 0, bar = $(id+'Bar');
    bar.style.left = (50+Math.min(0,score/2))+'%';
    bar.style.width = Math.abs(score/2)+'%';
    bar.style.background = score>0 ? 'var(--up)' : 'var(--down)';
    text(id,item ? pct(item.score) : '—');
    text(id+'Note',item ? `价格 ${pct(item.change)} · 上涨量 ${compact(item.up)} · 下跌量 ${compact(item.down)} · 平盘量 ${compact(item.flat)}` : '分钟线或成交量不全');
  }
}

function renderMonitor(now) {
  if (!board?.detail) return;
  renderFlow(now);
  turnStatus(now);
  const row = board.quotes.find(q=>q.symbol===board.selected);
  const [label,note,cls] = regularPulse(board.detail,board.clock,now,offline || row?.error || row?.stale);
  text('pulse',label);
  text('pulseNote',note);
  $('pulse').className = 'pill '+(cls||'');
  const d = board.detail, swing = d.check?.adr;
  $('dayTrade').hidden = !valid(swing);
  if (valid(swing)) text('dayTrade',`日内仓位 · 追踪止损参考 ${(swing/3).toFixed(1)}%（日均振幅 ${swing.toFixed(1)}% 的三分之一）。`);
  const item = board.observation;
  $('watchPlan').hidden = !item || offline || now>=board.clock.boundary;
  if (item) {
    const late = board.clock.open && (row?.error || row?.stale || now-board.detail.asOf>120);
    const state = observationLabels[late ? 'unknown' : item.state];
    text('watchPlan', `次日观察 · ${item.target} ${state}。近三日共 ${item.count} 次回升，${item.day} ${levels(item)}。仅观察常规盘。`);
  }
}

function renderStress() {
  const mode = $('exposure').value;
  const etf = mode==='SOXL' || mode==='SOXS';
  const weight = $('weight').valueAsNumber, move = $('adverse').valueAsNumber;
  const maxMove = etf ? 30 : 100;
  $('adverse').max = maxMove;
  text('moveLabel', ({portfolio:'组合下跌',stock:'股价下跌',SOXL:'指数单日下跌',SOXS:'指数单日上涨'})[mode]+' (%)');
  text('stressNote', (etf ? '按指数单日逆向变动的 3 倍估算，实际跟踪可能偏离。' : '')+
    '假设其他资金不变，不计费用、税费和汇率。100% 为满仓压力情景，不代表建议仓位。');
  if (!valid(weight) || !valid(move) || weight<0 || weight>100 || move<0 || move>maxMove) {
    text('impact',`占比范围为 0–100%，波动范围为 0–${maxMove}%。`);
    return;
  }
  const loss = (etf ? 3 : 1)*move*weight/100;
  const recovery = loss>=100 ? '本金耗尽' : `回本需上涨 ${fmt(loss/(100-loss)*100)}%`;
  text('impact',`账户估计损失 ${fmt(loss)}% · ${recovery}`);
}
for (const id of ['exposure','weight','adverse']) $(id).oninput = renderStress;
renderStress();

function statusLine() {
  if (!board || offline) return;
  const c = board.clock, now = Date.now()/1000;
  renderDayWatch();
  renderMonitor(now);
  text('market', '美股'+sessions[c.phase]+(c.open?'盘':''));
  $('market').className = c.phase!=='closed' ? 'open' : '';
  text('next', (c.open ? '本地收盘 ' : '本地下次常规开盘 ') + localFull.format((c.open ? c.close : c.nextOpen)*1000));
  $('refresh').disabled = board.busy;
  text('refresh', board.busy ? '更新中…' : '刷新');
  const age = board.detail ? Math.max(0,Math.round(now-activeData(board.detail).asOf)) : 0;
  const sampled = board.detail && activeData(board.detail).points;
  const info = !board.detail ? '' : sampled ? '隔夜成交 '+local.format(activeData(board.detail).asOf*1000)+' 本地' :
    (activePhase==='regular'?'常规行情获取 ':'盘外行情获取 ')+local.format(
    (activePhase==='regular' ? board.detail.fetched : board.detail.extraFetched || board.detail.fetched)*1000);
  const due = board.due-now;
  const state = board.busy || due <= 0 ? '正在更新' : due <= 90 ? `${Math.ceil(due)} 秒后刷新` :
    c.phase!=='closed' ? '等待重试' : '下个交易时段自动刷新';
  text('sync', [info,c.phase===activePhase && board.detail ? `报价距今 ${age} 秒` : '',state].filter(Boolean).join(' · '));
}

async function send(path,data,limit=5000) {
  let r;
  try {
    r = await fetch('api/'+path,{method:'POST',headers:{'X-Kantu':'watch','Content-Type':'application/json'},
      body:JSON.stringify(data ?? {}), signal:AbortSignal.timeout(limit)});
  } catch (e) {
    // Without an answer the change may have been saved all the same, so callers check before saying no.
    throw Object.assign(new Error('没有收到本机服务的回应，请重试。'), {unanswered:true});
  }
  if (!r.ok) throw new Error((await r.json().catch(()=>({}))).error || '操作失败，请重试。');
}

async function load() {
  clearTimeout(timer);
  clearTimeout(pushTimer);
  pushTimer = null;
  queued = false;
  controller?.abort();
  const request = controller = new AbortController();
  const timeout = setTimeout(() => request.abort(),6000);
  try {
    const r = await fetch('api/board?symbol='+encodeURIComponent(selected),{cache:'no-store',signal:request.signal});
    if (!r.ok) throw new Error('本机行情服务未就绪');
    const data = await r.json();
    if (request !== controller) return;
    const redraw = !board || offline || board.selected!==data.selected || board.detail?.fetched!==data.detail?.fetched ||
      board.clock.phase!==data.clock.phase || !board.detail || board.detail.extraError!==data.detail?.extraError ||
      board.detail.extraFetched!==data.detail?.extraFetched || board.detail.asOf!==data.detail?.asOf ||
      ['night','pre','post'].some(p=>board.detail.extra?.[p]?.asOf!==data.detail?.extra?.[p]?.asOf) ||
      ['asOf','late'].some(k=>board.night?.detail?.[k]!==data.night?.detail?.[k]) ||
      board.night?.state!==data.night?.state ||
      board.quotes.some((q,i)=>q.error!==data.quotes[i]?.error || q.stale!==data.quotes[i]?.stale ||
        q.outer?.late!==data.quotes[i]?.outer?.late);
    const first = !board;
    const changed = !board || offline || board.quotes.map(q=>q.symbol).join() !== data.quotes.map(q=>q.symbol).join();
    board = data;
    selected = data.selected;
    offline = false;
    $('edit').disabled = false;
    $('phone').hidden = !data.mobile;
    text('address',data.mobile || '');
    $('notice').hidden = !data.warning;
    text('notice', data.warning);
    statusLine();
    renderList();
    if (redraw) renderDetail();
    if (changed) document.dispatchEvent(new Event('watchchange'));
    else document.dispatchEvent(new Event('boardrender'));
    if (first) {
      // Reveal the selected ticker horizontally without pulling the page away from #korea.
      const list = $('list'), current = list.querySelector('[aria-pressed=true]');
      if (current && list.scrollWidth>list.clientWidth)
        list.scrollLeft = current.getBoundingClientRect().left - list.getBoundingClientRect().left - 10;
    }
  } catch (e) {
    if (request !== controller) return;
    offline = true;
    renderDayWatch();
    renderMonitor(Date.now()/1000);
    document.dispatchEvent(new Event('watchchange'));
    $('notice').hidden = false;
    text('notice','本机服务未连接，页面数据已停止更新。请双击桌面的“看图五步”启动，网页会自动重连。');
    text('market','连接中断');
    text('usStatus','美股报价暂停 · 缓存回看');
    $('usStatus').className = 'warn';
    $('market').className='';
    text('next','');
    text('sync','等待本机服务');
    $('edit').disabled = true;
    $('refresh').disabled = false;
    text('refresh','重连');
  } finally {
    clearTimeout(timeout);
    if (request === controller) {
      controller = null;
      const until = (board?.due || 0)*1000-Date.now();
      const poll = board?.busy ? 1100 : Math.max(1000, Math.min(until+600,10000));
      timer = setTimeout(load, offline ? 5000 : queued ? 250 : streaming ? 60000 : poll);
    }
  }
}

// Coalesce bursts from parallel quote downloads without interrupting a symbol change.
document.addEventListener('kantu:board', () => {
  if (controller) queued = true;
  else if (!pushTimer) pushTimer = setTimeout(load, 250);
});

$('list').onclick = document.querySelector('.usShortcuts').onclick = e => {
  const b = e.target.closest('button[data-symbol]');
  if (!b) return;
  selected = b.dataset.symbol;
  if (b.closest('.usShortcuts')) {
    phaseChoice = '';
    const item = $('list').querySelector('[data-symbol="'+selected+'"]');
    if (item) $('list').scrollLeft += item.getBoundingClientRect().left - $('list').getBoundingClientRect().left - 10;
  }
  remember('watch-symbol',selected);
  load();
  if (b.closest('.usShortcuts')) $('watch').scrollIntoView({block:'start'});       // the row is also there far away from the chart
};
$('sessions').onclick = e => {
  const btn = e.target.closest('button');
  if (!btn || btn.disabled) return;
  phaseChoice = btn.dataset.phase;
  if (phaseChoice === 'regular') mode = 'day';
  renderDetail();
};
document.querySelector('.tabs').onclick = e => {
  if (!e.target.dataset.mode) return;
  mode = e.target.dataset.mode;
  if (mode==='day') phaseChoice = 'regular';
  remember('watch-period',mode);
  renderDetail();
};
$('spans').onclick = e => {
  if (!e.target.dataset.span) return;
  span = Number(e.target.dataset.span);
  remember('watch-span',span);
  kchart.reset();
  renderDetail();
};
$('zoom').onclick = e => {
  const act = e.target.closest('button')?.dataset.zoom;
  if (act==='in' || act==='out') kchart.zoom(act==='in' ? 1.35 : 1/1.35);
  if (act==='reset') kchart.reset();
  if (act==='tall') e.target.closest('button').setAttribute('aria-pressed',$('chart').classList.toggle('tall'));
};
$('parts').onclick = e => {
  const part = e.target.closest('[data-part]')?.dataset.part;
  if (part) kchart.toggle(part);
  if (e.target.id==='partsReset') kchart.usual();
};
$('refresh').onclick = async () => {
  $('refresh').disabled=true;
  if (!offline) await send('refresh').catch(()=>{});
  load();
};
$('edit').onclick = () => {
  $('symbols').value = board.quotes.map(q=>q.symbol).join(', ');
  text('invalid','');
  $('editor').showModal();
};
$('cancel').onclick = () => $('editor').close();
$('form').onsubmit = async e => {
  e.preventDefault();
  $('save').disabled = true;
  try {
    const parts = $('symbols').value.trim().split(/[\s,，、;；]+/).filter(Boolean);
    await send('watchlist',parts);
    $('editor').close();
    load();
  } catch (err) {
    text('invalid',err.message);
  } finally { $('save').disabled=false; }
};
new ResizeObserver(renderChart).observe($('chart'));
setInterval(statusLine,1000);
document.addEventListener('visibilitychange',()=>{ if(!document.hidden) load(); });
load();
