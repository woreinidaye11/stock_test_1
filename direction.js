'use strict';

// The server selects one instrument and one session. Never infer a trade from a quote on the client.
(() => {
  const tr = (zh,en) => window.KantuLang?.en ? en : zh;
  const el = (tag, content, cls = '') => {
    const node = document.createElement(tag);
    node.textContent = content;
    node.className = cls;
    return node;
  };
  const when = stamp => new Intl.DateTimeFormat('en-US', {
    timeZone:ny, month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit', second:'2-digit', hourCycle:'h23'
  }).format(stamp*1000)+' ET';
  const price = x => valid(x) ? x.toFixed(x<1 ? 4 : 2) : '—';
  const label = bias => ({
    long:tr('偏多','Bullish'), short:tr('偏空','Bearish'), wait:tr('观望','Wait')
  })[bias];
  const reason = s => tr(s, window.KantuLang?.text(s) || s);
  const basis = key => ({
    regular:tr('常规盘','Regular session'), pre:tr('盘前','Pre-market'), post:tr('盘后','After hours'),
    night:tr('隔夜','Overnight'), contract:tr('周末合约','Weekend perpetual'),
    daily:tr('上次收盘','Last close')
  })[key];
  const query = $('dirQuery'), result = $('dirAnswer'), evidence = $('dirEvidence');
  let active = '', current, timer, pending, failure = '';
  const message = state => ({
    zone:tr('已回到观察区','Retest in progress'),
    retest:tr('等回踩或反抽','Wait for a retest'),
    wait:tr('条件未齐','Setup incomplete'),
    mixed:tr('结构与均价未同向','No alignment'),
    lost:tr('已反穿 VWAP','VWAP crossed back'),
    closed:tr('仅看日线','Daily view only'),
    observe:tr('只看方向，不追价','Observe only'),
    flat:tr('波动较小','Small move'),
    pending:tr('等完整收线','Waiting for bars'),
    missing:tr('暂无有效行情','No usable quote'),
    unknown:tr('代码未找到','Unknown ticker'),
    limited:tr('行情源限流','Feed rate limited'),
    stale:tr('行情过期','Stale data')
  })[state];
  function plan(d) {
    const f = d.frame, up = d.bias === 'long';
    if (d.setup) {
      const edge = price(d.level), avg = price(d.invalidation);
      if (d.state==='zone') return up
        ? tr('已回踩 '+edge+' 附近，观察能否守住。跌回 VWAP '+avg+' 下方取消。',
             'Retesting '+edge+'. Watch for support. Invalid below VWAP '+avg+'.')
        : tr('已反抽 '+edge+' 附近，观察能否受阻。站回 VWAP '+avg+' 上方取消。',
             'Retesting '+edge+'. Watch for rejection. Invalid above VWAP '+avg+'.');
      return up ? tr('做多观察，等回踩 '+edge+'。跌回 VWAP '+avg+' 下方取消。',
                     'Long setup. Watch a pullback to '+edge+'. Invalid below VWAP '+avg+'.')
                : tr('做空观察，等反抽 '+edge+'。站回 VWAP '+avg+' 上方取消。',
                     'Short setup. Watch a bounce to '+edge+'. Invalid above VWAP '+avg+'.');
    }
    if (d.state === 'stale') return tr('暂停判断，等待同一时段的新报价。','Waiting for a fresh quote from this session.');
    if (d.state === 'unknown') return tr('请核对美股或 ETF 代码。','Check the US stock or ETF ticker.');
    if (d.state === 'limited' || d.state === 'missing') return tr('本时段缺少可核对的报价，不沿用旧信号。','No verified quote this session. Earlier setups have expired.');
    if (d.state === 'pending') return tr('等最新 5 分钟线和两根完整的 15 分钟线，缺线时暂停判断。',
                                        'Need the latest 5m close and two complete 15m bars. Gaps pause the reading.');
    if (d.state === 'wait') {
      const missing = f[d.bias].why.map(reason).join(' · ');
      const cancel = up ? tr('跌回 VWAP 下方取消看多','Bullish view invalid below VWAP')
                        : tr('站回 VWAP 上方取消看空','Bearish view invalid above VWAP');
      return (missing || tr('日线或观察区间未通过复核','Daily trend or retest range is unconfirmed'))+
             ' · '+cancel+' '+price(f.vwap);
    }
    if (d.state === 'counter') return up
      ? tr('等常规盘回踩企稳、放量站上前高。失守 VWAP 取消看多。',
           'Watch for support and a regular-session break above the prior high on volume. Invalid below VWAP.')
      : tr('等常规盘反抽受阻、放量跌破前低。收复 VWAP 取消看空。',
           'Watch for a failed bounce and a regular-session break below the prior low on volume. Invalid above VWAP.');
    if (d.bias === 'wait') return f
      ? tr('等 15 分钟高低点同向，5 分钟收线和现价都在 VWAP 同一侧。','Wait for a 15m trend with the 5m close and latest quote on the same side of VWAP.')
      : tr('方向不清晰，等待常规盘的量价确认。','Direction unclear. Wait for regular-session price and volume.');
    return up
      ? tr('常规盘等 15 分钟高低点抬高，5 分钟放量突破后回踩。失守 VWAP 取消。',
           'Wait for rising 15m highs and lows, a 5m volume breakout and a retest. Cancel below VWAP.')
      : tr('常规盘等 15 分钟高低点降低，5 分钟放量跌破后反抽。收复 VWAP 取消。',
           'Wait for falling 15m highs and lows, a 5m volume breakdown and a retest. Cancel above VWAP.');
  }
  function draw() {
    const d = current;
    result.replaceChildren();
    evidence.replaceChildren();
    $('dirDetails').hidden = !d;
    if (!d) {
      const msg = failure === 'oneSymbol'
        ? tr('一次查一只，例如 MU、NVDA 或 BRK.B。','Enter one ticker, such as MU, NVDA or BRK.B.')
        : failure ? tr('连接失败，已暂停判断。请稍后重试。','Connection lost. Reading paused. Try again shortly.')
        : tr('正在核对行情…','Checking quotes…');
      result.append(el('span',msg,failure?'warn':'hint'));
      return;
    }
    const lead = el('div','','dirLead');
    const tag = d.state!=='counter' ? message(d.state) : d.bias==='short'
      ? tr('反弹中，不追空','Rebounding · avoid chasing short')
      : tr('回落中，不追多','Pulling back · avoid chasing long');
    lead.append(el('strong',d.symbol), el('b',label(d.bias),d.bias==='long'?'up':d.bias==='short'?'down':''),
                el('span',tag,'dirTag'));
    const info = el('div','','dirPlan');
    info.append(el('p',plan(d)));
    if (d.exposure) {
      const name = d.symbol.startsWith('SOX') ? tr('半导体','Semiconductors') : tr('纳指 100','Nasdaq-100');
      const side = label(d.exposure.bias);
      const note = d.exposure.inverse ? tr('反向 ETF','Inverse ETF') : tr('正向 ETF','Bull ETF');
      const line = [note,name+' '+side];
      if (d.symbol!==d.exposure.compare) line.push(tr('对照 ','Compare ')+d.exposure.compare);
      info.append(el('p',line.join(' · '),'hint'));
    }
    const quote = el('div','','dirQuote');
    if (d.asOf) {
      const prefix = d.basis === 'contract' ? tr('合约中间价','Perp midpoint') : basis(d.basis);
      const tick = el('div',prefix+'  '+price(d.price)+' ');
      if (valid(d.change)) tick.append(el('b',pct(d.change),direction(d.change)));
      quote.append(tick,el('p',d.source+' · '+when(d.asOf),'hint'));
      if (valid(d.thirty)) {
        const stamp = d.tapeEnd ? et.format(d.tapeEnd*1000)+' ET · ' : '';
        quote.append(el('p',stamp+'5m '+pct(d.five)+' · 30m '+pct(d.thirty),'hint'));
      }
    } else {
      quote.append(el('p',tr('检查于 ','Checked ')+when(d.now),'hint'));
    }
    result.append(lead,info,quote);
    if (d.basis === 'contract') {
      result.append(el('p',tr('周末永续合约相对合约前值，仅作情绪参考。不可当作美股报价或挂单价。',
                              'Weekend perpetual vs its own reference. Sentiment only. Do not use as a stock quote or order price.'),'dirNotice warn'));
    }
    const row = (title,value) => {
      const line = el('div','');
      line.append(el('b',title),el('span',value));
      evidence.append(line);
    };
    const a = d.daily, f = d.frame;
    if (a) row(tr('日线 ','Daily ')+a.day, label(a.bias)+' · '+tr('收盘 ','Close ')+price(a.close)+
               ' · EMA10 / 21  '+price(a.fast)+' / '+price(a.slow)+' · '+tr('高 / 低 ','H / L ')+price(a.high)+' / '+price(a.low));
    if (f) {
      if (f.quarters.length) row('15m · '+when(f.quarterEnd),
        tr('高 ','High ')+f.quarters.map(b=>price(b[1])).join(' → ')+' · '+tr('低 ','Low ')+f.quarters.map(b=>price(b[2])).join(' → '));
      row('5m · '+when(f.end), price(f.bar[0])+' → '+price(f.price)+' · VWAP '+price(f.vwap)+' · '+tr('量比 ','RVOL ')+fmt(f.ratio)+'×');
      if (f.proxy) row(f.proxy+' / QQQ',tr('板块相对强弱，按标的方向折算 ','Sector lead adjusted for exposure ')+signed(f.lead)+tr(' 个百分点',' pp'));
      for (const side of ['long','short']) {
        const rule = f[side];
        row(side==='long'?tr('多头条件','Long checks'):tr('空头条件','Short checks'),
            (valid(rule.level)?tr('关口 ','Level ')+price(rule.level)+' · ':'')+
            (rule.why.map(reason).join(' · ') || tr('多周期通过','Multi-timeframe checks passed')));
      }
    }
    if (['observe','counter','flat'].includes(d.state)) row(basis(d.basis)+' · '+when(d.tapeEnd || d.asOf),
        '5m '+pct(d.five)+(d.basis==='contract'?' · 15m '+pct(d.fifteen):'')+
        ' · 30m '+pct(d.thirty)+(valid(d.thirty)?'':tr(' · 暂无半小时对照',' · No 30m comparison')));
    if (d.phase !== 'regular') row(tr('下次常规开盘','Next regular open'),when(d.nextOpen));
    $('dirMethod').textContent = tr(
      '盘外涨跌幅达到 ±0.5% 才标方向，近 30 分钟反向时提示反弹或回落。常规盘按 15 分钟结构和 VWAP 定方向，回踩或反抽区还需通过 v42 的日线、5 分钟量价及适用的板块检查。报价可能延迟，未核实可借券。仅供观察，不改现金计划。',
      'Off-hours bias requires a move of at least 0.5%. An opposing 30m move flags a rebound or pullback. Regular bias uses 15m structure and VWAP. A retest also requires v42 daily, 5m volume and price checks plus applicable sector checks. Quotes may lag. Borrow availability is unknown. The cash plan is unchanged.');
  }
  function choose(value) {
    const match = value.trim();
    if (!match) return;
    active = match;
    current = null;
    failure = '';
    draw();
    refresh(true);
  }
  async function refresh(manual = false) {
    clearTimeout(timer);
    timer = null;
    if (document.hidden || !active || (!manual && $('direction').classList.contains('off'))) return;
    pending?.abort();
    const request = new AbortController();
    pending = request;
    const timeout = setTimeout(()=>request.abort(),25000);
    try {
      const r = await fetch('api/direction?q='+encodeURIComponent(active), {signal:request.signal,cache:'no-store'});
      const d = await r.json();
      if (pending!==request) return;
      if (!r.ok || !d.symbol) throw new Error(d.error || 'fetch');
      current = d;
      active = d.symbol;
      failure = '';
      if (manual) {
        const target = new URL(location.href);
        target.searchParams.set('ask',active);
        history.replaceState(history.state,'',target);
      }
    } catch (err) {
      if (pending!==request) return;
      current = null;
      failure = err.message==='oneSymbol'?'oneSymbol':'fetch';
      if (failure==='oneSymbol') active = '';
    } finally {
      clearTimeout(timeout);
      if (pending===request) {
        pending = null;
        draw();
        if (active) timer = setTimeout(refresh, current?.phase==='closed' ? 30000 : 15000);
      }
    }
  }
  function labels() {
    text('dirTitle',tr('个股多空','Long or short?'));
    text('dirAsk',tr('查方向','Check'));
    text('dirSummary',tr('判断依据与失效条件','Evidence and invalidation'));
    query.placeholder = tr('例如 MU 现在做多还是做空？','e.g. MU long or short?');
    query.setAttribute('aria-label',tr('美股代码或问题','US ticker or question'));
    draw();
  }
  function selectedPick(){
    const btn = $('dirCurrent');
    btn.hidden = !selected || ['SOXL','SOXS','MU'].includes(selected);
    btn.textContent = selected;
  }
  $('dirForm').addEventListener('submit',e=>{e.preventDefault();choose(query.value);});
  $('dirPicks').addEventListener('click',e=>{
    const b=e.target.closest('button');
    if (b) {query.value=b.textContent; choose(query.value);}
  });
  document.addEventListener('kantulanguage',labels);
  for (const type of ['boardrender','watchchange']) document.addEventListener(type,selectedPick);
  document.addEventListener('visibilitychange',()=>{ if (!document.hidden) {current=null; draw(); refresh();} });
  window.addEventListener('hashchange',()=>{if (location.hash==='#direction') refresh();});
  function resume() { if (!pending && !timer) refresh(); }
  $('partRows').addEventListener('change',resume);
  $('pickAll').addEventListener('click',resume);
  $('pickUsual').addEventListener('click',resume);
  labels();
  selectedPick();
  const initial = new URLSearchParams(location.search).get('ask');
  active = initial || selected || 'SOXL';
  if (initial) query.value = initial;
  refresh();
})();
