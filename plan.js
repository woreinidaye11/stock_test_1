'use strict';

(() => {
  let data, shown = '', request, timer, last = 0, begin = false, revision;
  const money = new Intl.NumberFormat('en-US',{style:'currency',currency:'USD',maximumFractionDigits:0});
  const states = {setup:'未开始', open:'可以开新仓', pause:'暂停开新仓', goal:'已翻倍 · 全部卖出', over:'本轮到期', quit:'到此为止'};
  const kinds = {1:'正股', 2:'2 倍 ETF', 3:'3 倍 ETF'};
  const day = value => value.slice(5).replace('-','/');
  const percent = value => Math.round(100*value)+'%';

  function element(tag, value, cls='') {
    const el = document.createElement(tag);
    el.textContent = value;
    el.className = cls;
    return el;
  }

  function lead(p) {
    const r = p.rules, held = p.positions.length;
    if (p.state==='setup') return `填上账户净值就能开始。每轮 ${r.sessions} 个交易日（约一个季度），最多同时拿 ${r.slots} 只，目标翻倍，亏 ${percent(r.pause)} 暂停开新仓。`;
    const basis = `本轮从 ${money.format(p.start)} 开始，按 ${day(p.closed)} 收盘算约 ${money.format(p.closing)}（${pct(p.change)}）。`;
    const live = p.ready && Math.abs(p.live-p.closing)>=1 ? `最新报价估算 ${money.format(p.live)}。` : '';
    const lines = {
      open: p.pending ? '先把下面的成交或卖出记好，再看新单。' : held>=r.slots ? `已经拿满 ${r.slots} 只。` : `还能再买 ${r.slots-held} 只。`,
      pause: `收盘净值在 ${money.format(p.pauseAt)} 或以下，不开新仓，回到上面再恢复。手上的按各自的卖出规则走。`,
      goal: held ? `${day(p.reached || p.closed)} 收盘已经翻倍，下一个开盘全部卖出。` : '这一轮完成了。可以把赚到的转出来，再决定要不要开始新一轮。',
      over: '63 个交易日到了。更新净值，开始下一轮。没到卖出条件的持仓可以带过去。',
      quit: (p.reason==='rounds' ? `已经交易满 ${r.rounds} 轮没有翻倍。` : `比第一轮起点少了 ${percent(r.ruin)} 以上。`)+
        '按规则到此为止，不再买新的，也别加钱。'+(held ? '手上的按各自的卖出规则卖完。' : '')
    };
    const near = p.state!=='goal' && p.ready && p.live>=p.goalAt ? `最新报价已到翻倍线。收盘还在 ${money.format(p.goalAt)} 以上，才在下一个开盘全部卖出。` : '';
    return basis+live+lines[p.state]+near;
  }

  function advice(p, item) {
    const stock = item.stock===item.symbol ? '' : item.stock+'（正股）', say = [];
    let cls = '';
    const line = valid(item.line) ? `EMA10（${fmt(item.line)}）` : 'EMA10';
    if (item.problem==='split') return ['股价被重新折算过，可能拆股了。先更新股数、买入价和止损价。','warn'];
    if (item.action==='stop') { say.push(`${stock}碰到过止损价。去 IBKR 确认 ${item.symbol} 已经卖出。`); cls = 'down'; }
    else if (p.state==='goal') { say.push(p.open ? '已经翻倍，今天开盘就该卖出。' : '已经翻倍，下一个开盘卖出。'); cls = 'up'; }
    else if (item.action==='sell') {
      const when = p.open && item.due===p.closed ? '今天开盘就该卖' : item.due < p.closed ? '本该在次日开盘卖，还没卖就在下一个开盘卖' : '下一个开盘卖出';
      say.push(`${stock}${day(item.lineDay)} 收盘低于 ${line}，${when}${stock?'，卖的是 '+item.symbol:''}。`);
      cls = 'down';
      if (item.due < p.closed) say.push('已经卖了就点「已卖出」。');
    } else if (item.action==='hold') say.push(`继续拿。${stock}收盘低于 ${line}，就在次日开盘卖。`);
    if (item.touched && item.action!=='stop') { say.push('买入当天的最低价碰过止损价，先在 IBKR 确认还有没有持仓。'); cls ||= 'warn'; }
    if (!item.action) { say.push(`没有 ${item.stock} 的行情。把它留在自选里才能判断。`); cls = 'warn'; }
    else if (item.problem==='mark') { say.push(`净值还没算上 ${item.symbol} 的涨跌，请更新一次净值。`); cls ||= 'warn'; }
    else if (item.problem) { say.push('还在等最新收盘价。'); cls ||= 'warn'; }
    if (item.late) say.push('行情没有更新，价格以 IBKR 为准。');
    return [say.join(''), cls];
  }

  const status = {hit:['已碰到触发价，去 IBKR 看是否成交','up'], both:['触发价和止损价都碰过，去 IBKR 确认','warn'],
    recorded:['已记录',''], waiting:['还没触发',''], unknown:['等待报价','warn']};
  const reasons = {full:'名额已满', room:'剩余额度不够', price:'一股就超过每只的上限', held:'已经持有'};

  function row(title, note, cells, buttons, cls='') {
    const box = element('div','','planRow');
    const name = element('div','');
    name.append(element('b',title), element('small',note,cls));
    box.append(name);
    for (const [label, value, extra, tone] of cells) {
      const cell = element('div','');
      cell.append(element('small',label), element('span',value,tone||''));
      if (extra) cell.append(element('small',extra));
      box.append(cell);
    }
    const actions = element('div','','rowActions');
    for (const [label, key, value] of buttons) {
      const button = element('button',label);
      button.dataset[key] = value;
      actions.append(button);
    }
    box.append(actions);
    return box;
  }

  function render(p) {
    $('round').hidden = $('roundLink').hidden = false;
    $('round').classList.remove('lost');
    const full = p.state==='open' && p.positions.length>=p.rules.slots;
    text('roundSpan', p.state==='setup' ? '' : `第 ${p.round} 轮 · 第 ${Math.max(1,Math.min(p.session,p.rules.sessions))} / ${p.rules.sessions} 个交易日，到 ${day(p.ends)}`);
    const ask = p.state==='open' && p.pending;
    text('roundState', ask ? '先更新净值' : full ? '已拿满' : states[p.state]);
    $('roundState').className = 'pill'+(ask ? ' warn' : {open:' match',goal:' up',pause:' warn',quit:' warn',over:' warn'}[p.state]||'');
    text('roundLead', (p.warning ? p.warning+' ' : '')+lead(p));
    $('roundTrack').hidden = p.state==='setup';
    if (p.state!=='setup') {
      const spot = change => Math.max(0,Math.min(100,(change/100+p.rules.pause)/(p.rules.goal+p.rules.pause)*100))+'%';
      $('trackNow').style.left = spot(p.change);
      $('trackBase').style.left = spot(0);
      text('trackStop','暂停 '+money.format(p.pauseAt));
      text('trackGoal','翻倍 '+money.format(p.goalAt));
    }
    const held = $('roundHeld'), orders = $('roundOrders');
    held.replaceChildren();
    orders.replaceChildren();
    if (p.positions.length) held.append(element('h3','持仓'));
    p.positions.forEach((item,i) => {
      const [say, cls] = advice(p,item);
      held.append(row(item.symbol, kinds[item.multiple], [
        ['买入', fmt(item.entry), `${item.shares} 股 · ${day(item.day)}`],
        ['现价', fmt(item.price), pct(item.gain), direction(item.gain)],
        [item.stock===item.symbol ? '止损' : `止损（${item.stock} 的价格）`, fmt(item.stop)],
        ['现在该做', say, '', cls]
      ], [['已卖出','sold',i]]));
    });
    if (p.filled?.length) {
      orders.append(element('h3',`美东 ${day(p.filled[0].day)} 触发过的单`));
      orders.append(element('p','买到了就记下来。没买到，或者买入后已经止损卖出，点「更新净值和持仓」填现在的净值。','hint'));
      p.filled.forEach((o,i) => orders.append(row(o.symbol, o.state==='both' ? '也碰过止损价' : '以 IBKR 成交为准', [
        ['触发价',fmt(o.trigger)], ['止损',fmt(o.floor)],
        ['先确认', o.state==='both' ? '可能买入后又止损卖出了。看 IBKR 还有没有持仓。' : '看 IBKR 的实际成交价和股数。', '', o.state==='both'?'warn':'']
      ], [['买了正股','filled',i+':1'],['买了 2 倍 ETF','filled',i+':2']], o.state==='both'?'warn':'')));
    }
    if (p.state==='open' && (p.orders.length || !full)) {
      orders.append(element('h3',`美东 ${day(p.target)} 常规盘的单`));
      if (!p.orders.length) orders.append(element('p', p.pending ? '先记下成交或卖出，更新净值，再算新单。' :
        !p.ready ? '等持仓的收盘价和净值确认后再算。' : !p.scan ? '等最近一次收盘扫描完成。' :
        p.scan.count<p.scan.minimum ? `没有。近三日回升 ${p.scan.count} 次，不到 ${p.scan.minimum} 次，规则是不买。` :
        '没有能挂的单。','hint'));
      p.orders.forEach((o,i) => {
        const [note, cls] = p.open ? status[o.status] || ['开盘前已定好',''] : ['开盘前挂好，当天有效',''];
        orders.append(row(o.symbol, note, [
          ['触发 / 限价', fmt(o.trigger)+' / '+fmt(o.limit)],
          ['止损', fmt(o.floor), `按触发价买入，碰到约亏 ${money.format(o.loss)}（${o.lossShare}%）`],
          ['融资买正股', o.shares+' 股', '约 '+money.format(o.cost)],
          ['或买 2 倍 ETF', '约 '+money.format(o.fund.cost), `碰到止损约跌 ${o.fund.loss}%`]
        ], o.status==='recorded' ? [] : [['买了正股','bought',i+':1'],['买了 2 倍 ETF','bought',i+':2']], cls));
      });
      const groups = {};
      for (const [symbol, why] of Object.entries(p.skipped || {})) (groups[why] ||= []).push(symbol);
      for (const [why, names] of Object.entries(groups)) orders.append(element('p',`${reasons[why]}，不挂：${names.join('、')}`,'hint'));
    }
    text('roundBegin', p.state==='setup' ? '开始第一轮' : '开始新一轮');
    $('roundEdit').hidden = p.state==='setup';
  }

  function lost() {
    $('round').classList.add('lost');
    text('roundState','连接中断');
    $('roundState').className = 'pill warn';
    text('roundLead',`连接中断。下面是 ${local.format(last)} 的内容，下单前先等它恢复。`);
    for (const button of $('round').querySelectorAll('button')) button.disabled = true;
    shown = '';
  }

  async function load() {
    clearTimeout(timer);
    request?.abort();
    const mine = request = new AbortController();
    const limit = setTimeout(()=>mine.abort(),6000);
    let failed = false;
    try {
      const reply = await fetch('api/plan',{cache:'no-store',signal:mine.signal});
      if (!reply.ok) throw Error();
      const body = await reply.text();
      if (mine!==request) return;
      last = Date.now();
      if (body!==shown) {
        // Redraw only on a change, and keep the keyboard where it was.
        const focus = document.activeElement?.closest('#round button')?.dataset;
        const key = focus && Object.keys(focus)[0], value = key && focus[key];
        data = JSON.parse(body);
        for (const button of $('round').querySelectorAll('button')) button.disabled = false;
        render(data);
        shown = body;
        if (key) [...$('round').querySelectorAll('button')].find(b=>b.dataset[key]===value)?.focus({preventScroll:true});
      }
    } catch {
      if (mine!==request) return;
      failed = true;
      if (data) lost();
    } finally {
      clearTimeout(limit);
      if (mine===request) timer = setTimeout(load, failed ? 5000 : streaming ? 60000 : 20000);
    }
  }

  const boxes = [...document.querySelectorAll('#account fieldset')];
  const field = (box, name) => box.querySelector(`[name=${name}]`);
  function kind(box) {
    const fund = field(box,'multiple').value!=='1';
    field(box,'stock').parentElement.hidden = !fund;
    box.querySelector('.stopLabel').textContent = fund ? '止损价（填正股的价格）' : '止损价';
  }

  function open(positions, fresh) {
    begin = fresh || data.state==='setup';
    revision = data.revision;      // of what the form shows. The page behind it keeps updating.
    const running = begin && data.state!=='setup' && data.state!=='goal' && data.state!=='over' && data.state!=='quit';
    text('accountTitle', begin ? (data.state==='setup' ? '开始第一轮' : '开始新一轮') : '更新净值和持仓');
    $('accountWarning').hidden = !running;
    $('equity').value = '';
    $('equity').placeholder = data.live ? '上次估算 '+Math.round(data.live) : '';
    $('startEquity').value = data.start ?? '';
    $('startEquity').disabled = $('startEquity').parentElement.hidden = begin;
    $('leverage').value = data.leverage ?? data.rules.leverage;
    $('closedTrade').checked = $('undoGoal').checked = false;
    $('undoGoal').parentElement.hidden = begin || !data.reached;
    boxes.forEach((box,i) => {
      const p = positions[i];
      for (const name of ['symbol','stock','shares','entry','stop','day']) field(box,name).value = p?.[name] ?? '';
      if (p && p.stock===p.symbol) field(box,'stock').value = '';
      field(box,'multiple').value = p?.multiple ?? 1;
      kind(box);
    });
    text('accountError','');
    $('account').showModal();
  }

  function read() {
    const held = [];
    boxes.forEach((box,i) => {
      const symbol = field(box,'symbol').value.trim();
      const typed = ['stock','shares','entry'].some(name=>field(box,name).value);
      if (!symbol && !typed) return;
      if (!symbol) throw Error(`持仓 ${i+1} 没填代码。已经卖出的话，把这一行全部清空。`);
      const numbers = Object.fromEntries(['shares','entry','stop'].map(name=>[name,field(box,name).valueAsNumber]));
      if (!Object.values(numbers).every(valid)) throw Error(`请填完 ${symbol.toUpperCase()} 的股数、买入价和止损价。`);
      const multiple = Number(field(box,'multiple').value);
      held.push({symbol, ...numbers, day:field(box,'day').value, multiple, stock:multiple>1 ? field(box,'stock').value.trim() : ''});
    });
    const result = {equity:$('equity').valueAsNumber, leverage:$('leverage').valueAsNumber, positions:held, revision,
      closed:$('closedTrade').checked, undo:$('undoGoal').checked};
    if (begin) result.begin = true;
    else if (valid($('startEquity').valueAsNumber)) result.start = $('startEquity').valueAsNumber;
    return result;
  }

  // A fund is bought at its own price and share count, so only the stock and its stop can be filled in.
  function record(o, multiple, bought) {
    open([...data.positions, multiple==='1' ? {symbol:o.symbol, stock:o.symbol, shares:o.shares, entry:o.trigger, stop:o.floor, day:bought, multiple:1} :
      {stock:o.symbol, stop:o.floor, day:bought, multiple:2}], false);
  }

  $('roundEdit').onclick = () => open(data.positions,false);
  $('roundBegin').onclick = () => open(data.positions,true);
  $('round').addEventListener('click', e => {
    const {sold, bought, filled} = e.target.dataset;
    if (sold!==undefined) open(data.positions.filter((_,i)=>i!==Number(sold)),false);
    if (bought!==undefined) { const [i,m] = bought.split(':'); record(data.orders[i],m,data.target); }
    if (filled!==undefined) { const [i,m] = filled.split(':'); record(data.filled[i],m,data.filled[i].day); }
  });
  for (const box of boxes) field(box,'multiple').onchange = () => kind(box);
  $('accountCancel').onclick = () => $('account').close();
  $('accountForm').onsubmit = async e => {
    e.preventDefault();
    $('accountSave').disabled = true;
    text('accountError','正在保存并核对代码…');
    try {
      await send('plan',read(),20000);
      $('account').close();
      await load();
    } catch (err) { text('accountError',err.message); }
    finally { $('accountSave').disabled = false; }
  };
  document.addEventListener('kantu:plan',load);
  document.addEventListener('kantu:screen',load);
  // Quotes move every few seconds. The plan only needs them while something is held or could trigger.
  document.addEventListener('kantu:board',()=>{ if ((data?.positions.length || data?.orders.length) && Date.now()-last>10000) load(); });
  document.addEventListener('visibilitychange',()=>{ if (!document.hidden) load(); });
  load();
})();
