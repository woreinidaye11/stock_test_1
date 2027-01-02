'use strict';
(()=>{
  const form=$('exitForm'), symbol=$('exitSymbol'), mode=$('exitMode'), track=$('exitTrack');
  const stamp=t=>valid(t)?etDay.format(t*1000)+' '+et.format(t*1000):'—';
  const node=(name,content='',cls='')=>{
    const el=document.createElement(name);
    el.textContent=content;
    el.className=cls;
    return el;
  };
  const line=(box,content,cls)=>box.append(node('p',content,cls));
  const number=id=>$(id).value===''?null:$(id).valueAsNumber;
  const dollars=n=>'$'+fmt(n);
  const dims=(...pairs)=>{
    const div=node('div','','exitNumbers');
    for (const [label,value,cls] of pairs) {
      const cell=node('div');
      cell.append(node('small',label),node('b',value,cls));
      div.append(cell);
    }
    return div;
  };
  let snapshot,preview,seq=0,debounce,loading=false,saving=false,lastPhase='';
  const payload=()=>({symbol:symbol.value,mode:mode.value,entry:number('exitEntry'),qty:number('exitQty'),
    trigger:mode.value==='breakout'?number('exitTrigger'):null,stop:number('exitStop'),anchor:$('exitAnchor').value,
    equity:number('exitEquity'),percent:number('exitPct')});
  async function call(data) {
    const r=await fetch('/api/exits',{cache:'no-store',signal:AbortSignal.timeout(10000),
      ...(data?{method:'POST',headers:{'Content-Type':'application/json','X-Kantu':'watch'},body:JSON.stringify(data)}:{})});
    const result=await r.json();
    if (!r.ok) throw Error(result.error||'跟踪服务不可用');
    return result;
  }
  function rules(box,p) {
    const out=[];
    if (p.trigger) out.push('5 分钟收盘低于 '+fmt(p.trigger)+' 和 VWAP 时标记突破失效');
    if (p.targets.length) out.push(p.targets.map((t,i)=>
      (p.targets.length===1?'全部':i?'余下':'一半')+' '+fmt(t.price)+'（'+t.name+' · '+fmt(t.r)+'R）').join(' → '));
    else if (!p.trail) out.push('盈利方向暂无有效目标，请核对阻力');
    if (p.trail) out.push('下一场起按已收盘 EMA'+p.trail+' 收紧保护位');
    if (p.deadline) out.push('日内截止 '+stamp(p.deadline));
    line(box,out.join(' · '));
  }
  function showPreview(p) {
    const box=$('exitPreview'),s=p.size;
    box.replaceChildren(dims([p.estimated?'参考价 · 试算':'手填成交价',fmt(p.entry)],
      [p.sign>0?'多单保护位':'空单保护位',fmt(p.initial),'down'],
      ['计划亏损 · '+s.shares+' 股',dollars(s.loss),s.over?'down':''],
      ['账户风险 / 预算',fmt(s.pct)+'% / '+dollars(s.budget)]));
    line(box,`${p.reason} · 每股风险 ${dollars(p.risk)} · 预算内最多 ${s.limit} 股 · EMA9 / 21　${fmt(p.ema['9'])} / ${fmt(p.ema['21'])}`,'hint');
    rules(box,p);
    const q=p.proxy;
    if (q) line(box,'板块参照 SOXX '+fmt(q.price)+'（美东 '+stamp(q.asOf)+'） · EMA9 / 21　'+
      fmt(q.ema['9'])+' / '+fmt(q.ema['21'])+(q.gaps.length?' · 上方缺口 '+fmt(Math.min(...q.gaps)):'')+
      (q.warning?' · '+q.warning:'')+'。仅供对照，不触发 SOXL 退出。','hint');
    if (s.over||s.leverage||!s.limit) line(box,[s.over?'计划亏损超过单笔预算':'',s.leverage?'名义金额超过账户金额':'',
      !s.limit?'预算不足一股':''].filter(Boolean).join(' · '),'exitNote');
    if (p.incomplete) line(box,'盘中数据有缺口，部分支撑阻力无法核实。','exitNote');
    if (p.warning) line(box,p.warning,'exitNote');
    const ready=!p.estimated && number('exitQty')>0 && !p.warning && !snapshot.warning;
    track.disabled=!ready||offline||saving;
    text('exitHint',ready?'美东 '+stamp(p.active)+' 起记录 · 不下单':'仅试算，不代表入场信号。手填成交价和股数后可跟踪。');
  }
  function calculate(wait=0) {
    const version=++seq;
    preview=null;
    clearTimeout(debounce);
    track.disabled=true;
    $('exitThreshold').hidden=mode.value!=='breakout';
    $('exitAnchor').disabled=!!$('exitStop').value;
    if (!symbol.value||!form.checkValidity()||offline) {
      text('exitPreview',offline?'已离线，请核对券商行情':'等待有效输入');
      return;
    }
    debounce=setTimeout(async()=>{
      try {
        const p=await call({op:'preview',...payload()});
        if (version!==seq) return;
        preview=p;
        showPreview(p);
      } catch(e) {
        if (version===seq) {
          $('exitPreview').replaceChildren(node('p',e.message,'exitNote'));
          text('exitHint','请核对输入或行情');
        }
      }
    },wait);
  }
  async function save(data) {
    if (saving) return;
    saving=true;
    track.disabled=true;
    try {
      await call(data);
      text('exitMessage',data.op==='track'?'已登记到本机，手机同步可见。':'已结束本机跟踪。');
      if (data.op==='track') clearPrices();
      await sync(true);
    } catch (e) {text('exitMessage',e.message);}
    finally {saving=false;calculate();}
  }
  function card(p,auto) {
    const box=node('article'),head=node('div','','exitHead');
    const quote=snapshot.quotes[p.symbol];
    const name=p.symbol+' · '+(auto?'信号对照 · '+p.source:'手动跟踪 · '+p.label);
    head.append(node('b',name),node('span',auto?'美东 '+stamp(p.hit):'起始 '+stamp(p.active),'hint'));
    box.append(head);
    const trial=p.hybrid;
    if (trial) {
      if (trial.error||trial.gaps) line(box,'v47 研究 · '+(trial.error||'缺少完整 5 分钟行情'),'exitNote');
      else {
        const actions=trial.events.map(e=>stamp(e.at)+' '+e.reason+' '+fmt(e.price));
        if (trial.left) actions.push(trial.pending?trial.pending+'，待下一根开盘':'移动保护 '+fmt(trial.stop)+
          (trial.left===1?' · 2R '+fmt(trial.target):' · 剩余一半'));
        line(box,'v47 研究 · '+actions.join(' · '),'exitLog');
      }
    }
    if (p.error) {line(box,p.error,'exitNote');return box;}
    const target=p.targets[p.events.length];
    const price=quote?.price, stop=p.stop??p.initial;
    const pnl=valid(price)?(price/p.entry-1)*p.sign:null;
    const status=p.left?(p.fail?'收线失效 · 等下一根开盘':p.left<1?'已触及第一档':'跟踪中'):'模型已退出';
    box.append(dims(['入场参考',fmt(p.entry)],['当前保护位',fmt(stop)],['下一目标',p.left&&target?fmt(target.price):'—'],
      [p.left?'常规盘 · '+stamp(quote?.asOf):'已退出 · 毛收益',p.left?fmt(price):pct(100*p.realized),direction(p.left?pnl:p.realized)]));
    if (p.left) rules(box,p);
    const size=p.size;
    line(box,status+(size?' · 初始 '+size.shares+' 股，计划亏损 '+dollars(size.loss):' · 未登记持仓')+
      (p.left?' · 剩余 '+Math.round(100*p.left)+'%':''),'hint');
    for(const event of p.events) line(box,stamp(event.at)+' · '+event.reason+' '+fmt(event.price)+' · '+Math.round(100*event.part)+'%','exitLog');
    if (p.issue||quote?.warning) line(box,p.issue||quote.warning,'exitNote');
    else if (p.left && quote && board.clock.open && quote.asOf>=(p.active??p.hit) && board.now-quote.asOf<=120) {
      if ((price-stop)*p.sign<=0) line(box,'常规盘报价已触及保护位，请核对券商行情。等待完整 K 线确认。','exitNote');
      else if (target && (price-target.price)*p.sign>=0) line(box,'常规盘报价已到目标，等待完整 K 线确认。','exitNote');
    }
    if (p.noVWAP) line(box,'缺少完整 VWAP，突破失效判断不全','exitNote');
    if (!auto) {
      const end=node('button','结束跟踪');
      end.type='button';
      end.onclick=()=>{
        if (confirm(KantuLang.en ? 'Remove local tracking and records for '+p.symbol+'? No order will be sent.' : '移除 '+p.symbol+' 的本机跟踪和记录？不会向券商发单。')) save({op:'remove',id:p.id});
      };
      const wrap=node('div','','exitActions');
      wrap.append(end);box.append(wrap);
    }
    return box;
  }
  function quoteLine() {
    const q=snapshot?.quotes[symbol.value];
    text('exitQuote',q?symbol.value+' 常规盘 '+fmt(q.price)+' · 美东 '+stamp(q.asOf)+(q.warning?' · '+q.warning:''):'等待常规盘');
    extended();
  }
  function extended() {
    const quote=board?.quotes?.find(q=>q.symbol===symbol.value);
    const q=quote?.outer;
    const label=$('exitExtended');
    label.hidden=offline||!q||board.clock.open||!valid(q.price);
    if (label.hidden) return;
    label.textContent=symbol.value+' '+sessions[q.phase]+' '+fmt(q.price)+' · 美东 '+stamp(q.asOf)+
      (q.late||quote.error?' · 滞后':'')+'。延长时段仅供核对，试算默认用常规盘价格。';
  }
  function clearPrices() {
    for(const k of ['Entry','Stop','Qty','Trigger']) $('exit'+k).value='';
  }
  async function sync(force=false) {
    extended();
    if (!board||offline) {
      lastPhase='';
      track.disabled=true;
      text('exitState','已离线 · 暂停更新');
      return;
    }
    if (loading||(!force&&snapshot?.updated===board.exitAt&&snapshot?.updated&&lastPhase===board.clock.phase)) return;
    loading=true;
    try {
      const next=await call();
      const first=!snapshot, old=symbol.value;
      snapshot=next;
      window.KantuLab?.plans(next);
      lastPhase=board.clock.phase;
      const names=Object.keys(next.quotes);
      if (names.join()!==Array.from(symbol.options,x=>x.value).join()) {
        symbol.replaceChildren(...names.map(x=>new Option(x,x)));
        symbol.value=names.includes(old)?old:names.includes('SOXL')?'SOXL':names[0]||'';
        if (old&&old!==symbol.value) clearPrices();
      }
      if(first&&number('dipBudget')>0) $('exitEquity').value=$('dipBudget').value;
      quoteLine();
      text('exitState',next.warning||('手动 '+next.plans.length+' · 信号 '+next.signals.length+' · '+
        (lastPhase==='regular'?'常规盘':sessions[lastPhase]||'')));
      $('exitPlans').replaceChildren(...next.plans.map(p=>card(p,false)));
      $('exitSignals').replaceChildren(...next.signals.map(p=>card(p,true)));
      calculate();
    } catch {
      lastPhase='';
      track.disabled=true;
      text('exitState','跟踪服务连接失败，等待更新');
    } finally {loading=false;}
  }
  form.onsubmit=e=>{e.preventDefault();calculate();};
  form.oninput=e=>{
    if (e.target===symbol) {clearPrices();quoteLine();}
    text('exitMessage','');
    calculate(250);
  };
  track.onclick=()=>{
    if (preview&&!track.disabled) save({op:'track',...payload(),confirmed:[preview.day,preview.initial,preview.targets,preview.active]});
  };
  for (const event of ['boardrender','watchchange']) document.addEventListener(event,()=>sync());
  if (board) sync();
})();
