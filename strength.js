'use strict';

(() => {
  const clock=t=>t ? et.format(t*1000) : '—';
  const node=(tag,value,cls='')=>{
    const el=document.createElement(tag);
    el.textContent=value;
    el.className=cls;
    return el;
  };
  const states={
    observe:'观察', missing:'分钟线缺失', priorMissing:'昨日分钟线不完整', outside:'风险距离不符',
    dip:'等回踩昨收', reclaim:'等站回昨收和 VWAP', expired:'确认窗口已过', invalid:'原支撑已破',
    extended:'已冲过目标', delay:'收复确认，等待一根', cancelled:'等待时越界，已撤销',
    waiting:'等回踩限价', missed:'未成交', tracking:'回放持仓中', time:'回放到期', stopped:'回放止损', target:'回放止盈'
  };
  const filter=$('lsFilter'), search=$('lsSearch'), history=$('lsHistory');
  let data, version, sector='', limit=30, loading=false, retry=0, ticket=0;

  function planNote(q) {
    if (!q) return '';
    const plan=q.plan;
    return (states[q.state]||'')+(plan?` · 收复 ${fmt(plan.ref)} / 失效 ${fmt(plan.stop)}`:'');
  }

  function card(p,r,q) {
    const box=node('article','','lsCard'), head=node('div','','lsHead');
    const watched=board?.quotes.some(item=>item.symbol===r.symbol);
    const name=node(watched?'button':'a',r.symbol);
    if (watched) {
      name.title='打开自选图表';
      name.onclick=()=>showChart(r.symbol);
    } else {
      name.title='在 TradingView 查看 '+r.symbol;
      name.href='https://www.tradingview.com/chart/?symbol='+encodeURIComponent(r.symbol);
      name.target='_blank';
      name.rel='noopener noreferrer';
    }
    head.append(name,node('span',p.reason,'lsReason'),node('strong',pct(r.change),direction(r.change)));
    const sub=node('div',`${r.sector} · ${fmt(r.price)} · ${clock(r.stamp)}`,'lsSub');
    const comparison=valid(r.edge)?`较行业 ${signed(r.edge)} 点`:`较 QQQ ${signed(r.vsQQQ)} 点`;
    const why=p.reason==='盘中翻红'?'盘中最低 '+pct(r.dayLow):p.reason==='回升延续'?`前两场 ${pct(r.older)} → ${pct(r.previous)}`:
      p.reason==='跌后回升'?`${r.previous<=-2?'上场':'连跌后，上场'} ${pct(r.previous)}`:
      p.reason==='领涨'?`全榜第 ${r.rank}`:`连跌 ${r.falls} 场 · 低 ${fmt(r.low)}`;
    box.append(head,sub,node('div',why+' · '+comparison));
    if (q?.end) {
      const chart=node('div','','lsChart');
      chart.append(node('span','5 分 '+pct(q.five),direction(q.five)),
        node('span','15 分 '+pct(q.quarter),direction(q.quarter)));
      if (valid(q.volume)) chart.append(node('span','量 '+fmt(q.volume)+'×'));
      const above=q.last>=q.vwap;
      box.append(chart,node('div',`${clock(q.end)} 收 ${fmt(q.last)} · ${above?'高于':'低于'} VWAP ${fmt(q.vwap)}`));
      const state=q.state!=='observe'?planNote(q):
        (r.drop?'尚在观察 · ':above?'均价上方 · ':'均价下方 · ')+'日内低点 '+fmt(q.low??r.low);
      box.append(node('div',state,'lsSub'));
    } else box.append(node('div',q?'分钟线缺失，暂不判断':'等待分钟线复核','lsSub'));
    return box;
  }

  function browse() {
    if (!data?.rows) return;
    const key=filter.value, query=search.value.trim().toUpperCase().replace('.','-');
    const tests={
      rebound:r=>r.priorDrop&&r.change>0, second:r=>r.second&&r.change>0,
      drop:r=>r.drop, intraday:r=>r.recovered, review:r=>data.review?.[r.symbol],
      week:r=>valid(r.week), edge:r=>valid(r.edge), watch:r=>r.watch, lag:r=>r.lag
    };
    const sort=r=>key==='week'||key==='edge'?r[key]:key==='drop'?-r.change:r.change;
    const rows=data.rows.filter(r=>{
      if (query) return r.symbol.includes(query);
      if (sector&&r.sector!==sector) return false;
      if (key!=='lag'&&key!=='watch'&&(!r.stock||r.lag)) return false;
      return !tests[key]||tests[key](r);
    }).sort((a,b)=>sort(b)-sort(a)||a.symbol.localeCompare(b.symbol));
    text('lsTotal',(query?'跨行业搜索 · ':'')+rows.length+' 只');
    $('lsRows').replaceChildren(...rows.slice(0,limit).map(r=>{
      const tr=node('tr',''), name=node('th',r.symbol+(r.watch?' ★':''));
      name.append(node('small',r.sector));
      const price=node('td',fmt(r.price));
      price.append(node('small',clock(r.stamp)+(r.lag?' 延迟':'')));
      tr.append(name,price,...[r.change,r.dayLow,r.previous,r.week].map(v=>node('td',pct(v),direction(v))),
        ...[r.edge,r.vsQQQ].map(v=>node('td',signed(v),direction(v))));
      const label=r.lag?'延迟，不排名':r.drop?'急跌观察':r.priorDrop&&r.change>0?'跌后回升':r.second&&r.change>0?'回升延续':'—';
      tr.append(node('td',planNote(data.review?.[r.symbol])||label));
      return tr;
    }));
    $('lsMore').hidden=rows.length<=limit;
  }

  function sectors() {
    const buttons=[{name:'',label:'全部行业'},...data.sectors].map(s=>{
      const btn=node('button',s.label||s.name+' '+pct(s.median));
      btn.setAttribute('aria-pressed',String(sector===s.name));
      if (s.n) btn.title=`${s.up} / ${s.n} 只上涨`;
      btn.onclick=()=>{ sector=s.name; search.value=''; limit=30; sectors(); browse(); };
      return btn;
    });
    $('lsSectors').replaceChildren(...buttons);
  }

  function render() {
    const warnings=[data.error];
    if (!data.rows) {
      text('lsStatus',data.error||'首轮扫描中，正在等常规盘数据。');
      text('lsCount','等待数据');
      $('lsPicks').replaceChildren();
      return;
    }
    const prior=history.value;
    history.replaceChildren(new Option('最新一轮', '0'),...data.history.map(h=>
      new Option(h.day.slice(5)+' '+clock(h.updated)+' '+h.kind,String(h.slot))));
    history.value=prior;
    const old=prior!=='0';
    if (old) warnings.push('历史快照，仅供回看');
    if (!old&&data.behind) warnings.push('本轮尚未完成，保留上次快照');
    if (data.missed.length) warnings.push('漏扫 '+data.missed.map(clock).join('、'));
    warnings.push(...data.warnings);
    text('lsWarning',warnings.filter(Boolean).join(' · '));
    $('lsWarning').hidden=!$('lsWarning').textContent;
    text('lsTime',`${data.day} · ${clock(data.updated)} 美东${data.kind}`);
    text('lsCount',`${data.stockCount} 只股票入榜`);
    text('lsNext',`下一轮 ${etDay.format(data.next*1000)} ${clock(data.next)} 美东 · ${localFull.format(data.next*1000)} 本地`);
    const reclaimed=data.recovered?.length?'　|　盘中翻红 '+data.recovered.slice(0,4).join('、'):'';
    text('lsStatus',`急跌观察 ${data.drops} 只 · 跌后回升 ${data.recovery} 只${reclaimed}　|　领涨 ${data.leaders.slice(0,5).join('、')||'暂无'}`);
    const rows=new Map(data.rows.map(r=>[r.symbol,r]));
    $('lsGroups').replaceChildren(...data.sectors.map(g=>{
      const tr=node('tr','');
      tr.append(node('th',g.name),node('td',g.up+' / '+g.n),node('td',pct(g.median),direction(g.median)));
      for (const sym of [g.leader,g.reversal,g.selloff]) {
        const r=rows.get(sym);
        tr.append(node('td',r?sym+' '+pct(r.change):'—',direction(r?.change)));
      }
      return tr;
    }));
    const changes=(items,title)=>items?.length?title+' '+items.map(p=>p.symbol+' '+pct(p.move)).join('，'):'';
    text('lsSince',[changes(data.lastPicks,'上轮候选至本轮'),changes(data.carry,'昨收候选至本轮')].filter(Boolean).join('。'));
    $('lsSince').hidden=!$('lsSince').textContent;
    $('lsReview').hidden=!data.firstSeen?.length;
    $('lsOutcomes').replaceChildren(...(data.firstSeen||[]).map(p=>{
      const tr=node('tr','');
      tr.append(node('th',p.symbol),node('td',clock(p.since)),node('td',p.reason),
        node('td',fmt(p.price)),node('td',fmt(p.mark)),node('td',pct(p.move),direction(p.move)));
      return tr;
    }));
    $('lsPicks').replaceChildren(...data.picks.map(p=>card(p,rows.get(p.symbol),data.review?.[p.symbol])));
    const tracking=data.examined?`分钟复核 ${data.complete}/${data.planned} · ${clock(data.examined)}`:'分钟复核中';
    text('lsInfo',`Yahoo 常规盘快照，可能延迟。扫描 ${data.requested} 个代码，延迟 ${data.late}，缺报 ${data.missing.length}。${tracking}。候选供比较，回放不计实盘盈亏。`);
    text('lsMissing',data.missing.length?'无有效报价或缺昨收的代码　'+data.missing.join('、'):'本轮无缺报。');
    sectors();
    browse();
  }

  async function loadStrength(force=false) {
    if (!force&&(loading||history.value!=='0'||(version&&board?.strengthAt===version)||Date.now()<retry)) return;
    const id=++ticket;
    loading=true;
    try {
      const response=await fetch('/api/strength?slot='+history.value,{cache:'no-store'});
      if (!response.ok) throw Error();
      const incoming=await response.json();
      if (ticket!==id) return;
      data=incoming;
      render();
      version=data.version;
      retry=0;
    } catch {
      if (ticket!==id) return;
      text('lsWarning','扫描服务暂不可用，原有快照可能已过期。');
      $('lsWarning').hidden=false;
      version=0;
      retry=Date.now()+30000;
    } finally {
      if (ticket===id) loading=false;
    }
  }
  history.onchange=()=>loadStrength(true);
  filter.onchange=()=>{ limit=30; search.value=''; browse(); };
  search.oninput=()=>{ limit=30; browse(); };
  $('lsMore').onclick=()=>{ limit+=30; browse(); };
  for (const name of ['watchchange','boardrender']) document.addEventListener(name,()=>loadStrength());
  setInterval(()=>{ if (!document.hidden&&history.value==='0') loadStrength(true); },120000);
  loadStrength();
})();
