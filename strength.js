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
  const patterns={trend:'强势延续',failed:'冲高转弱',mixed:'方向未明',forming:'等待 15 分钟线'};
  let study, expanded=false;
  const precision=x=>valid(x)?(x>0?'+':'')+x.toFixed(3)+'%':'—';
  function showStudy() {
    if (!study) return;
    const period=$('spPeriod').value, cost=$('spCost').value, r=study.records;
    const baseline=r['all.chase'].full, tail=r['tail.chase'].full.short;
    text('spVerdict',`先观察。5 分钟收线首次较昨收涨至少 5% 后，扣 0.20% 的 ${baseline.n} 笔回放，追多平均 ${precision(baseline.long.avg)}，做空 ${precision(baseline.short.avg)}。尾盘做空逐笔 ${precision(tail.avg)}，按日期等权 ${precision(tail.daily)}。`);
    text('spSource',`${study.first} 至 ${study.last} · ${study.read} 只固定样本，${study.days} 个交易日。表内均为同价进出的单笔收益，不代表单只股票或账户表现。`);
    const labels={'all.chase':'5 分收涨 ≥5%','all.trend':'强势延续','all.failed':'冲高转弱',
      'all.volume':'强势延续且放量','all.reclaim':'收回均价并破前高','all.reject':'跌破均价并破前低',
      'open.chase':'开盘 · 收涨 ≥5%','day.chase':'盘中 · 收涨 ≥5%','tail.chase':'尾盘 · 收涨 ≥5%',
      'open.failed':'开盘 · 冲高转弱','day.failed':'盘中 · 冲高转弱','tail.failed':'尾盘 · 冲高转弱'};
    $('spStudy').replaceChildren(...Object.entries(labels).map(([k,label])=>{
      const x=r[k][period], row=node('tr',''), extra=cost==='stress' ? .2 : 0;
      row.append(node('th',label),node('td',x.n+' / '+(x.days||0)));
      for (const side of [x.long,x.short]) {
        row.append(node('td',side?fmt(extra?side.stressWin:side.win)+'%':'—'),
          node('td',precision(side?.[cost]),direction(side?.[cost])));
      }
      row.append(node('td',x.n?precision(x.long.daily-extra)+' / '+precision(x.short.daily-extra):'—'));
      return row;
    }));
  }
  $('spPeriod').onchange=showStudy;
  $('spCost').onchange=showStudy;
  fetch('/surge-results.json').then(response=>response.json()).then(x=>{study=x;showStudy();})
    .catch(()=>text('spVerdict','历史回放暂不可用，先观察。'));
  $('spExpand').onclick=()=>{
    expanded=!expanded;
    showSurges(new Map(data.rows.map(r=>[r.symbol,r])));
  };
  const jumped=r=>r.high&&r.close&&r.high>=r.close*1.05-1e-8;
  filter.add(new Option('急涨和冲高回落','spike'));
  $('spAll').onclick=()=>{
    $('lsBrowse').open=true;
    sector=''; search.value=''; limit=30; filter.value='spike';
    sectors(); browse();
    filter.scrollIntoView({block:'center'});
  };
  function showSurges(rows) {
    const review=data.review||{}, book=data.surgeLog||[];
    const spikes=Object.entries(review).filter(([,q])=>q.surge)
      .sort((a,b)=>b[1].surge.change-a[1].surge.change);
    const count=data.rows.filter(r=>r.stock&&!r.lag&&jumped(r)).length;
    text('spSummary',`扫描时 ${count} 只触及 5% · ${spikes.length} 只已核对分钟走势 · 美东 ${clock(data.examined)}`);
    const top=new Map();
    for (const kind of ['trend','failed','mixed','forming']) {
      const first=spikes.find(([,q])=>q.surge.pattern===kind);
      if (first) top.set(...first);
    }
    for (const [sym,q] of spikes) top.set(sym,q);
    $('spExpand').hidden=top.size<=3;
    $('spExpand').setAttribute('aria-expanded',String(expanded));
    text('spExpand',expanded?'收起':'查看全部 '+top.size+' 只分钟分析');
    $('spRows').replaceChildren(...Array.from(top).slice(0,expanded?top.size:3).map(([sym,q])=>{
      const s=q.surge, box=node('article','','lsCard'), head=node('div','','lsHead');
      const late=s.section==='late';
      head.append(node('b',sym),node('span',patterns[s.pattern],'lsReason'),node('strong',pct(s.change),direction(s.change)));
      const sub=node('div',`${rows.get(sym)?.sector||''} · ${clock(s.end)} 收 ${fmt(q.last)} · VWAP ${fmt(q.vwap)}`,'lsSub');
      const setup=node('div',`日高 ${fmt(q.high)}（${pct(s.peak)}）· 回撤 ${pct(s.retreat)}`);
      const chart=node('div','','lsChart');
      chart.append(node('span','5 分 '+pct(q.five),direction(q.five)),node('span','15 分 '+pct(q.quarter),direction(q.quarter)),
        node('span',valid(q.volume)?'量 '+fmt(q.volume)+'×':'量比待定'));
      const note=late?'临近或已经收市，只观察':s.pattern==='trend'?'走势偏多 · 跌回均价下方需重评':s.pattern==='failed'?'走势偏空 · 收回均价需重评':'等待量价确认';
      box.append(head,sub,setup,chart,node('div',note,'lsSub'));
      return box;
    }));
    text('spRecord',`首次观察 ${book.length} 条 · 已完成 ${book.filter(x=>x.status==='done').length} 条`);
    $('spLog').replaceChildren(...book.map(x=>{
      const tr=node('tr','');
      tr.append(node('th',x.symbol),node('td',patterns[x.pattern]),node('td',clock(x.end)),
        node('td',clock(x.entry)+'–'+clock(x.exit)));
      for (const v of [x.long,x.short]) tr.append(node('td',x.status==='done'?pct(v):x.status==='missing'?'缺数据':'等待',direction(v)));
      return tr;
    }));
  }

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
      drop:r=>r.drop, intraday:r=>r.recovered, review:r=>data.review?.[r.symbol], spike:jumped,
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
      const s=data.review?.[r.symbol]?.surge;
      tr.append(node('td',s?patterns[s.pattern]:key==='spike'?'日高 '+fmt(r.high)+' · 待核对':planNote(data.review?.[r.symbol])||label));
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
    window.KantuLuk?.update(data, history.value !== '0');
    window.KantuLab?.market(data, history.value !== '0');
    const warnings=[data.error];
    if (!data.rows) {
      text('lsStatus',data.error||'首轮扫描中，正在等常规盘数据。');
      text('lsCount','等待数据');
      $('lsPicks').replaceChildren();
      $('lsMovers').replaceChildren();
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
    $('lsMovers').replaceChildren(...['up','down'].map(side=>{
      const line=node('div','');
      line.append(node('b',side==='up'?'涨幅前三':'跌幅前三'));
      for (const symbol of data.movers?.[side]||[]) {
        const q=rows.get(symbol);
        if (q && !q.lag) line.append(node('span',symbol+' '+pct(q.change),direction(q.change)));
      }
      return line;
    }),node('small','异动观察 · 不受六只精选和板块名额限制，不代表入场。'));
    showSurges(rows);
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
