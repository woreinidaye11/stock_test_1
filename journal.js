'use strict';

(() => {
  let origin='bars', frame='5m', page=0, pending, refresh;
  const stamp = t => etDay.format(t*1000)+' '+et.format(t*1000);
  const number = x=>x.toLocaleString('en-US');
  function renderBars(data) {
    const names = data.names;
    const list = $('barSymbol');
    if (Array.from(list.options).slice(1).map(o=>o.value).join()!==names.join()) {
      list.replaceChildren(new Option('全部自选',''), ...names.map(s=>new Option(s,s)));
      list.value=data.symbol;
    }
    for (const button of $('barFrames').querySelectorAll('button')) {
      const frame=button.dataset.frame;
      button.querySelector('b').textContent=number(data.totals[frame] || 0);
      button.querySelector('small').textContent=(data.covered[frame] || 0)+' / '+names.length+' 只';
    }
    const table=$('barRows');
    const head=$('barPanel').querySelectorAll('th');
    const qty=data.symbol ? data.symbol+' · 共 '+number(data.count)+' 条' : '每只显示最近一条，点代码看历史';
    const missing=data.rows.filter(r=>!r.count).length;
    const status=[qty, '美东 '+etSeconds.format(data.now*1000)+' 读取',data.pending?'补录中 '+data.pending+' 只':'',
      data.failed.length?'等待重试 '+data.failed.join('、'):'', data.warning,
      !data.count?'此条件下暂无行情':missing?missing+' 只暂无匹配行情':''].filter(Boolean);
    text('barNote',status.join(' · '));
    const section=document.createDocumentFragment();
    for (const r of data.rows) {
      const tr=document.createElement('tr');
      section.append(tr);
      function cell(value,note='',cls='') {
        const el=tr.insertCell();
        el.dataset.label=KantuLang.original(head[el.cellIndex]);
        el.classList.toggle('blank',value==='—' && (!note || note==='—' || note==='缺量'));
        if (cls) el.classList.add(cls);
        el.textContent=value;
        if(note) {
          const sub=document.createElement('small');
          sub.textContent=note;
          el.append(sub);
        }
        return el;
      }
      if (data.symbol) cell(r.symbol);
      else {
        const btn=document.createElement('button');
        btn.dataset.ticker=r.symbol;
        btn.textContent=r.symbol;
        cell('',number(r.count)+' 条').prepend(btn);
      }
      if (!r.count) {
        cell('暂无行情');
        for (let i=0;i<8;i++) cell('—');
        continue;
      }
      const sample=r.kind==='sample', daily=data.frame==='1d';
      const when=daily ? r.day : stamp(r.stamp);
      const old=!daily && data.now-r.stamp>(data.frame==='1m'?180:420);
      const tag=sample?'隔夜采样':daily?'日线':sessions[r.phase];
      cell(when,tag+(old?' · 回看':''),old?'hint':'').title=r.day+' 交易日';
      cell(fmt(r.c),valid(r.change)?pct(r.change):sample?'采样价':'',direction(r.change));
      for (const x of [r.o,r.h,r.l]) cell(fmt(x));
      cell(valid(r.v)?number(r.v):'—',valid(r.ratio)?fmt(r.ratio)+'×':valid(r.v)?'':'缺量');
      cell(fmt(r.ma5),fmt(r.ma20));
      cell(fmt(r.rsi));
      const source=sample?'采样':r.kind==='aggregate'?'1 分钟合成':'源数据';
      cell(r.source,source+(r.live?' · 实时记录':' · 补录')).title='首次存入 '+new Date(r.recorded*1000).toLocaleString('zh-CN');
    }
    table.replaceChildren(section);
    page=data.page;
    $('barPages').hidden=!data.symbol || data.count<=data.size;
    $('barBack').disabled=page===0;
    $('barNext').disabled=(page+1)*data.size>=data.count;
    text('barPage',(page+1)+' / '+Math.ceil(data.count/data.size));
  }
  function render(data) {
    const s=data.stats;
    const stats=$('journalStats');
    stats.replaceChildren();
    for (const [title,value] of [
      ['已记录',s.total],['观察完整',s.done],['期末方向为正',s.done?pct(100*s.positive/s.done).replace('+',''):'—'],
      ['触及止损',s.stopped+' / '+s.done],['平均方向涨跌',pct(s.average)]
    ]) {
      const block=document.createElement('div');
      const label=document.createElement('small'), val=document.createElement('b');
      label.textContent=title;
      val.textContent=value;
      block.append(label,val);
      stats.append(block);
    }
    const hint = origin==='live' ? '后台上线后采集 · 不含历史回放' : '历史行情复算 · 非实盘记录';
    const note = s.total ? '观察中 '+(s.total-s.done-s.incomplete)+' 条，缺少后续数据 '+s.incomplete+' 条。统计只含完整窗口。' :
      origin==='live'?'还没有匹配的确认信号。请在「自选行情」查全部已收线价格，缺量时不确认放量反转。':'没有匹配信号，可切换到「自选行情」查看价格。';
    text('journalNote',[hint,note,data.warning].filter(Boolean).join('　'));
    const table=$('journalRows');
    table.replaceChildren();
    for (const r of data.rows) {
      const tr=table.insertRow();
      function cell(value,cls='',note='') {
        const el=tr.insertCell();
        el.dataset.label=KantuLang.original($('eventPanel').querySelectorAll('th')[el.cellIndex]);
        el.textContent=value;
        el.className=cls;
        if (note) {
          const small=document.createElement('small');
          small.textContent=note;
          el.append(small);
        }
        return el;
      }
      const daily=r.frame==='1d';
      const key = daily ? '日线' : sessions[r.phase]+' '+r.frame;
      cell(r.symbol,'',key);
      const signal=cell(daily?r.day:r.day.slice(0,4)+' '+stamp(r.stamp),
        r.side==='long'?'up':'down',(r.side==='long'?'偏多':'偏空')+(r.ratio?' · 量比 '+fmt(r.ratio)+'×':''));
      signal.title='本机记录于 '+new Date(r.recorded*1000).toLocaleString('zh-CN');
      for (const x of [r.movement,r.best,r.worst]) cell(pct(x),direction(x));
      cell(fmt(r.price),'',r.avwap?'锚 '+fmt(r.avwap):'');
      cell(fmt(r.stop));
      const missing = !r.complete && data.now>r.expiry+120;
      cell(r.stopAt?'触及 '+fmt(r.stopPrice):r.complete?'未触及':missing?'未知':'待观察',
        r.stopAt?'down':'',r.stopAt?stamp(r.stopAt):'');
      cell(r.complete?'已完成':missing?'不完整':'观察中',missing?'warn':'',
        !r.expected?'时段已结束':r.seen+' / '+r.expected+(daily?' 天':' 分钟'));
      cell(r.source,'',r.last?'至 '+stamp(r.last):'');
    }
    page=data.page;
    $('journalPages').hidden=s.total<=data.size;
    $('jBack').disabled=!page;
    $('jNext').disabled=(page+1)*data.size>=s.total;
    text('jPage',(page+1)+' / '+Math.ceil(s.total/data.size));
  }
  async function update() {
    clearTimeout(refresh);
    pending?.abort();
    const controller = pending = new AbortController();
    const timeout=setTimeout(()=>controller.abort(),8000);
    const bars=origin==='bars';
    const args=new URLSearchParams(bars ? {page,frame,phase:frame==='1d'?'regular':$('barPhase').value,
      symbol:$('barSymbol').value,day:$('barDay').value} : {origin,page,scope:$('journalScope').value,frame:$('journalFrame').value,side:$('journalSide').value,
      outcome:$('journalOutcome').value,phase:$('journalPhase').disabled?'':$('journalPhase').value,
      symbol:$('journalSymbol').value.trim().toUpperCase().replace('.','-')});
    try {
      const res=await fetch((bars?'api/bars?':'api/journal?')+args,{cache:'no-store',signal:controller.signal});
      if (bars && res.status===400 && $('barSymbol').value && pending===controller) {
        $('barSymbol').value='';
        return reset();
      }
      if (!res.ok) throw Error();
      const data=await res.json();
      if (pending===controller) (bars?renderBars:render)(data);
    } catch {
      if (pending===controller) text(bars?'barNote':'journalNote','记录暂时无法更新，已显示的内容仅供回看。');
    } finally {
      clearTimeout(timeout);
      if (pending===controller) refresh=setTimeout(update,streaming?60000:30000);
    }
  }
  function reset() {
    page=0;
    $('barPanel').hidden=origin!=='bars';
    $('eventPanel').hidden=origin==='bars';
    if (origin==='bars') {
      $('barPhase').disabled=frame==='1d';
      $('barRows').replaceChildren();
      $('barPages').hidden=true;
      text('barNote','正在读取…');
      for (const b of $('barFrames').querySelectorAll('button')) b.setAttribute('aria-pressed',b.dataset.frame===frame);
      return update();
    }
    $('journalPhase').disabled=$('journalFrame').value==='1d';
    $('journalRows').replaceChildren();
    $('journalStats').replaceChildren();
    $('journalPages').hidden=true;
    text('journalNote','正在读取…');
    update();
  }
  $('origins').onclick=e=>{
    if (!e.target.dataset.origin) return;
    if (origin==='bars') {
      $('journalFrame').value=frame;
      $('journalSymbol').value=$('barSymbol').value;
      $('journalPhase').value=frame==='1d'?'':$('barPhase').value;
    } else if (e.target.dataset.origin==='bars') {
      frame=$('journalFrame').value;
      $('barSymbol').value=$('journalSymbol').value.trim().toUpperCase().replace('.','-');
      $('barPhase').value=$('journalPhase').value;
    }
    origin=e.target.dataset.origin;
    document.querySelectorAll('[data-origin]').forEach(b=>b.setAttribute('aria-pressed',b.dataset.origin===origin));
    reset();
  };
  $('barFrames').onclick=e=>{
    const btn=e.target.closest('[data-frame]');
    if (btn) {frame=btn.dataset.frame; reset();}
  };
  $('barRows').onclick=e=>{
    const btn=e.target.closest('[data-ticker]');
    if (btn) { $('barSymbol').value=btn.dataset.ticker; reset(); }
  };
  $('barReset').onclick=()=>{
    $('barDay').value=$('barSymbol').value=$('barPhase').value='';
    reset();
  };
  $('barBack').onclick=()=>{ page--; update(); };
  $('barNext').onclick=()=>{ page++; update(); };
  $('barSymbol').onchange=$('barPhase').onchange=$('barDay').onchange=reset;
  $('journalScope').onchange=reset;
  $('journalFrame').onchange=$('journalSide').onchange=$('journalSymbol').oninput=reset;
  $('journalOutcome').onchange=$('journalPhase').onchange=reset;
  $('jBack').onclick=()=>{ page--; update(); };
  $('jNext').onclick=()=>{ page++; update(); };
  document.addEventListener('kantu:journal',update);
  document.addEventListener('watchchange',()=>{ if(!offline) update(); });
  document.addEventListener('visibilitychange',()=>{ if (!document.hidden) update(); });
  update();
})();
