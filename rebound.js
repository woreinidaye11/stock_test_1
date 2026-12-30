'use strict';

(() => {
  const phases={before:'等常规盘',daily:'仅日线',dip:'等下探',reclaim:'等收复',delay:'已收复 · 等一根',
    waiting:'观察回踩',invalid:'跌破失效',expired:'窗口结束',missing:'收线不全',extended:'已到目标 · 放弃',
    cancelled:'等待期失效',missed:'未成交',tracking:'模拟触价',stopped:'模拟止损',target:'模拟到目标',time:'模拟到期'};
  let key;
  const time=t=>et.format(t*1000);
  const elem=(tag,value,cls='')=>{
    const node=document.createElement(tag);
    node.textContent=value;
    node.className=cls;
    return node;
  };
  function card({plan:p,status:r},stale) {
    const node=elem('div','','rbCard');
    if (!p.tracked) node.dataset.context='daily';
    const title=elem('header','');
    const label=stale?'待刷新':r.late?'补录 · 仅复盘':phases[r.state]||'等数据';
    const risk=stale||r.late||['missing','stopped','invalid','cancelled'].includes(r.state);
    title.append(elem('b',p.symbol),elem('span',pct(100*p.change)+(p.fell>2?` · 连跌 ${p.fell} 场`:''),
      direction(p.change)),elem('span',label,'pill'+(risk?' warn':'')));
    const values=elem('div','','rbPrices');
    for (const [name,val] of [['收复 / 回踩',p.ref],['失效',p.stop],['目标参考',p.target]]) {
      const part=elem('div','');
      part.append(elem('small',name),elem('b',fmt(val)));
      values.append(part);
    }
    let note='昨低 '+fmt(p.low);
    if (!p.tracked) note+=' · 非自选，无盘中确认';
    else if (stale) note+=' · 不使用过期状态';
    else if (valid(r.decision)) {
      note+=' · '+time(r.decision)+' 收复 · '+time(r.active)+'–'+time(r.expires)+' 观察';
      if (valid(r.net)) note+=' · 模型 '+pct(100*r.net);
    } else if (valid(r.at)) note+=' · '+time(r.at)+' 结束';
    else {
      const outer=board.quotes.find(q=>q.symbol===p.symbol)?.outer;
      if (r.state==='before' && outer && !outer.late && ['night','pre'].includes(outer.phase))
        note+=' · '+(outer.phase==='night'?'夜盘 ':'盘前 ')+fmt(outer.price)+' ('+time(outer.asOf)+')';
      else if (r.state==='before') note+=' · 不采用估算价';
      else if (valid(r.end)) note+=' · 收线 '+time(r.end);
    }
    node.append(title,values,elem('small',note));
    return node;
  }
  function sync() {
    const panel=board?.rebounds;
    const stale=offline || !panel?.rows || Math.abs(Date.now()/1000-board.now)>90 ||
      panel.day!==board.breakout?.day;
    const next=JSON.stringify([panel,stale,board?.quotes.map(q=>q.outer?.asOf)]);
    if (key===next) return;
    key=next;
    text('rbDay',panel?.day?'美东 '+panel.day:'');
    const rows=panel?.rows||[];
    text('rbHint',stale?'记录待刷新，暂停判断。':!rows.length?'今天没有符合条件的股票。':
      board.clock.open?'只用收完的常规盘 K 线，只看第一次回踩。':'常规盘还没开，夜盘价格不触发。');
    $('rbRows').replaceChildren(...rows.map(row=>card(row,stale)));
    text('rbCoverage','自选股跟踪 5 分钟收线，其余只有日线'+
      (panel?.missing?.length?' · 缺完整日线 '+panel.missing.join('、'):''));
  }
  for (const event of ['boardrender','watchchange']) document.addEventListener(event,sync);
  if (board) sync();
})();
