// Closed-candle research only. The same observer serves the desktop and phone.
(() => {
  const clock = t => valid(t) ? et.format(t*1000) : '—';
  const grade = b => ({up:'偏强', down:'偏弱', mixed:'分歧'}[b] || '不足');
  const fmtPct = n => valid(n) ? pct(n*100) : '—';
  const element = (tag, label, style='') => {
    const node = document.createElement(tag);
    node.className = style;
    node.textContent = label;
    return node;
  };
  const cell = (label, value, note, style='') => {
    const box = element('div','');
    box.append(element('span',label,'hint'),element('b',value,style),element('small',note,'hint'));
    return box;
  };
  let view, chosen='', loading=false, interrupted=false;
  const state = {waiting:'等回踩', filled:'模拟成交 · 待次开', done:'已结算', skipped:'不参与',
    missed:'到期未成交', missing:'数据不全', review:'补录，仅复盘'};
  function paused() {
    return offline || interrupted || !view?.rows || view.warning || !board?.clock.open ||
      board.clock.day!==view.day || Date.now()/1000-view.end>420;
  }
  function status() {
    const disconnected = offline || interrupted;
    const missing=view?.rows?.filter(r=>r.error).length;
    const message = disconnected ? '连接中断 · 缓存回看' : view?.warning || (!view?.rows ? '正在读取多周期行情' :
      !board?.clock.open ? '常规盘外 · 收线回看' : paused() ? '数据延迟 · 暂停确认' :
      missing?'5 分钟更新 · '+missing+' 只缺行情':'5 分钟更新 · 只记录');
    text('pfState',message);
    $('pfState').className = 'pill'+(disconnected || view?.warning || (board?.clock.open && paused()) ? ' warn':' match');
  }
  function renderSectors(){
    $('pfSectors').replaceChildren(...view.sectors.map(s=>{
      const button=element('button','');
      button.type='button';
      button.dataset.sector=s.symbol;
      button.setAttribute('aria-pressed',String($('pfPool').value===s.symbol));
      button.append(element('span',s.name+' · '+s.symbol),element('b',valid(s.lead)?signed(s.lead)+' 点':'—',direction(s.lead)),
        element('small',valid(s.change)?'较前收 '+pct(s.change):'缺同刻行情','hint'));
      return button;
    }));
  }
  function detail(row) {
    $('pfDetail').hidden=!row;
    if (!row) return;
    const d=row.daily;
    $('pfChart').hidden=offline || !board.quotes.some(q=>q.symbol===row.symbol);
    text('pfHeading',row.symbol+'　'+fmt(row.price));
    text('pfAsOf',(row.error?'等待美东 ':'美东收线 ')+clock(row.end)+' · 行情 '+clock(row.stamp));
    const saved=view.records.find(r=>r.group==='pair' && r.day===view.day && r.symbol===row.symbol);
    const ref=row.original;
    let note=row.inverse ? '反向基金，板块分数按反向计算。' : '';
    if (ref) {
      note += 'v41 '+(valid(ref.level)?'触发价 '+fmt(ref.level):'等待开盘价');
      if (ref.hit) {
        note += ' · '+clock(ref.hit)+' 触价 · '+clock(ref.detected)+' 记录';
        note += '　'+(saved ? state[saved.state]+(saved.why.length?' · '+saved.why[0]:''):'等完整收线');
      } else note += ' · 未触发';
    }
    text('pfBase',[row.error,note].filter(Boolean).join('　'));
    $('pfBase').hidden=!row.error && !note;
    $('pfBase').className=row.error || saved?.state==='review'?'warn':'';
    const parts=row.quarters || [];
    const [a,b]=parts;
    const change=(next,prior)=>next>prior?'抬高':next<prior?'降低':'持平';
    const structure=b?'高点'+change(b[1],a[1])+' · 低点'+change(b[2],a[2]):'等待两根收线';
    const cluster=row.proxy?row.proxy+(valid(row.lead)?' '+signed(row.lead)+' 点':' 暂缺'):'无板块映射';
    const volume=valid(row.ratio)?row.ratio.toFixed(2)+'×':'—';
    $('pfFacts').replaceChildren(
      cell('日线 · 前收 '+fmt(d.prev),grade(d.bias),'EMA10 / 21　'+fmt(d.fast)+' / '+fmt(d.slow)),
      cell('15 分钟 · '+clock(row.quarterEnd),structure,b?'高 '+fmt(a[1])+' → '+fmt(b[1])+'　低 '+fmt(a[2])+' → '+fmt(b[2]):'最早 10:00'),
      cell('5 分钟 · 量比 '+volume,row.bar?fmt(row.bar[0])+' → '+fmt(row.bar[3]):'—',
        row.bar?'高 '+fmt(row.bar[1])+'　低 '+fmt(row.bar[2]):'等待报价'),
      cell('常规盘 VWAP',fmt(row.vwap),cluster+(row.inverse?'（反向）':''))
    );
    $('pfSides').replaceChildren();
    if (row.error) return;
    for (const side of ['long','short']) {
      const long=side==='long', r=row[side];
      const headline={inside:long?'未突破':'未跌破',held:long?'已站上':'已跌破',failed:long?'突破失败':'跌破失败',
        lost:long?'突破后失守':'跌破后收回',wait:'等待区间'}[r.status];
      const card=element('div','');
      const track=element('div','','pfTrack'), stripe=element('i','','');
      stripe.style.width=r.score+'%';
      track.append(stripe);
      card.append(element('b',(long?'多':'空')+' '+r.score+' 分　'+headline+' '+fmt(r.lost ?? r.level)),track);
      const logged=view.records.find(t=>t.day===view.day && t.group==='scan' && t.symbol===row.symbol && t.side===side);
      if (logged) {
        const pending=logged.state==='waiting' && (paused() || Date.now()/1000>=logged.expires);
        card.append(element('p',clock(logged.end)+' 已记录 · '+(pending?'等待行情核对':state[logged.state])+
          ' · 模拟限价 '+fmt(logged.limit)));
        card.append(element('small','记录区间 '+logged.zone.map(fmt).join('–')+' · '+clock(logged.active)+'–'+clock(logged.expires),'hint'));
      }
      card.append(element('p',r.why.length?r.why.join(' · '):
        logged?'本日该方向只记首次。':paused()?'仅回看，不产生新记录。':'条件吻合，未生成新记录。','hint'));
      $('pfSides').append(card);
    }
  }
  function renderList() {
    if (!view?.rows) return;
    const pool=$('pfPool').value, sort=$('pfSort').value;
    const watch=new Set(board.quotes.map(q=>q.symbol));
    const rows=view.rows.filter(r=>pool==='all' || (pool==='watch'?watch.has(r.symbol):
      pool==='original'?r.original || ['SOXL','LABU'].includes(r.symbol):r.proxy===pool));
    const rank=r=>sort==='ticker'?0:sort==='first'?(r.original?.hit?3:r.original?2:['SOXL','LABU'].includes(r.symbol)?1:0):
      r[sort]?.score ?? -1;
    rows.sort((a,b)=>rank(b)-rank(a) || (sort==='first'?0:a.symbol.localeCompare(b.symbol)));
    const row=rows.find(r=>r.symbol===chosen) || rows[0];
    chosen=row?.symbol;
    text('pfCount',rows.length+' 只');
    const list=$('pfList');
    const scroll=list.scrollTop;
    list.replaceChildren(...rows.map(r=>{
      const btn=element('button','','pfLine');
      btn.type='button';
      btn.dataset.symbol=r.symbol;
      btn.setAttribute('aria-pressed',String(r===row));
      const veto=r.short?.score===75 && r.short.why.length===1 && r.short.why[0]==='日线方向不符';
      const signal=r.long?.limit?'多确认':r.short?.limit?'空确认':veto?'日线拦截':null;
      const failure=['failed','lost'].includes(r.long?.status)?'冲高失守':['failed','lost'].includes(r.short?.status)?'下破收回':'观察中';
      btn.append(element('b',r.symbol),element('small',grade(r.daily.bias),'hint'),
        element('span',r.long?.score ?? '—','up'),element('span',r.short?.score ?? '—','down'),
        element('small',r.error?'行情不足':signal || failure,r.error?'warn':'hint'));
      return btn;
    }));
    list.scrollTop=scroll;
    detail(row);
    renderSectors();
  }
  const wins=m=>m.n?(100*m.wins/m.n).toFixed(1)+'%':'—';
  function stats(){
    const s=view.stats;
    text('pfMatched','已完成 '+s.paired+' · 待结算 '+s.pending+' · 排除 '+s.excluded);
    $('pfResults').replaceChildren(...[['v41 触价',s.base],['v42 确认后限价',s.new]].map(([name,m])=>
      cell(name+' · '+m.n+' 笔成交','每次机会 '+fmtPct(m.per),'成交胜率 '+wins(m)+'　每笔 '+fmtPct(m.avg))));
    text('pfScan','独立扫描　'+[s.long,s.short].map((m,i)=>
      (i?'空':'多')+' '+m.signals+' 次信号，已结束 '+m.closed+' 次，'+m.n+' 笔成交，胜率 '+wins(m)+'，每笔 '+fmtPct(m.avg)+
      (m.missing?'，缺数据 '+m.missing+' 次':'')).join('　/　'));
  }
  function history(){
    const group=$('pfFilter').value;
    const matches=view.records.filter(r=>group==='all'||(group==='pair'?r.group==='pair':r.group==='scan' && r.side===group));
    text('pfTotal','最近 '+view.records.length+' 条中有 '+matches.length+' 条符合');
    const box=$('pfRecords');
    box.replaceChildren(...matches.map(r=>{
      const line=element('div','','pfRecord');
      const pair=r.group==='pair';
      const main=element('div','');
      main.append(element('b',r.symbol+' · '+(pair?'对照':r.side==='long'?'多':'空')),
        element('small',r.day.slice(5)+'　'+clock(r.end),'hint'));
      const body=element('div','');
      const info=[];
      if (pair) info.push('v41 '+clock(r.hit)+' 触价 '+fmt(r.base)+' · '+clock(r.detected)+' 记录');
      if (r.first) info.push(clock(r.first.end)+' 首次确认 '+fmt(r.first.price)+' / VWAP '+fmt(r.first.vwap));
      if (valid(r.limit)) info.push('限价 '+fmt(r.limit)+' · '+clock(r.active)+'–'+clock(r.expires));
      if (r.filled) info.push(clock(r.filled)+' 所在5分钟模拟成交 '+fmt(r.paid));
      if (r.sold) info.push('次开 '+fmt(r.sold));
      body.append(element('span',info.join('　')),element('small',[r.notice,...r.why].filter(Boolean).join(' · '),'hint'));
      const end=element('div','');
      const stale=r.state==='waiting' && (paused() || Date.now()/1000>=r.expires);
      end.append(element('b',stale?'待核对':state[r.state],['review','missing'].includes(r.state)?'warn':''));
      if (valid(r.baseNet)) end.append(element('small','v41 '+fmtPct(r.baseNet)+'　v42 '+fmtPct(r.net ?? 0),'hint'));
      else if (valid(r.net)) end.append(element('small',fmtPct(r.net),'hint'));
      line.append(main,body,end);
      return line;
    }));
    if (!matches.length) box.append(element('span','还没有这类记录。收盘前未成交或缺行情会分开标记。','hint'));
  }
  async function sync(){
    status();
    if (offline || !valid(board?.parallelAt) || loading || (!interrupted && view?.updated===board.parallelAt)) return;
    loading=true;
    try {
      const response=await fetch('/api/parallel',{cache:'no-store',signal:AbortSignal.timeout(10000)});
      if (!response.ok) throw Error();
      view=await response.json();
      interrupted=false;
      $('pfContent').hidden=!view.rows;
      if (!view.rows) return;
      text('pfStamp','美东 '+view.day+'　'+clock(view.end)+' 收线 · '+clock(view.updated)+' 采集 · Yahoo Finance');
      renderList();
      stats();
      history();
    } catch {
      interrupted=true;
    } finally {
      loading=false;
      status();
    }
  }
  function filter(){
    chosen='';
    $('pfList').scrollTop=0;
    renderList();
  }
  $('pfList').onclick=e=>{
    const btn=e.target.closest('button');
    if (!btn) return;
    chosen=btn.dataset.symbol;
    for(const el of $('pfList').children) el.setAttribute('aria-pressed',String(el===btn));
    detail(view.rows.find(r=>r.symbol===chosen));
  };
  $('pfSectors').onclick=e=>{
    const k=e.target.closest('button')?.dataset.sector;
    if (!k) return;
    $('pfPool').value=$('pfPool').value===k?'all':k;
    filter();
  };
  $('pfFilter').onchange=history;
  $('pfChart').onclick=()=>showChart(chosen,'15');
  $('pfSort').onchange=$('pfPool').onchange=filter;
  document.addEventListener('boardrender',sync);
  document.addEventListener('watchchange',sync);
  if (board) sync();
})();
