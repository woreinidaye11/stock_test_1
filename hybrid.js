'use strict';
(()=>{
  const period=$('hyPeriod'),scenario=$('hyScenario'),source=$('hySource');
  let report,selected='mix';
  const el=(tag,value='',cls='')=>{
    const result=document.createElement(tag);
    result.textContent=value;
    if (cls) result.className=cls;
    return result;
  };
  const format=(value,digits=2)=>valid(value)?(value>0?'+':'')+value.toFixed(digits)+'%':'—';
  const win=t=>t.n?t.win.toFixed(1)+'%':'—';
  function stat(title,value,cls) {
    const cell=el('div');
    cell.append(el('small',title),el('b',value,cls));
    return cell;
  }
  function marketTable(group) {
    const key=source.value;
    const sample=key==='portfolio'?null:report.signals[key][period.value];
    const panel=$('hyMarkets');
    panel.replaceChildren();
    for(const [id,name] of [['up','牛市'],['flat','震荡'],['down','熊市']]) {
      const stats=rule=>sample?sample.regimes[id][rule]:group[rule].regimes[id];
      const a=stats('base'),b=stats(selected);
      const row=el('tr');
      row.append(el('td',name),el('td',a.n||'无样本'),el('td',win(a)),el('td',format(a.avg),direction(a.avg)),
        el('td',win(b)),el('td',format(b.avg),direction(b.avg)));
      panel.append(row);
    }
    const note=sample?`只统计所选时段 ${key} 的原始突破，独立于账户仓位、过滤和加成本选项。${sample.base.n} 笔中 ${sample.missing} 笔有缺线。`:
      '按选定账户中的实际回放入场分组。';
    text('hyRegimeNote',report.labels[selected]+' 与 v45 对照。'+note+
      '入场前 QQQ 收盘价 > 50 日均线 > 200 日均线为牛市，反向为熊市，其余为震荡。少量样本不足以判定优劣。');
  }
  function months(base,trial) {
    const panel=$('hyMonths');
    const max=Math.max(1,...[...Object.values(base.months),...Object.values(trial.months)].map(Math.abs));
    panel.replaceChildren();
    text('hyLegend','灰色为 v45，蓝色为'+report.labels[selected]+'。零线左侧亏损，右侧盈利，首尾月份可能不完整。');
    for(const key of Object.keys(base.months)) {
      const item=el('div','','hyMonth');
      item.append(el('span',key));
      for(const value of [base.months[key],trial.months[key]]) {
        const rail=el('div'),bar=el('i');
        bar.style.marginLeft=(50+Math.min(value,0)*50/max)+'%';
        bar.style.width=Math.abs(value)*50/max+'%';
        rail.append(bar);
        item.append(rail,el('b',format(value),direction(value)));
      }
      panel.append(item);
    }
  }
  function draw() {
    if(!report) return;
    const data=report.accounts[period.value],group=data.runs[scenario.value];
    const baseline=group.base,trial=group[selected],label=report.labels[selected];
    const funds=period.value==='cycle'?'仅 SOXL':'SOXL / LABU / TQQQ';
    text('hyDates',`${data.first} 至 ${data.last} · ${funds} · ${data.days} 个交易日 · ${period.value==='recent'?'5 分钟档案':'1 分钟档案聚合至 5 分钟'}`);
    text('hyLead',`${label} · ${trial.plus} 天赚到 2%（${(100*trial.plus/data.days).toFixed(1)}%），${trial.minus} 天亏损至少 2%，${trial.flat} 天净值持平。`);
    $('hyStats').replaceChildren(stat('账户日复合',format(trial.compound,3),direction(trial.compound)),
      stat('累计收益',format(trial.total),direction(trial.total)),stat('最大回撤',format(trial.drawdown),'down'),
      stat('最差一天',format(trial.worst),'down'),stat(trial.trades.n+' 笔胜率',win(trial.trades)),
      stat('每笔投入平均收益',format(trial.trades.avg),direction(trial.trades.avg)));
    const list=$('hyRows');
    list.replaceChildren();
    for(const [id,title] of Object.entries(report.labels)) {
      const item=group[id],t=item.trades,row=el('tr','',id===selected?'selected':'');
      const name=el('td'),button=el('button',title);
      button.type='button';
      button.setAttribute('aria-pressed',id===selected?'true':'false');
      button.onclick=()=>{
        selected=id;
        draw();
        list.querySelector('[aria-pressed="true"]').focus({preventScroll:true});
      };
      name.append(button);
      row.append(name,el('td',item.plus+' / '+item.days),el('td',format(item.compound,3),direction(item.compound)),
        el('td',format(item.total),direction(item.total)),el('td',format(item.drawdown),'down'),el('td',format(item.worst),'down'),
        el('td',t.n),el('td',win(t)),el('td',format(t.avg),direction(t.avg)));
      list.append(row);
    }
    text('hyCaveat','金额按收盘计价，交易按相同入场配对。'+(trial.open?`期末 ${trial.open} 笔未到原退出日，仅计入净值。`:'')+
      '历史样本未能支持稳定日赚 2%。本栏不产生买卖指令。');
    const bounds=trial.delta95;
    const details=Object.entries(trial.byKind).map(([key,t])=>t.n?
      `${key==='bounce'?'反弹':'突破'} ${t.n} 笔 · 胜率 ${win(t)} · 平均 ${format(t.avg)}`:'').filter(Boolean);
    text('hyBreakdown',details.join('　 /　 ')+(selected==='base'?'':trial.different?
      `。相对 v45，有 ${trial.different} 笔收益变化，来自 ${trial.entryDates} 个入场日，其中 ${trial.better} 笔改善。`:
      '。这组样本没有改变已结算交易的收益。'));
    text('hyBounds',bounds?`与 v45 的账户日均收益差，按月重抽样的 95% 区间为 ${bounds[0].toFixed(3)} 至 ${bounds[1].toFixed(3)} 个百分点。`+
      (bounds[0]<=0&&bounds[1]>=0?'区间包含零，无法确认改善。':'仅描述所选历史区间。'):
      selected==='base'?'v45 是比较基准。':'少于 12 个月，不估计收益差区间。');
    text('hyCoverage','至少缺一个完整 5 分钟区间的天数为 '+Object.entries(data.holes).map(([s,n])=>s+' '+n).join('、')+
      '。仅用有成交的分钟聚合。遇整段缺失，中断连续计数，停止计算该场 VWAP，可能漏掉止损。稀疏报价及回放成交价会影响结果。');
    months(baseline,trial);
    marketTable(group);
  }
  for(const input of [period,scenario,source]) input.onchange=draw;
  fetch('/hybrid-results.json',{cache:'no-store'}).then(r=>{
    if(!r.ok) throw Error();
    return r.json();
  }).then(x=>{report=x;draw();}).catch(()=>text('hyLead','研究结果加载失败，请刷新看板。'));
})();
