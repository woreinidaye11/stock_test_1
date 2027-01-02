'use strict';

// Observations only. The regular scanner, daily reviews, and weekend contracts
// keep separate clocks. No page here writes to a watchlist or trading plan.
(() => {
  const tr = (zh, en) => window.KantuLang?.en ? en : zh;
  const make = (tag, content = '', cls = '') => {
    const e = document.createElement(tag);
    if (content instanceof Node) e.append(content);
    else e.textContent = content;
    e.className = cls;
    return e;
  };
  const hint = msg => make('p', msg, 'hint');
  const link = (label, url) => {
    const a = make('a',label);
    a.href = url;
    return a;
  };
  const sign = x => valid(x) ? (x>0?'+':'')+fmt(x) : '—';
  const percent = x => valid(x) ? fmt(x)+'%' : '—';
  const delta = (x, unit='%') => make('span', valid(x)?sign(x)+unit:'—', x>0?'labUp':x<0?'labDown':'');
  const pp = x => delta(x,'');
  const stamp = time => time ? new Intl.DateTimeFormat('en-US',{timeZone:ny,month:'2-digit',day:'2-digit',
    hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(time*1000)+' ET' : '—';
  const local = time => new Intl.DateTimeFormat('en-US',{month:'2-digit',day:'2-digit',
    hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(time*1000);
  function line(...children) {
    const el = make('div','','labLine');
    el.append(...children);
    return el;
  }
  function grid(...children) {
    const el = make('div','','labGrid');
    el.append(...children);
    return el;
  }
  function table(head, rows) {
    const holder = make('div','','labTable');
    const t = make('table'), header = t.createTHead().insertRow();
    head.forEach(h => header.append(make('th',h)));
    const body = t.createTBody();
    for (const row of rows) {
      const r = body.insertRow();
      row.forEach(x => r.append(make('td',x ?? '—')));
    }
    if (!rows.length) {
      const cell = body.insertRow().insertCell();
      cell.colSpan = head.length;
      cell.textContent = tr('暂无符合条件的数据','No eligible observations');
    }
    holder.append(t);
    return holder;
  }
  function button(label, active, click) {
    const b = make('button',label);
    b.type='button';
    b.setAttribute('aria-pressed',String(active));
    b.onclick=click;
    return b;
  }
  let news, scan, archive, audit, plans, alerts, selected=0, theme='存储', day='';
  const pulse = $('riskPulse');
  const adelaideTime = new Intl.DateTimeFormat('en-US',{timeZone:'Australia/Adelaide',month:'2-digit',day:'2-digit',
    hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
  function conflictCard(e,full) {
    const card=make('article','','labConflict');
    const time=t=>adelaideTime.format(t*1000);
    const label=e.corroborated ? tr('多家媒体报道','Multiple sources') : tr('单一来源 · 待核实','Single source · Unverified');
    const heading=tr(e.zh,e.en);
    const title=full ? make('strong',heading) : link(heading,'#marketNews');
    card.append(line(title,make('b',label,'warn')));
    const delay=Math.floor((e.seen-e.published)/60);
    card.append(hint(tr('阿德莱德 · 报道 ','Adelaide · Published ')+time(e.published)+tr(' · 本机首见 ',' · First seen ')+time(e.seen)+
      (delay>=15?tr(' · 延迟 ',' · Delay ')+delay+tr(' 分钟',' min'):'')+
      tr(' · 报道时间并非事发时间',' · Publication time only')));
    const refs=make('div','',full?'labSources':'labStory');
    for(const s of e.sources){
      const a=link(full?s.source+' · '+time(s.published)+' · '+s.title:s.source,s.link);
      a.title=s.title;
      a.target='_blank';
      a.rel='noopener noreferrer';
      refs.append(a);
    }
    card.append(refs);
    if(e.corroborated && alerts){
      const msg=alerts.rows.find(r=>r.key==='conflict-'+e.key+'-'+e.seen);
      const states={
        requested:tr('Claude 已提交','Requested via Claude'), new:tr('等待发送','Queued'),
        sent:tr('等待 Claude 回执','Awaiting Claude receipt'), failed:tr('发送失败','Failed'),
        unverified:tr('回执未确认','Unconfirmed'), suppressed:tr('Claude 未发出','Suppressed'),
        late:tr('已过时，未发送','Expired'), off:tr('提醒未开启','Alerts off')
      };
      const state=msg?states[msg.state]:alerts.conflict24h?tr('暂无发送记录','No dispatch recorded'):states.off;
      const a=link((state||msg?.stateText||'—')+(msg?.done?' · '+time(msg.done):'')+' ↗','#messages');
      a.className='labReceipt';
      card.append(a);
    }
    return card;
  }
  function drawNews() {
    if (news === undefined) return;
    const events=news?.events||[];
    $('conflictList')?.replaceChildren(...events.map(e=>conflictCard(e,true)));
    if (!news) {
      pulse.hidden=false;
      text('pulseState',tr('新闻与盘外行情连接中断，等待重试','News and extended data disconnected. Retrying.'));
      text('pulseNews','');
      $('pulseContent').replaceChildren();
      $('pulseMore').hidden=true;
      return;
    }
    const {phase, weekend:w, items, last, now, working, total} = news;
    const closed=phase==='closed';
    const conflicts=items.filter(i=>i.topic==='conflict' && i.region && now-i.published<12*3600);
    pulse.hidden=!closed && !conflicts.length && !events.length;
    if (pulse.hidden) return;
    text('pulseState',closed?tr('股票行情休市 · 上次收盘 ','Stock feed closed · Last close ')+news.closeDay:
      tr('近期地缘新闻 · 仅供参考','Recent conflict headlines · Context only'));
    text('pulseNews',tr('新闻与策略 ','News & strategy ')+(!working || now-last>420 ?
      tr('更新延迟','Delayed') : working+'/'+total+' · '+stamp(last))+' ↗');
    const box=$('pulseContent');
    box.replaceChildren(...events.map(e=>conflictCard(e,false)));
    for (const item of conflicts.slice(0,3)) {
      if(events.some(e=>e.sources.some(s=>s.link===item.link))) continue;
      const a=link(item.title,item.link);
      a.target='_blank';
      a.rel='noopener noreferrer';
      const row=make('div','','labStory');
      row.append(make('span',item.source+' · '+stamp(item.published),'hint'),a);
      box.append(row);
    }
    $('pulseMore').hidden=!closed || !w;
    if (!closed) return;
    box.append(hint(tr('本地时间 · 下次常规夜盘检查 ','Local time · Next overnight check ')+local(news.boundary)+
      tr('，常规开盘 ',' · Regular open ')+local(news.nextOpen)+
      tr('。未接入 IBKR 周末成交，请在券商核对买卖价及可交易时段。',' · No IBKR weekend feed. Check broker hours and bid/ask.')));
    if (!w) {
      box.append(make('strong',tr('暂无周末合约数据，无法判断即时方向。','Weekend data unavailable. Current direction unknown.')));
      return;
    }
    const status=w.stale?tr('过期 · 只供回看','Stale · History only'):tr('周末永续合约','Weekend perpetuals');
    const count=tr('个股合约下跌 ','Single-stock contracts down ')+w.down+'/'+w.count+
      tr(' · 中位数 ',' · Median ')+ (w.count?sign(w.median)+'%':'—');
    box.append(line(make('strong',status+' · '+stamp(w.asOf),w.stale?'warn':''),make('b',count)));
    const strip=make('div','','labStrip');
    for(const k of ['SP500','XYZ100','SMH','NVDA','MU','SNDK','SOXL','SOXS','BRENTOIL']) {
      const v=w.rows[k], item=make('div');
      item.append(make('small',k),delta(v?.change));
      if(w.since) item.append(make('small',valid(v?.recent)?sign(v.recent)+'%':'—'));
      strip.append(item);
    }
    box.append(strip,hint(tr('Hyperliquid xyz · 合约中间价相对接口前日基准，时间为取样时间。与美股实价分开，不会触发交易。覆盖 ',
      'Hyperliquid xyz · Perpetual mid vs provider prevDayPx, sampled at the time shown. Separate from stock quotes and signals. Coverage ')+
      w.count+'/'+w.total+ (w.since?tr(' · 第二行自 ',' · Second line since ')+stamp(w.since):
        tr(' · 待积累约 30 分钟再比较短时变化。',' · Waiting for about 30 minutes of comparable data.'))));
    if (w.tapes?.length && !w.stale) {
      const row=make('div','','labBaseline');
      row.append(make('b',tr('合约近 30 分钟 · 收线 ','Perpetuals over 30m · Bar close ')+stamp(w.tapes[0].end)));
      for(const t of w.tapes.slice(0,4)){
        const cell=make('span',t.symbol+' ');
        cell.append(delta(t.thirty));
        row.append(cell);
      }
      box.append(row);
    }
    text('pulseSummary',tr('查看 5 / 30 / 60 分钟、板块及全部合约','5 / 30 / 60 min, themes and all contracts'));
    if ($('pulseMore').open) drawContracts();
  }
  function drawContracts() {
    const w=news?.weekend;
    if(!w) return;
    const values=Object.entries(w.rows).sort((a,b)=>a[1].change-b[1].change);
    $('pulseTable').replaceChildren(table([tr('合约收线','Perpetual close'),'5m','30m','60m',tr('截至','As of')],
      (w.tapes||[]).map(t=>[t.symbol,delta(t.five),delta(t.thirty),delta(t.hour),stamp(t.end)])),
      hint(tr('仅比较已结束且两端均有成交的合约 K 线，与中间价采样可能不同。','Completed candles only, trades required at both ends. These can differ from sampled mids.')),
      table([tr('板块样本','Sample'),tr('覆盖','Coverage'),tr('下跌数','Down'),tr('合约中位数','Median')],
      (w.themes||[]).map(t=>[nameOf(t.name),t.count+'/'+t.total,t.down,delta(t.median)])),
      hint(tr('仅列至少 3 个有效个股合约的板块，成分可重叠。','At least three quoted stock contracts per theme. Baskets overlap.')),
      table([tr('永续合约','Perpetual'),tr('分类','Group'),tr('中间价','Mid'),tr('较前日基准','vs prevDayPx'),tr('约 30 分钟','~30 min')],
      values.map(([k,r])=>['xyz:'+k,r.stock?tr('单股','Stock'):tr('其他','Other'),r.mid,delta(r.change),delta(r.recent)])));
  }
  $('pulseMore').ontoggle=()=>{if($('pulseMore').open) drawContracts();};
  const states={
    unknown:['样本不足','Insufficient'], weak:['偏弱','Weak'], strong:['偏强','Strong'], mixed:['分化','Mixed'],
    turnUp:['由弱转强','Turning up'], turnDown:['由强转弱','Turning down'], divergent:['指数背离','Diverging'],
    topWatch:['高位回落观察','Fading leaders'], breakdown:['集体破位','Group breakdown'], recovery:['广泛回升','Broad recovery']
  };
  const themeNames={'AI 算力':'AI compute','半导体':'Semiconductors','存储':'Memory','光通信':'Optical','芯片设备':'Chip equipment',
    '云与软件':'Cloud & software','网络安全':'Cybersecurity','金融科技':'Fintech'};
  const nameOf=s=>tr(s,themeNames[s]||window.KantuLang?.text(s)||s);
  const label=s=>tr(...(states[s]||states.unknown));
  function reading(title,value) {
    const cell=make('div');
    cell.append(make('small',title),make('b',value));
    return cell;
  }
  const content=$('labBody');
  function breadth(data) {
    const m=data.market, stats=make('div','','labStrip');
    stats.append(reading(tr('市场','Market'),label(m.state)),reading(tr('个股样本','Stocks'),m.stocks),
      reading(tr('上涨占比','Advancing'),percent(m.up)),reading(tr('上日上涨','Prior breadth'),percent(m.prior)),
      reading('QQQ',delta(m.index)),reading(tr('个股中位数','Median'),delta(m.median)));
    const counts=valid(m.advancing)?tr('上涨 ','Up ')+m.advancing+tr(' · 下跌 ',' · Down ')+m.declining+tr(' · 持平 ',' · Flat ')+(m.stocks-m.advancing-m.declining)+'　':'';
    content.append(stats,hint(counts+tr('指数与上涨占比同时翻向才标转折。点击板块看成分股，集体破位只提示风险，无法确认顶部。',
      'A turn needs both breadth and QQQ to reverse. Select a theme for constituents. A group breakdown is only a warning.')));
    const t=data.themes.find(t=>t.name===theme)||data.themes[0];
    const themes=make('div','','labThemes');
    for(const x of data.themes) {
      const b=button('',x===t,()=>{theme=x.name;expanded=true;drawLab();});
      b.append(line(make('b',nameOf(x.name)),make('span',label(x.state),['topWatch','breakdown'].includes(x.state)?'warn':'')),
        line(make('small',tr('上涨 ','Up ')+percent(x.up)),delta(x.edge,tr(' 点',' pp'))));
      themes.append(b);
    }
    content.append(themes);
    if (!t) return;
    const members=new Set(t.members);
    const q=scan.rows.find(x=>x.symbol==='QQQ' && !x.lag);
    const rel=(x,k)=>pp(valid(x[k]) && valid(q?.[k])?x[k]-q[k]:null);
    const rows=scan.rows.filter(x=>members.has(x.symbol)).sort((a,b)=>b.change-a.change);
    const details=make('details');
    const summary=make('summary',nameOf(t.name)+' · '+t.n+'/'+t.total+tr(' 有效 · 高位回落 ',' valid · Fading ')+
      (t.failed.join(', ')||'—')+tr(' · 跌破 9 日线 ',' · Below SMA9 ')+(t.known?t.below9+'/'+t.known:'—'));
    details.append(summary,table([tr('个股','Stock'),tr('本场','Session'),tr('较 QQQ','vs QQQ'),tr('5 日相对','5d rel.'),tr('21 日相对','21d rel.'),
      tr('距前高','Off high'),tr('行情','Quote')],rows.map(r=>[r.symbol,delta(r.change),rel(r,'change'),rel(r,'week'),rel(r,'month'),delta(r.offHigh),stamp(r.stamp)])),
      hint(tr('相对值均为百分点。板块比较采用成分股涨跌中位数减 QQQ。可核对前 20 日高点的样本 ',
      'Relative returns in percentage points. Theme edge is the median move minus QQQ. Verifiable highs over 20 prior sessions ')+t.exact+'/'+t.n+
      (t.reconstructed?tr('，其中用存档日线补算 ',' · Reconstructed using archived daily bars ')+t.reconstructed:'')));
    details.open=expanded;
    details.ontoggle=()=>{if(details.isConnected) expanded=details.open;};
    content.append(details);
  }
  let expanded=false;
  function leaders(data) {
    content.append(hint(tr('同时比较个股与 QQQ、同行。相对强弱以百分点显示，每行业最多两只。排名用于跟踪，分数不代表胜率。','Measured against QQQ and sector peers in percentage points. Up to two names per sector. Ranking does not indicate win probability.')));
    function list(title, rows) {
      const card=make('div');
      card.append(make('h4',title),table([tr('股票','Stock'),tr('本场涨跌','Move'),'1d','5d','21d',tr('较同行','vs peers')],
        rows.map(x=>[make('b',x.symbol),delta(x.change),pp(x.day),pp(x.week),pp(x.month),pp(x.peer)])));
      return card;
    }
    content.append(grid(list(tr('相对领涨','Leading'),data.strong),list(tr('相对落后','Lagging'),data.weak)));
    if(data.follow) {
      const prev=data.follow;
      const card=make('div','','labBaseline');
      card.append(make('b',prev.day+(prev.backfill?tr(' 补扫',' backfill'):'')+tr(' 收盘名单 · 本场相对 QQQ',' close list · Today vs QQQ')));
      for(const x of prev.rows){
        const cell=make('span',(x.side==='strong'?'↑ ':'↓ ')+x.symbol+' ');
        cell.append(pp(x.edge));
        card.append(cell);
      }
      content.append(card);
    } else content.append(hint(tr('暂无可对照的上场收盘名单。','No prior close ranking to compare.')));
  }
  const side=x=>x.side==='short'||x.runner?.sign===-1?tr('空','Short'):tr('多','Long');
  function allRows() {return (audit?.sessions||[]).flatMap(s=>s.rows);}
  function runners() {
    const rows=[...(plans?.plans||[]),...allRows()].filter(r=>r.runner);
    const targets=rows.flatMap(r=>{
      const b=r.runner, src=b.source==='manual'?tr('手工计划','Manual'):b.source==='model'?tr('模型止损','Model stop'):tr('信号止损','Signal stop');
      return b.legs.map(l=>{
        const state=b.gap && l.state==='open'?tr('缺数据','Gap'):l.state==='open'?tr('跟踪中','Tracking'):l.state==='stopped'?tr('已止损','Stopped'):tr('到期','End');
        return [r.symbol+' · '+side(r),r.day,src,'EMA'+l.period,fmt(l.stop),delta(l.current,'R'),delta(l.peak,'R'),
          (l.ten?'✓ ':'')+fmt(b.targets[0]),(l.twenty?'✓ ':'')+fmt(b.targets[1]),state,stamp(l.end||b.through)];
      });
    });
    content.append(hint(tr('1R = 入场价与初始止损的差额。收盘盈利达到 3R 后，从下一交易日起分别跟随 EMA9、EMA21 并保护保本位，最多 25 个交易日。跳空可能穿越止损。','1R is the initial stop distance. After a 3R close, trail EMA9 or EMA21 from the next session, with a break-even floor. Limit 25 sessions. Gaps can exceed the stop.')));
    const summary=make('div','','labBaseline');
    for (const n of [9,21]) {
      const legs=rows.map(r=>r.runner.legs.find(l=>l.period===n));
      summary.append(make('b','EMA'+n+' · '+legs.length+tr(' 条对照',' tracked')),
        make('span','10R × '+legs.filter(l=>l.ten).length+'　20R × '+legs.filter(l=>l.twenty).length));
    }
    content.append(summary,table([tr('方向','Side'),tr('起始日','Start'),tr('依据','Basis'),tr('跟踪','Trail'),tr('保护价','Stop'),
      tr('当前 / 退出','Now / Exit'),tr('最高','Peak'),'10R','20R',tr('状态','Status'),tr('截至','As of')],targets));
    const ambiguous=allRows().filter(x=>x.ambiguousStop).length;
    content.append(hint(tr('✓ 表示曾触及。按假设全持仓计算毛 R，未扣成本，不含未触发和迟报。入场同根触及止损而排除 ',
      '✓ means reached. Gross R for an unsplit hypothetical position, before costs. Late and untriggered signals excluded. Ambiguous entry bars excluded ')+ambiguous),
      link(tr('查看或登记原止损止盈计划 ↗','Open original exit plans ↗'),'#exits'));
  }
  function diagnoses() {
    const sessions=audit?.sessions||[];
    if (!sessions.length) {
      content.append(hint(tr('等待每日复盘','Waiting for the daily review')));
      return;
    }
    const pick=make('select');
    pick.setAttribute('aria-label',tr('复盘日期','Review day'));
    pick.append(new Option(tr('最近 3 个交易日','Latest 3 sessions'),''),...sessions.map(s=>new Option(s.day,s.day)));
    if(!sessions.some(s=>s.day===day)) day='';
    pick.value=day;
    pick.onchange=()=>{day=pick.value;drawLab();};
    const source=day?sessions.filter(s=>s.day===day):sessions.slice(0,3);
    const rows=source.flatMap(s=>s.rows).filter(r=>r.diagnosis);
    const eligible=rows.filter(r=>!['late','unfilled'].includes(r.diagnosis.state));
    const flags={selection:tr('选股逆势','Against trend'),timing:tr('入场失效','Entry failure'),early:tr('可能早退','Potential early exit')};
    const state={pending:tr('待结算','Pending'),unclear:tr('亏损待查','Loss to review'),done:tr('未见上述问题','No flag')};
    const totals=make('div','','labBaseline');
    for (const [k,v] of Object.entries(flags)) totals.append(make('b',v+' '+eligible.filter(r=>r.diagnosis.flags.includes(k)).length));
    content.append(line(pick,link(tr('逐条看原始记录 ↗','Full daily review ↗'),'#dailyReview')),totals,
      hint(tr('按信号记录，可重复归因。无触发证据或迟报已排除 ','Signals can have multiple flags. Missing trigger evidence or late reports excluded ')+(rows.length-eligible.length)));
    const title=[tr('美东','ET'),tr('方向','Side'),tr('策略','Strategy'),tr('规则净收益','Rule net'),tr('结果','Review'),tr('依据','Evidence')];
    content.append(table(title,eligible.map(r=>{
      const d=r.diagnosis, evidence=[];
      if (d.flags.includes('selection')) evidence.push(tr('前日日线反向','Prior trend opposed entry'));
      if (d.flags.includes('timing')) evidence.push(d.timing==='stop'?tr('5 分钟内止损','Stopped within 5m'):
        tr('5 分钟同时失守参考位和 VWAP','5m lost both reference and VWAP'));
      if (d.flags.includes('early')) evidence.push(tr('退出至收盘 ','From exit to close ')+sign(d.leftR)+'R');
      return [r.day,r.symbol+' · '+side(r),nameOf(r.label||r.source),delta(valid(r.net)?100*r.net:null),
        d.flags.map(k=>flags[k]).join(' / ')||state[d.state],evidence.join(' · ')||'—'];
    })));
    content.append(hint(tr('仅在亏损时标出趋势或入场问题。提前盈利退出后到收盘仍有至少 1R 空间才提示早退。归因是复查线索，不代表能按理想价格成交。','Trend and timing flags require a loss. Early exit requires a profit and at least 1R of additional room by the close. These are review clues.')));
  }
  const tabs=[['市场与板块','Market & themes'],['龙头强弱','Relative strength'],['持有到 10R / 20R','10R / 20R study'],['每日归因','Daily review']];
  function drawLab() {
    text('labLink',tr('转折与复盘','Market review'));
    text('labTitle',tr('转折与复盘','Market review'));
    const source=selected<2?scan:audit;
    const status=selected<2 ? ((archive?tr('回看','Archive'):tr('常规盘','Regular'))+
      (scan?.kind==='补扫'?tr(' · 补扫',' · Backfill'):'')+(scan?.behind&&!archive?tr(' · 等待新快照',' · Waiting'):'')+' · '+(scan?.day||'')) :
      tr('独立于上方快照 · 最近复盘','Latest review · Independent of selected snapshot');
    text('labStamp',status+' · '+stamp(source?.updated));
    const active=document.activeElement;
    const keep=$('labTabs').contains(active);
    $('labTabs').replaceChildren(...tabs.map((t,i)=>button(tr(...t),selected===i,()=>{selected=i;drawLab();})));
    if(keep) $('labTabs').children[selected].focus({preventScroll:true});
    content.replaceChildren();
    if(selected<2 && !scan?.leadership) content.append(hint(tr('等待可用的常规盘快照','Waiting for a regular session snapshot')));
    else [breadth,leaders,runners,diagnoses][selected](scan?.leadership);
  }
  window.KantuLab={
    market:(value,isHistory)=>{scan=value;archive=isHistory;if(selected<2)drawLab();},
    audit:value=>{audit=value;if(selected>=2)drawLab();},
    plans:value=>{plans=value;if(selected===2)drawLab();},
    alerts:value=>{alerts=value;if(news?.events?.length)drawNews();},
    news:value=>{news=value;drawNews();}
  };
  document.addEventListener('kantulanguage',()=>{drawNews();drawLab();});
  drawLab();
})();
