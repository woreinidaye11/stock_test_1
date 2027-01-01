'use strict';

// These observations are intentionally independent of cash selection and order sizing.
(() => {
  const lang=(zh,en)=>window.KantuLang?.en?en:zh;
  const el=(tag,value,cls='')=>{
    const n=document.createElement(tag);
    n.className=cls;
    n.textContent=value;
    return n;
  };
  const rate=(v,d=2)=>Number.isFinite(v)?(100*v).toFixed(d)+'%':'—';
  const stamp=t=>t?et.format(t*1000):'—';
  const set=(id,v)=>{ $(id).textContent=v; };
  const options=(id,values)=>[...$(id).options].forEach((o,i)=>{o.textContent=values[i];});
  let report, old, study, expand=false;
  const patterns=()=>({
    pullback:lang('首次回踩','First pullback'),base:lang('整理突破','Base breakout'),
    gap:lang('跳空回收','Gap reclaim'),climax:lang('加速高开失败','Exhaustion gap fade'),
    trap:lang('假突破','Failed breakout'),reject:lang('跌破后首抽','First rally rejected')
  });
  function card(r) {
    const states={
      none:lang('首小时无确认','No confirmation in hour one'),waiting:lang('等待完整收线','Waiting for closed bars'),
      daily:lang('日线不足或昨收不符','Incomplete daily history or prior close mismatch'),
      missing:lang('分钟数据缺失','Intraday data incomplete'),illiquid:lang('成交额不足','Low turnover'),
      wide:lang('止损距离超过 3%','Stop wider than 3%'),index:lang('缺同期 QQQ','Missing same-bar QQQ'),
      against:lang('QQQ 未同向','QQQ did not confirm'),matched:lang('形态通过','Filters passed')
    };
    const status={
      delay:lang('等待一根','One-bar delay'),pending:lang('待核对开盘价','Next open pending'),
      invalid:lang('等待时已破止损','Stop broken during delay'),extended:lang('等候时已到 3R','Already hit 3R'),
      cancelled:lang('开盘越界，取消','Next open out of range'),filled:lang('回放参考','Replay fill'),
      missing:lang('后续 K 线缺失','Missing follow-up bar')
    };
    const box=el('article',''), header=el('div','');
    const name=patterns()[r.pattern] || (r.gapWatch?lang('跳空观察','Gap watch'):'');
    header.append(el('b',r.symbol));
    if (r.side) header.append(el('span',r.side>0?lang('多','Long'):lang('空','Short'),'pill '+(r.side>0?'up':'warn')));
    if (name) header.append(el('strong',name));
    if (r.priority) header.append(el('span',lang('优先复核','Priority review'),'pill match'));
    if (r.at) header.append(el('small',stamp(r.at)+' ET'));
    box.append(header,el('span',[states[r.state],status[r.status],r.paid?fmt(r.paid):''].filter(Boolean).join(' · ')));
    if (r.gapWatch) {
      const label=r.cleared?lang('已收过','Close above'):lang('未收过','No close above');
      box.append(el('small',lang('开盘跳空 ','Opening gap ')+rate(r.gap)+' · '+label+lang('首 15 分钟高点 ',' 15m high ')+fmt(r.openHigh)));
    }
    if (r.pattern) {
      box.append(el('small',lang('关键位 ','Level ')+fmt(r.level)+lang(' · 收线 ',' · Close ')+fmt(r.price)+
        lang(' · 失效 ',' · Invalid at ')+fmt(r.stop)+' ('+rate(r.width)+')'));
      if (r.state==='matched') box.append(el('small',lang('按信号收线估算 ','From signal close ')+
        '3R '+fmt(r.three)+' · 5R '+fmt(r.five)));
    }
    if (r.ema9) box.append(el('small','EMA 9/21/50 · '+[r.ema9,r.ema21,r.ema50].map(fmt).join(' / ')+
      ' · ADR '+rate(r.adr)));
    if (r.state==='matched') box.append(el('small',[
      r.trend?lang('昨收顺向','Trend aligned'):lang('昨收逆向','Countertrend'),
      lang('10 日均量 ','10d volume ')+Math.round(r.volume10).toLocaleString('en-US')
    ].join(' · ')));
    return box;
  }

  function render() {
    const data=report?.luk;
    const rows=data?.rows || [];
    const history=old || report?.behind || data?.replay || (data && (report.now>data.finish || report.now-data.through>600));
    set('lukBadge', history?lang('历史回看','Historical replay'):lang('并行观察','Observation only'));
    const qualified=rows.filter(r=>r.state==='matched');
    const missing=rows.filter(r=>['daily','missing','index'].includes(r.state)).length;
    const summary=data?[report.day+' '+stamp(data.through)+' ET',
      lang('复核 ','Reviewed ')+rows.length+'/'+data.planned,
      lang('通过 ','Matched ')+qualified.length,lang('优先复核 ','Priority ')+qualified.filter(r=>r.priority).length,
      lang('资料不足 ','Incomplete ')+missing,
      data.limited?lang('行情限流','Feed limited'):''].filter(Boolean).join(' · '):
      lang('这个快照没有形态记录。请查看最新一轮。','No research data for this snapshot. Check the latest scan.');
    set('lukSummary',summary);
    const log=data?.audit || [];
    const mark=r=>Number.isFinite(r.net)?rate(r.net):({
      pending:lang('待收盘','Pending'),missing:lang('缺数据','Incomplete')
    }[r.outcome] || lang('取消','Cancelled'));
    set('lukForward',!data?'':log.length ?
      lang('准时记录 · 日内回放 ','Timely observations · day replay ')+
        log.map(r=>r.symbol+' '+stamp(r.at)+' '+mark(r)).join(' / '):
      lang('本场没有准时记录的形态。事后发现的形态只供回看。','No timely setups recorded. Late discoveries are replay only.'));
    const query=$('lukSymbol').value.trim().toUpperCase(), view=$('lukFilter').value;
    const filtered=rows.filter(r=>{
      if (query) return r.symbol.startsWith(query);
      if (view==='priority') return r.priority;
      if (view==='active') return r.active && r.state==='matched';
      if (view==='long' || view==='short') return r.side===(view==='long'?1:-1);
      return view==='all' || r.pattern || r.gapWatch;
    }).sort((a,b)=>Number(Boolean(b.priority))-Number(Boolean(a.priority)) ||
       Number(b.state==='matched')-Number(a.state==='matched') ||
       Number(Boolean(b.gapWatch))-Number(Boolean(a.gapWatch)) ||
       (a.gapWatch && b.gapWatch ? b.gap-a.gap : 0));
    $('lukRows').replaceChildren(...filtered.slice(0,expand?undefined:3).map(card));
    if (data && !filtered.length) $('lukRows').append(el('span',query?
      lang('本轮未复核这个代码。','Symbol outside this review.'):
      lang('当前筛选没有记录，可查看全部复核。','No matches. Select all reviewed stocks.'),'hint'));
    $('lukMore').hidden=filtered.length<=3;
    $('lukMore').setAttribute('aria-expanded',String(expand));
    set('lukMore',expand?lang('收起','Show less'):lang('查看全部 ','View all ')+filtered.length);
  }

  function results() {
    const row=(v,tag='td')=>{
      const tr=el('tr','');
      tr.append(...v.map((x,i)=>el(i===0?'th':tag,x)));
      return tr;
    };
    $('lukHead').replaceChildren(row(lang(['回放','笔 / 天','胜率','平均净收益','盈亏比','最差','按日等权'],
      ['Replay','Trades / days','Win rate','Mean net','Payoff ratio','Worst','Equal day']),'th'));
    if (!study) return;
    const block=study[$('lukPeriod').value];
    set('lukSource',study.first+' — '+study.last+' · '+study.coverage.stocks+
      lang(' 只股票。按信号日期分段，每笔扣 0.20%，压力测试扣 0.40%。',' stocks. Split by signal date. Round trip 0.20%, stress 0.40%.'));
    const groups=[
      [lang('同向 · 日内','Aligned · day'),block.day],[lang('逆向对照','Against QQQ'),block.against],
      [lang('高振幅 · 全部','High ADR · all'),block.active],[lang('高振幅 · 多','High ADR · long'),block.activeLong],
      [lang('高振幅 · 空','High ADR · short'),block.activeShort],[lang('高振幅 · 成本 0.40%','High ADR · 0.40% cost'),block.activeStress],
      [lang('优先复核 · 振幅、趋势与量','Priority · ADR, trend and volume'),block.activeTrend],
      [lang('优先复核 · 多','Priority · long'),block.trendLong],
      [lang('优先复核 · 空','Priority · short'),block.trendShort],
      [lang('优先复核 · 成本 0.40%','Priority · 0.40% cost'),block.trendStress],
      ...Object.entries(patterns()).map(([k,n])=>[n,block.patterns[k]]),
      [lang('同组 · 日内','Paired · day'),block.paired.dayNet],[lang('同组 · EMA9','Paired · EMA9'),block.paired.hold],
      [lang('同组 · 分批','Paired · scale out'),block.paired.scale]];
    $('lukResults').replaceChildren(...groups.map(([label,v])=>row([label,v.n+' / '+v.dates,
      rate(v.wins/v.n,1),rate(v.avg,3),fmt(v.payoff),rate(v.worst),rate(v.byDay,3)])));
    set('lukSensitivity',lang('盈亏比为平均盈利除以平均亏损绝对值。高振幅组去掉合计收益最高的一天，均值为 ',
      'Payoff ratio is average gain divided by average loss magnitude. High ADR mean after removing the best aggregate date ')+
      rate(block.active.withoutBestDate,3)+lang('，优先复核组为 ','. Priority group ')+rate(block.activeTrend.withoutBestDate,3)+
      lang('。优先复核为事后追加的高振幅子组，昨收在 EMA21 顺向一侧，10 日均量至少 50 万股。另外 24 个月的独立验证是亏的。',
        '. Priority is a post hoc high ADR subset. Prior close on the matching side of EMA21 and 10-day average volume of at least 500k. It lost money in a separate check on 24 months.'));
    set('lukCashStudy',lang('同一时期高振幅多头，每次重置 $10,000 的账户单笔平均净回报。','High ADR longs in this window. Mean account return per trade, resetting cash to $10,000 each time. ')+
      block.cash.map(v=>rate(v.budget,1)+' → '+rate(v.avg,3)+' (n='+v.n+')').join('  /  '));
  }

  function size() {
    const equity=+$('lukEquity').value, risk=+$('lukRisk').value;
    const price=+$('lukPrice').value, stop=+$('lukStop').value;
    let line=lang('输入假设价格和更低的止损价。','Enter a hypothetical entry and a lower stop.');
    if (equity>=1 && equity<=1e9 && price>stop && stop>=.01 && [price,stop].every(Number.isFinite)) {
      const per=price-stop+price*.002, budget=equity*risk;
      const shares=Math.floor(Math.min(equity/(price*1.002),budget/per));
      line=(price-stop)/price>.0300000001?lang('止损宽于 3%，不试算。','Stop wider than 3%. No size shown.'):
        lang('风险预算 $','Risk budget $')+fmt(budget)+lang(' · 上限 ',' · Cap ')+shares+
        lang(' 股 · 计划亏损含成本 $',' shares · Planned loss incl. costs $')+fmt(shares*per);
    }
    set('lukExample',line);
  }
  function labels() {
    set('lukTitle',lang('Martin Luk · 首小时多空','Martin Luk · First-hour setups'));
    set('lukLabel',lang('形态','Setups'));
    options('lukFilter',lang(['形态与跳空','优先复核','高振幅通过','多头形态','空头形态','全部复核'],
      ['Setups and gaps','Priority review','High ADR matches','Long setups','Short setups','All reviewed']));
    $('lukSymbol').placeholder=lang('查代码','Find ticker');
    $('lukSymbol').setAttribute('aria-label',$('lukSymbol').placeholder);
    set('lukProof',lang('独立验证：不赚钱，只作复盘，别照着买。2024 年 4 月至 2026 年 3 月，每天全部成交活跃的美股，同样条件做多 461 笔，36% 赚钱，平均 −0.33%；做空 525 笔，30% 赚钱，平均 −0.45%。多单拿着、从最高价回落 12% 才卖，2024 年 4 月后平均 +2.1%，但 2022 至 2023 年平均 −1.7%，只靠行情。下面 10 至 12 月的好成绩是样本太少。',
      'Independent check: it loses money, for review only. April 2024 to March 2026, every actively traded US stock of each day: 461 priority longs, 36% won, mean −0.33%. 525 priority shorts, 30% won, mean −0.45%. Longs held with a 12% trailing stop made +2.1% from April 2024 on, but lost 1.7% a trade in 2022 and 2023. The better figures for October to December below come from a small sample.'));
    set('lukNote',lang('自选正股、候选、涨跌前三及部分回踩与反抽股。美东 09:50–10:30 只记录首次形态。看前一日均线、首 15 分钟区间、5 分钟收线和 VWAP。QQQ 需同向，止损距离最多 3%。只做复盘，行情可能延迟。',
      'Watchlist stocks, picks, top movers and selected pullbacks or rallies. First setup only from 09:50–10:30 ET. Prior EMAs, opening 15m range, 5m closes and VWAP. QQQ must agree. Maximum stop width 3%. Research only. Quotes may lag.'));
    set('lukStudyTitle',lang('六种形态与退出方式的扣费回放','Compare six setups and exits after costs'));
    set('lukPeriodLabel',lang('信号日期','Signal dates'));
    options('lukPeriod',lang(['全期','10 至 11 月','12 月'],['All','Oct–Nov','December']));
    set('lukMethod',lang('高振幅指前 5 日平均振幅至少 3.5%。等待一根 5 分钟线才按再下一根开盘回放。日内组遇止损或收盘退出。同组只比较三条路径完整的记录。分批组在 3R、5R 各减初仓 15%，余仓跟踪日线 EMA9。缺失结果剔除。个股空头未计借券，现金账户不执行。单笔收益不等于账户收益。',
      'High ADR means a five-day average range of at least 3.5%. Wait one full 5m bar and model the following open. Day trades exit at the stop or close. Paired rows require all three paths. Scale out 15% of original size at each of 3R and 5R, then trail EMA9. Missing outcomes excluded. Shorts exclude borrow costs and are not cash orders. Trade returns are not account returns.'));
    set('lukRiskTitle',lang('现金多头风险试算 · 与买多少分开','Long cash risk example · separate from sizing'));
    set('lukEquityLabel',lang('可用现金 $','Free cash $'));
    set('lukRiskLabel',lang('单笔预算','Risk budget'));
    set('lukPriceLabel',lang('假设买价','Example entry'));
    set('lukStopLabel',lang('止损价','Stop'));
    set('lukCaution',lang('以输入的现金为基数，预留 0.20% 往返成本，不借款。跳空和滑点可使损失超出预算。不会改动现金单选或发送订单。',
      'Based on cash entered, reserving 0.20% round trip, without borrowing. Gaps and slippage may exceed the budget. No changes to cash picks or orders.'));
    render();
    results();
    size();
  }
  window.KantuLuk={update(data,historical){report=data;old=historical;render();}};
  $('lukMore').onclick=()=>{expand=!expand;render();};
  for (const id of ['lukFilter','lukSymbol']) $(id).oninput=()=>{expand=false;render();};
  $('lukFilter').onchange=()=>{$('lukSymbol').value='';render();};
  $('lukPeriod').onchange=results;
  for (const id of ['lukEquity','lukPrice','lukStop','lukRisk']) $(id).oninput=size;
  document.addEventListener('kantulanguage',labels);
  labels();
  fetch('/luk-results.json').then(r=>r.json()).then(data=>{study=data;results();})
    .catch(()=>set('lukSource',lang('历史结果暂不可用。','Replay currently unavailable.')));
})();
