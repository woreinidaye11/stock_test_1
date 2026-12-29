'use strict';

(() => {
  let research, timing;
  const targets = {QQQday:'QQQ 到收盘', SOXLnext:'SOXL 到下个开盘', QQQ63:'QQQ 63 日', QQQ252:'QQQ 252 日'};
  const portfolios = {original:'原组合', third:'反弹 · 固定每只 1/3', hold:'长期持有 QQQ', ma200:'只用 200 日线', past:'原组合 · 截至前收择时',
    night:'原组合 · 加夜盘择时', dip:'反弹 · 拟合为负减半', volatility:'反弹 · 波动高时降仓'};
  const variants = {baseline:'训练期均值',past:'截至前收的开盘和趋势',night:'增加夜盘',open:'增加开盘跳空',both:'同时增加夜盘和开盘',half:'再加首半小时'};
  const delays = {trigger:'信号价',wait1:'晚 1 分钟',wait2:'晚 2 分钟',wait5:'晚 5 分钟',retest:'5 分钟后等回踩',
    scaled:'晚 5 分钟 · 按波动',matched:'晚 5 分钟 · 同均仓'};
  const value = x => valid(x) ? fmt(x)+'%' : '—';
  const time = t => et.format(t*1000);
  function row(label, cells, colored=true) {
    const tr = document.createElement('tr');
    studyCell(tr,'th',label);
    for (const x of cells) {
      studyCell(tr,'td',valid(x) ? pct(x) : x ?? '—', null, colored && valid(x) ? direction(x) : '');
    }
    return tr;
  }
  function renderHistory() {
    if (!research) return;
    const slice = $('fitSlice').value, goal = $('fitTarget').value;
    const t = research.tests[goal]?.[slice];
    $('portfolioRows').replaceChildren(...Object.entries(portfolios).map(([key,label]) => {
      const run = research.portfolio[key][slice];
      return row(label,[run?.cagr,run?.drawdown]);
    }));
    text('portfolioNote',`回测截至 ${research.last}。高波动方案按 QQQ 前 20 日年化波动率超过 20% 的比例降低新仓。${slice==='full' ? '单边成本提高到 0.20% 时，原组合年化 '+pct(research.portfolio.original.stress.cagr)+'。' : ''}`);
    $('fitRows').replaceChildren(...(t ? Object.entries(variants).filter(([key])=>t[key]).map(([key,label]) =>
      row(label,[value(t[key].hit),t[key].rmse.toFixed(3)+'%'])) : []));
    text('fitNote',t ? `${t.first} 至 ${t.last}，有结果的 ${t.n} 场，去掉重叠窗口后可取 ${t.nonOverlapping} 场。表中用全部配对样本，误差越小越好。每年只用前一年末已知的结果拟合，缺夜盘的日期不参加评分。${goal==='QQQ252' ? '一年期独立样本很少，命中率会受连续上涨影响。' : ''}` : '样本不足');
    $('fitHistory').hidden = false;
  }

  function renderLive() {
    const now = Date.now()/1000, data = board?.openings;
    const old = offline || !board || Math.abs(now-board.now)>90 || now>=board.clock.boundary || (data && now-data.at>180);
    $('openLive').hidden = old || !data;
    if (old || !data) {
      text('openDate','');
      text('fitRisk','');
      text('openState',offline || board && old ? '更新暂停' : '等开盘记录');
      text('openNight','常规盘、夜盘和历史回测分别更新。等待本机行情服务。');
      return;
    }
    const snapshot = data.funds.QQQ || data.funds.SOXL || data.funds.SOXS;
    const q = data.funds.QQQ;
    const vol = q?.volatility*Math.sqrt(252);
    text('fitRisk',valid(vol) ? `截至 ${q.rows[1].day}，QQQ 较 200 日线 ${pct(q.trend)}，近 20 日年化波动 ${value(vol)}。波动降仓方案下，单笔反弹的模拟上限从 50% 调至 ${value(50*Math.min(1,20/vol))}。仅作历史方案对照，无新增委托。` : '');
    const pre = board.clock.phase==='night' || board.clock.phase==='pre';
    const nq = snapshot?.rows[0]?.nq;
    text('openDate',data.day+' · 美东 '+time(data.at));
    text('openState',pre ? '等 09:30 开盘' : board.clock.open ? '常规盘' : '收盘回看');
    const overnight = board.night?.rows?.QQQ;
    const quote = board.clock.phase==='night' && overnight?.day===data.day && valid(overnight.change)
      ? ` · QQQ 夜盘较前收 ${pct(overnight.change)}（${time(overnight.asOf)}${overnight.late || now-overnight.asOf>120 ? '，滞后' : ''}）` : '';
    const base = valid(nq) ? `纳指期货夜盘 ${pct(nq)}（${data.source}，20:00–01:00）` :
      (now<data.cutoff ? '夜盘统计到 01:00，等待收线' : '夜盘端点缺失或延迟，暂停夜盘拟合');
    text('openNight',base+quote+'。夜盘参考使用期货，排除 ETF 估算价。');
    const half = data.funds.SOXL?.forecast.SOXLhalf;
    const check = research?.tests.SOXLhalf?.full;
    text('openHalf',half ? `SOXL 从 10:00 到下次开盘的拟合值 ${pct(half.half)}，历史误差 ${value(check?.half.rmse)}。` :
      'SOXL 10:00 后另算至下次开盘的涨跌，缺夜盘或首半小时收线时留空。');
    const symbol = $('openSymbol').value, fund = data.funds[symbol];
    $('openRows').replaceChildren(...(fund?.rows || []).map(r => row(r.day.slice(5).replace('-','/'),
      [r.nq, fmt(r.opening), r.gap, r.half, r.body])));
    const sample = fund?.rows[0]?.overnight;
    text('openRange',fund?.complete ? `上次开盘较 5 场前 ${pct(fund.five)}，较 20 场前 ${pct(fund.twenty)}。前收较 200 日线 ${pct(fund.trend)}。首半小时按 10:00 前收线对开盘。${valid(sample) ? symbol+' 在 01:00 前两分钟内的夜盘采样较前收 '+pct(sample)+'。' : ''}` :
      '自选中缺少该基金或连续日线不足 200 场，暂停对应拟合。');
    $('openForecast').replaceChildren(...Object.entries(targets).map(([key,label]) => {
      const f = data.funds[key.startsWith('QQQ') ? 'QQQ' : 'SOXL']?.forecast[key];
      const mode = valid(f?.both) ? 'both' : valid(f?.open) ? 'open' : valid(f?.night) ? 'night' : 'past';
      const test = research?.tests[key].full;
      return row(label,[pct(f?.past),pct(f?.night),pct(f?.both ?? f?.open),f ? value(test?.[mode]?.rmse) : '—'],false);
    }));
    text('openExplain',`${data.year} 年模型。误差取历史逐年验证的均方根误差，对应最后一个有数值的模型。开盘列加入跳空和可用的夜盘数据。拟合值仅供观察。${pre ? '当天常规盘数据待开盘补齐。' : ''}`);
  }

  function renderTiming() {
    if (!timing) return;
    const symbol = $('studyFund').value, setup = $('timingRule').value;
    const data = timing[[symbol,$('studySlice').value,setup].join('.')];
    if (!data) return;
    const trade = board?.breakout?.rows?.find(r=>r.fund===symbol);
    const event = trade?.timing ? trade : trade?.held;
    const seen = event?.timing;
    const label = r => ({pending:'待观察', working:'等回踩', missing:'缺数据', expired:'未成交'})[r.state] ||
        fmt(r.price)+(valid(r.net) ? ' ('+pct(r.net*100)+')' : '');
    const current = !offline && seen && setup==='early' ? Object.entries(seen).map(([k,r]) => delays[k]+' '+label(r)).join(' · ') : '';
    text('timingLive',current ? `${symbol} ${event.day} 触发后按分钟线推算，括号内为基金次日开盘退出收益。${current}` : '');
    $('timingRows').replaceChildren(...Object.entries(data.rules).map(([key,r]) => row(delays[key],
      [String(r.trades),value(r.share),valid(r.accountMean) ? r.accountMean.toFixed(3)+'%' : '—',pct(r.drawdown)])));
    const missed = data.skipped ? `等回踩错过 ${data.skipped} 次，若晚 5 分钟跟进，这些交易基金平均 ${pct(data.skippedMean)}。` : '';
    text('timingNote',`${symbol} · ${data.first} 至 ${data.last} · ${data.width} 分钟线，剔除 ${data.excluded} 场缺数据的触发。按触发所在分钟起算，回踩从第 5 分钟开始等 10 分钟，最晚 11:30 失效。${missed}按波动用前 20 日波动率，同均仓是事后等平均仓位对照。分开回测，空仓计零。`);
    $('executionStudy').hidden=false;
  }

  async function loadStudy(file, receive) {
    try {
      const response = await fetch(file);
      if (response.ok) receive(await response.json());
    } catch (error) { console.warn('研究数据未加载',error); }
  }
  for (const id of ['fitSlice','fitTarget']) $(id).addEventListener('change',renderHistory);
  for (const id of ['studyFund','studySlice','timingRule']) $(id).addEventListener('change',renderTiming);
  $('openSymbol').addEventListener('change',renderLive);
  setInterval(renderLive,30000);
  for (const name of ['boardrender','watchchange']) document.addEventListener(name,()=>{renderLive();renderTiming();});
  loadStudy('/fit-results.json', data=>{ research=data;renderHistory();renderLive(); });
  loadStudy('/execution-results.json', data=>{ timing=data;renderTiming(); });
})();
