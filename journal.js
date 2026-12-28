'use strict';

(() => {
  let origin='live', page=0, pending, refresh;
  const stamp = t => etDay.format(t*1000)+' '+et.format(t*1000);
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
      origin==='live'?'此条件下暂无信号，可切换到历史回放。':'没有匹配记录。可在本机运行 tools/replay_signals.py 补充历史数据。';
    text('journalNote',[hint,note,data.warning].filter(Boolean).join('　'));
    const table=$('journalRows');
    table.replaceChildren();
    for (const r of data.rows) {
      const tr=table.insertRow();
      function cell(value,cls='',note='') {
        const el=tr.insertCell();
        el.dataset.label=$('journal').querySelectorAll('th')[el.cellIndex].textContent;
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
    const args=new URLSearchParams({origin,page,frame:$('journalFrame').value,side:$('journalSide').value,
      outcome:$('journalOutcome').value,phase:$('journalPhase').disabled?'':$('journalPhase').value,
      symbol:$('journalSymbol').value.trim().toUpperCase().replace('.','-')});
    try {
      const res=await fetch('api/journal?'+args,{cache:'no-store',signal:controller.signal});
      if (!res.ok) throw Error();
      const data=await res.json();
      if (pending===controller) render(data);
    } catch {
      if (pending===controller) text('journalNote','追踪服务暂不可用，正在重试。');
    } finally {
      clearTimeout(timeout);
      if (pending===controller) refresh=setTimeout(update,streaming?60000:30000);
    }
  }
  function reset() {
    page=0;
    $('journalPhase').disabled=$('journalFrame').value==='1d';
    $('journalRows').replaceChildren();
    $('journalStats').replaceChildren();
    $('journalPages').hidden=true;
    text('journalNote','正在读取…');
    update();
  }
  $('origins').onclick=e=>{
    if (!e.target.dataset.origin) return;
    origin=e.target.dataset.origin;
    document.querySelectorAll('[data-origin]').forEach(b=>b.setAttribute('aria-pressed',b.dataset.origin===origin));
    reset();
  };
  $('journalFrame').onchange=$('journalSide').onchange=$('journalSymbol').oninput=reset;
  $('journalOutcome').onchange=$('journalPhase').onchange=reset;
  $('jBack').onclick=()=>{ page--; update(); };
  $('jNext').onclick=()=>{ page++; update(); };
  document.addEventListener('kantu:journal',update);
  document.addEventListener('visibilitychange',()=>{ if (!document.hidden) update(); });
  update();
})();
