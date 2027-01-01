(() => {
  'use strict';
  const el = id => document.getElementById(id);
  const select = el('briefHistory'), body = el('briefBody');
  const make = (name, value, style) => {
    const element = document.createElement(name);
    if (value !== undefined) element.textContent = value;
    if (style) element.className = style;
    return element;
  };
  const local = new Intl.DateTimeFormat('zh-CN', {timeZone:'Australia/Adelaide',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
  const eastern = new Intl.DateTimeFormat('zh-CN', {timeZone:'America/New_York',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
  const when = t => local.format(t*1000), et = t => eastern.format(t*1000);
  const price = n => Number.isFinite(n) ? n.toFixed(2) : '—';
  const pct = n => Number.isFinite(n) ? (n>0?'+':'')+price(n)+'%' : '—';
  const mul = n => Number.isFinite(n) ? price(n)+'×' : '—';
  const txt = (value,style='hint') => body.append(make('p',value,style));
  const states = {wait:'等收盘',buy:'模型触发',hold:'模型持有',sell:'模型退出',filled:'触及',expired:'过期',
    waiting:'等待',missed:'未触及',observe:'观察',sold:'已结',pending:'待结'};
  function table(headers, rows, title) {
    const wrap = make('div',undefined,'tableWrap'), grid = make('table'), head = grid.createTHead().insertRow();
    headers.split(' ').forEach(name=>head.append(make('th',name)));
    const lines=grid.createTBody();
    for (const row of rows) {
      const line=lines.insertRow();
      for (const value of row) {
        const cell=line.insertCell();
        cell.textContent=value??'—';
        if (typeof value==='string' && /^[+-][\d.]+%$/.test(value)) cell.className=value[0]==='+'?'up':'down';
      }
    }
    wrap.append(grid);
    if (!title) return body.append(wrap);
    const fold=make('details');
    fold.open=expanded.has(title);
    fold.append(make('summary',title),wrap);
    body.append(fold);
  }
  const expanded=new Set();
  let exported;
  function exportTable(r) {
    exported = r;
    const link=el('briefExport');
    if (link.href) URL.revokeObjectURL(link.href);
    link.hidden=!r;
    if (!r) return;
    const header='美东交易日 节点 阿德莱德采集时间 股票 美东报价 价格 涨跌% 上次至今% 上场涨跌% 成交额估计美元 额比 VWAP 15分 5分 末30分钟涨跌% 量差% 有效分钟 应有分钟'.split(' ');
    const data=Object.values(r.rows).map(q=>[r.day,r.title,when(r.started),q.symbol,et(q.asOf),q.price,q.change,
      q.since,q.lastChange,q.amount,q.ratio,q.vwap,q.fifteen,q.five,q.tail,q.pressure,q.minutes,q.expected]);
    const columns = KantuLang.en ? ['US trading day','Checkpoint','Collected in Adelaide','Ticker','Quote ET','Price','Change %','Since last %','Prior day %','Est. dollar volume','Volume ratio','VWAP','15 min','5 min','Last 30 min %','Volume imbalance %','Valid minutes','Expected minutes'] : header;
    const csv=[columns,...data].map(row=>row.map(v=>'"'+KantuLang.text(String(v??'')).replaceAll('"','""')+'"').join(',')).join('\r\n');
    link.href=URL.createObjectURL(new Blob(['\uFEFF',csv],{type:'text/csv;charset=utf-8'}));
    link.download='kantu-'+r.day+'-'+r.kind+'.csv';
  }
  function draw(report) {
    exportTable(report);
    expanded.clear();
    body.querySelectorAll('details[open] summary').forEach(x=>expanded.add(KantuLang.original(x)));
    body.replaceChildren();
    if (!report) return;
    const r=report, cash=r.cash, rows=r.rows, phase={close:'收盘',regular:'盘中',pre:'盘前',night:'夜盘',post:'盘后'}[r.phase];
    txt('美东交易日 '+r.day+' · '+r.title+' · '+phase+' · '+(r.late?'补扫':'按时启动')+' · 阿德莱德 '+when(r.started)+' 至 '+when(r.finished)+' · 有效 '+Object.keys(rows).length+'/'+r.requested);
    txt(r.preference,'briefLead');
    if (r.notes.length) txt(r.notes.join(' '));
    const groupHeader='板块 表现 涨跌 上涨 有效/全组 相对QQQ 领涨'+(r.previous?' 较上次 可比股数':'');
    const baseline=new Map((r.reference||[]).map(x=>[x.name,x]));
    table(groupHeader+(cash?' 成交额倍数 均价上方 尾盘30分':' 上场涨跌 上场额比'),
      r.themes.map(g=>[g.name,g.label,pct(g.change),g.up,g.n+'/'+g.total,pct(g.edge),g.leader,...(r.previous?[pct(g.since),g.compared]:[]),
        ...(cash?[mul(g.ratio),g.covered?g.above+'/'+g.covered:'—',pct(g.tail)]:[pct(baseline.get(g.name)?.change),mul(baseline.get(g.name)?.ratio)])]));
    txt('相对QQQ为涨跌幅之差。'+(cash?'均价上方按分钟数据估算。尾盘量差按最后 30 分钟上涨量减下跌量占比计算。':'盘外各股按自己的前收计算，不能沿用上一场的成交额。'));
    if (r.top.length) txt('本次样本领涨　'+r.top.map(s=>s+' '+pct(rows[s].change)).join('　'),'briefLead');
    if (r.kind==='close') txt('放量且守住均价，15 分钟和 5 分钟结构均抬升　'+(r.strong.join('、')||'没有完整证据')+'。只比较跨行业领涨前十，需成交额超 1 亿美元且达到 20 日均额 1.5 倍。仅供观察。');
    if (r.previous) txt('上次对照为'+r.previous.title+'，阿德莱德 '+when(r.previous.started)+'。板块变化仅统计两次都有有效报价的股票。');
    const order=[...new Set([...r.strong,...r.top,'ANT','MU','SNDK','STX','WDC','MRNA','NVDA','TSM','SMH','QQQ','CIBR',...r.watch,...Object.keys(rows)])];
    table('股票 价格 本场 较上次 美东报价'+(cash?' 成交额倍数 VWAP 15分 5分 尾盘30分 量差 有效分钟':' 上场涨跌'),
      order.filter(s=>rows[s]).map(s=>{
        const q=rows[s];
        return [s,price(q.price),pct(q.change),pct(q.since),et(q.asOf),...(cash?[mul(q.ratio),price(q.vwap),q.fifteen,q.five,pct(q.tail),pct(q.pressure),q.minutes?q.minutes+'/'+q.expected:'—']:[pct(q.lastChange)])];
      }),'逐股量价 · 自选和热门股');
    txt('跨行业常规盘基准 · 美东 '+r.base+' · '+r.broadCount+' 只，'+r.broadUp+' 只上涨。'+(cash?'':'与上方盘外快照分开。'));
    table('行业 中位涨跌 上涨/有效 代表 跌后回升 急跌',r.sectors.map(g=>[g.name,pct(g.median),g.up+'/'+g.n,g.leader,g.reversal,g.selloff]),'全部行业');
    const marked=r.firstSeen.filter(x=>Number.isFinite(x.move));
    if (marked.length) txt('首次上榜后至收盘　'+marked.filter(x=>x.move>0).length+'/'+marked.length+' 上涨，等权平均 '+pct(marked.reduce((total,x)=>total+x.move,0)/marked.length)+'。包含急跌观察，不代表交易胜率。');
    if (r.firstSeen.length) table('股票 首次入选 美东记录 上榜价 基准价 变化',r.firstSeen.map(x=>[x.symbol,x.reason,et(x.since),price(x.price),price(x.mark),pct(x.move)]),'上榜后的表现 · 非交易收益');
    if (r.audit?.rows.length) table('股票 策略 状态 方向 参考价 收盘 方向变化',r.audit.rows.map(x=>[x.symbol,x.label,(states[x.state]||x.state)+(x.late?' · 补录':''),x.side==='short'?'空':x.side==='long'?'多':'—',price(x.ref??x.level),price(x.close),pct(x.move)]),'常规盘信号复核 · 触及后至收盘，未扣费');
    else txt(r.audit?'本次未记录逐笔信号。':'本场逐笔记录尚未就绪。');
    const plan=r.plan;
    const next=plan.large[0]?.next||plan.dips[0]?.next;
    if (next) txt('急跌模型 · '+next+' · 个股新触发 '+(plan.large.filter(x=>x.action==='buy').map(x=>x.symbol).join('、')||(plan.large.length===20?'无':'数据未齐'))+' · '+plan.dips.map(x=>x.index+' '+(x.buyAt?'收盘 ≤ '+price(x.buyAt):states[x.action])).join('　'),'briefLead');
    if (plan.large.length) table('股票 模型 收盘 下一场收盘条件 还差',plan.large.map(x=>[x.symbol,states[x.action]||x.action,price(x.price),x.buyAt?'≤ '+price(x.buyAt):x.sellAbove?'> '+price(x.sellAbove)+' 看退出':'—',x.buyAt?pct(100*(x.buyAt/x.price-1)):'—']),'大公司急跌 · 持有仅表示模型状态');
    if (r.missing.length) {
      const fold=make('details');
      fold.append(make('summary','缺少有效报价 '+r.missing.length+' 只'),make('p',r.missing.join('、'),'hint'));
      body.append(fold);
    }
  }
  let request=0, last='';
  async function load() {
    const id=++request, slot=select.value;
    try {
      const res=await fetch('/api/briefings?slot='+slot,{cache:'no-store'});
      if (!res.ok) throw Error();
      const data=await res.json();
      if (request!==id) return;
      select.replaceChildren(new Option('最新快照','0'),...data.history.map(x=>new Option(x.day+' · '+x.title+(x.late?' · 补扫':''),x.slot)));
      select.value=slot;
      if (!select.value) select.value='0';
      el('briefSchedule').replaceChildren(...data.upcoming.map((x,i)=>{
        const tile=make('div');
        tile.append(make('small',i?'美东 '+x.day:'下次 · '+x.day),make('b',x.title),make('small',when(x.slot)+' 阿德莱德'));
        return tile;
      }));
      const wake={requested:'已请求接电唤醒',battery:'未接电，暂停唤醒',unavailable:'请保持电脑运行'};
      el('briefState').textContent=(data.busy?'正在采集 · '+data.busy.title:data.report?'可查 '+data.history.length+' 份快照 · 关闭网页后仍会扫描':'等候首份快照')+' · '+(wake[data.wake]||'正在检查唤醒状态');
      const note=[data.error,data.missed.length?'漏扫 · '+data.missed.map(x=>when(x.slot)).join('、'):''].filter(Boolean).join('　');
      el('briefNotice').hidden=!note;
      el('briefNotice').textContent=note;
      const key=data.report?.finished||0;
      if (last!==key) { draw(data.report); last=key; }
    } catch {
      if (request===id) el('briefState').textContent='定时复盘暂不可用，已有快照可能过期。';
    }
  }
  select.onchange=load;
  document.addEventListener('kantulanguage',()=>{if(exported) exportTable(exported);});
  document.addEventListener('visibilitychange',()=>{if(!document.hidden) load();});
  setInterval(()=>{if(!document.hidden) load();},30000);
  load();
})();
