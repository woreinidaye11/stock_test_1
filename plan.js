'use strict';

(() => {
  let data, shown = '', request, timer, last = 0, begin = false, revision, answered = [], way = 'tight', saving = false;
  const money = new Intl.NumberFormat('en-US',{style:'currency',currency:'USD',maximumFractionDigits:0});
  const states = {setup:'未开始', open:'可以开新仓', pause:'暂停开新仓', goal:'已翻倍 · 全部卖出', floor:'亏到线 · 全部卖出', over:'本轮到期', quit:'到此为止'};
  const ways = {tight:'回踩', strong:'冲刺'};
  const kinds = {1:'正股', 2:'2 倍 ETF', 3:'3 倍 ETF'};
  const day = value => value.slice(5).replace('-','/');
  const percent = value => Math.round(100*value)+'%';

  function element(tag, value, cls='') {
    const el = document.createElement(tag);
    el.textContent = value;
    el.className = cls;
    return el;
  }

  // Everything goes at once: after a double, at the floor of 冲刺, or when its 63 sessions are over.
  const selling = p => p.state==='goal' || p.state==='floor' || (p.way==='strong' && p.state==='over');
  function when(p, all='') {
    if (p.state==='quit') return `已经卖了就点「已卖出」，还没卖就在下一个开盘${all}卖出。`;
    const due = p.ended || p.state==='over' && p.ends;        // the close that ended the round
    if (!due || due>=p.closed && !p.open) return `下一个开盘${all}卖出。`;
    return due===p.closed ? `按计划今天开盘就该${all}卖出。在 IBKR 核对，还没卖就现在卖。` : `本该${all}卖出了。已经卖了就点「已卖出」，还没卖就在下一个开盘卖。`;
  }

  function lead(p) {
    const r = p.rules, held = p.positions.length;
    if (p.state==='setup') return `填上账户净值，选一种打法就能开始。每轮 ${r.sessions} 个交易日（约一个季度），目标翻倍。`;
    const w = r.ways[p.way], strong = p.way==='strong', free = w.slots-held;
    const start = `本轮从 ${money.format(p.start)} 开始，`;
    if (!p.ready && !p.ended) return start+`上次填的净值是 ${money.format(p.entered)}，${day(p.closed)} 收盘的涨跌还没算进去。先别下新单，看下面每只的说明。`;
    const basis = start+(!p.ready ? `${day(p.closed)} 收盘的净值还算不出来，以 IBKR 为准。` : p.typed ? `按你盘中填的净值算 ${money.format(p.closing)}（${pct(p.change)}）。` : `按 ${day(p.closed)} 收盘算约 ${money.format(p.closing)}（${pct(p.change)}）。`);
    const live = Math.abs(p.live-p.closing)>=1 ? `最新报价估算 ${money.format(p.live)}。` : '';
    const wrong = p.ready ? `如果只是之前的净值填错了，点「更新净值和持仓」，勾选“其实没有到线”。` : '';
    // Only that evening's value can correct the close. A later one says nothing about it.
    const check = !held ? '' : p.ended===p.closed && !p.open ? '这是估算，ETF 分红会让它偏低。先看 IBKR 的净值，没到线就点「更新净值和持仓」填实际数字。' : '退出只看那天的收盘价，之后涨回来也照卖。实际成交以 IBKR 为准。';
    const adds = p.orders.filter(o=>o.add), risen = p.closing>=p.liftAt && !p.typed && !p.raised && p.borrowed<1.3 && p.leverage>=1.1;
    const lines = {
      open: p.pending ? '先把下面的成交或卖出记好，再看新单。' :
        strong && p.session>r.days && !held && p.traded ? '这一轮已经卖完了。点「开始新一轮」重新算。' :
        strong && p.session>r.days && !held ? `每轮只在头 ${r.days} 个交易日买，这一轮没买。点「开始新一轮」重新算。` :
        strong && p.open && adds.some(o=>o.status!=='recorded') ? '今天是计划加仓日。看板不会发单，请在 IBKR 核对实际成交后再点「加好了」。' :
        strong && !p.open && held && risen && !p.listed ? '收盘已经涨过 10%。等收盘扫描完成，这里会给出加仓的股数，睡前再看一次。' :
        strong && !p.open && adds.length ? `账户涨过了 10%。下一个开盘按下面的股数再买一次，借钱加到约 ${p.leverage} 倍。` :
        strong && p.session<=r.days && free>0 ? `先用自己的钱买最强的 ${w.slots} 只，还差 ${free} 只，不借钱。收盘跌到 ${money.format(p.lowAt)} 就全部卖出。` :
        strong ? (p.raised || p.borrowed>=1.3 || p.leverage<1.1 ? `拿住，现在的仓位约是净值的 ${p.borrowed} 倍。` : `拿住。收盘到 ${money.format(p.liftAt)} 就加到 ${p.leverage} 倍，`)+
          `收盘到 ${money.format(p.goalAt)} 或 ${money.format(p.lowAt)}，下一个开盘全部卖出。` :
        free<=0 ? `已经拿满 ${w.slots} 只。` : `还能再买 ${free} 只。`,
      pause: `收盘净值在 ${money.format(p.lowAt)} 或以下，不开新仓，回到上面再恢复。手上的按各自的卖出规则走。`,
      goal: `${p.ended ? day(p.ended)+' ' : ''}收盘已经翻倍。`+(held ? when(p,'全部')+check : '这一轮完成了。可以把赚到的转出来，再决定要不要开始新一轮。')+
        (p.closing<p.goalAt ? wrong : ''),
      floor: `${p.ended ? day(p.ended)+' ' : ''}收盘到了 ${money.format(p.lowAt)} 这条线。`+(held ? when(p,'全部')+check : '这一轮结束了。想再试一次就点「开始新一轮」，名单会重新选。')+
        (p.closing>p.lowAt ? wrong : ''),
      over: strong && held ? `${r.sessions} 个交易日到了。${when(p,'全部')}卖完更新净值，再开始下一轮。` :
        `${r.sessions} 个交易日到了。更新净值，开始下一轮。`+(strong ? '' : '没到卖出条件的持仓可以带过去。'),
      quit: (p.reason==='rounds' ? `已经交易满 ${r.rounds} 轮没有翻倍。` : strong ? `剩下的钱不到第一轮起点的 ${percent(1-w.ruin)}。` : `比第一轮起点少了 ${percent(w.ruin)} 以上。`)+
        '按规则到此为止，不再买新的，也别加钱。'+(held ? strong ? '手上的'+when(p) : '手上的按各自的卖出规则卖完。' : '')
    };
    const near = p.state!=='goal' && p.live>=p.goalAt ? `最新报价已到翻倍线。收盘还在 ${money.format(p.goalAt)} 以上，才在下一个开盘全部卖出。` : '';
    return basis+live+lines[p.state]+near;
  }

  const cancel = '先撤掉它的止损单再卖。';
  function advice(p, item) {
    const stock = item.stock===item.symbol ? '' : item.stock+'（正股）', say = [], strong = p.way==='strong';
    let cls = '';
    const line = valid(item.line) ? `EMA10（${fmt(item.line)}）` : 'EMA10';
    if (item.problem==='split') return ['股价被重新折算过，可能拆股了。先更新股数和买入价'+(strong ? '。' : '，还有止损价。'),'warn'];
    if (item.problem==='kind') return [item.kind+'。','warn'];
    if (item.action==='stop') { say.push(`${stock}碰到过止损价。去 IBKR 看 ${item.symbol} 卖掉没有，触价不一定成交。没卖掉就现在卖，休市时挂到下一个开盘。卖掉后点「已卖出」。`); cls = 'down'; }
    else if (selling(p) || strong && p.state==='quit') { say.push(when(p)+(strong ? '' : cancel)); cls = p.state==='goal' ? 'up' : 'down'; }
    else if (item.action==='sell') {
      const late = item.due<p.closed;
      say.push(`${stock}${day(item.lineDay)} 收盘低于 ${line}，${late ? '本该在次日开盘卖。已经卖了就点「已卖出」，还没卖就在下一个开盘卖' : p.open ? '今天开盘就该卖' : '下一个开盘卖出'}${stock?'，卖的是 '+item.symbol:''}。${cancel}`);
      cls = 'down';
    } else if (item.action==='hold') say.push(strong ? '拿住。只看账户到没到线，不看单只。' : `继续拿。${stock}收盘低于 ${line}，就在次日开盘卖。`);
    if (item.touched && item.action!=='stop') { say.push('买入以来的最低价碰过止损价，先在 IBKR 确认还有没有持仓。'); cls ||= 'warn'; }
    if (item.problem==='quote') { say.push(`没有 ${item.symbol}${stock?' 或 '+item.stock:''} 的行情。把它留在自选里才能判断。`); cls ||= 'warn'; }
    else if (item.problem==='mark') { say.push(`净值还没算上 ${item.symbol} 的涨跌，请更新一次净值。`); cls ||= 'warn'; }
    else if (item.problem) { say.push('还在等最新收盘价。'); cls ||= 'warn'; }
    if (item.late) say.push('行情没有更新，价格以 IBKR 为准。');
    return [say.join(''), cls];
  }

  // The four purchases of 冲刺 fill at the open. The orders of 回踩 wait for their trigger.
  function order(p, o) {
    const fund = o.fund.symbol ? `${o.fund.symbol}（2 倍 ETF）` : '2 倍 ETF', missing = o.fund.symbol ? '' : '没查到成交够大的';
    return valid(o.floor) ? [
      ['触发 / 限价', fmt(o.trigger)+' / '+fmt(o.limit)],
      ['止损', fmt(o.floor), `按触发价买入，碰到约亏 ${money.format(o.loss)}（${o.lossShare}%）`],
      ['融资买正股', o.shares+' 股', '约 '+money.format(o.cost)],
      ['或买 '+fund, '约 '+money.format(o.fund.cost), missing || `碰到止损约跌 ${o.fund.loss}%`]
    ] : o.add ? [
      ['收盘价', fmt(o.trigger)],
      ['再买', o.shares+' 股', '约 '+money.format(o.cost)],
      ['现在有', (p.positions.find(x=>x.symbol===o.symbol)?.shares ?? '—')+' 股']
    ] : [
      ['半年涨幅', valid(o.gain) ? '+'+o.gain+'%' : '—'],
      ['收盘价', fmt(o.trigger)],
      o.shares ? ['买正股', o.shares+' 股', '约 '+money.format(o.cost)] : ['买正股', '一股就超过额度'],
      ...(o.fund.symbol ? [['或买 '+fund, '约 '+money.format(o.fund.cost), '一半的钱，每天涨跌差不多']] : [])
    ];
  }

  const status = {hit:['已碰到触发价，去 IBKR 看是否成交','up'], both:['触发价和止损价都碰过，去 IBKR 确认','warn'],
    recorded:['已记录',''], sent:['已经开盘，去 IBKR 看有没有成交','warn'], waiting:['还没触发',''], unknown:['等待报价','warn']};
  const reasons = {full:'名额已满', room:'剩余额度不够', price:'一股就超过每只的上限', held:'已经持有'};

  function row(title, note, cells, buttons, cls='') {
    const box = element('div','','planRow');
    const name = element('div','');
    name.append(element('b',title), element('small',note,cls));
    box.append(name);
    for (const [label, value, extra, tone, wide] of cells) {
      const cell = element('div','',wide||'');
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

  function together(kind, list) {
    const box = element('div','','roundActions'), button = element('button', kind==='sold' ? '都卖了，一起记' : list.every(o=>o.add) ? '都加好了，一起记' : '都买了正股，一起记');
    button.dataset.all = kind;
    box.append(button);
    return box;
  }

  function render(p) {
    $('round').hidden = $('roundLink').hidden = false;
    $('round').classList.remove('lost');
    const w = p.rules.ways[p.way], strong = p.way==='strong';
    const full = p.state==='open' && p.positions.length>=w.slots;
    const late = strong && p.session>p.rules.days;
    text('roundSpan', p.state==='setup' ? '' : `${ways[p.way]} · 第 ${p.round} 轮 · 第 ${Math.max(1,Math.min(p.session,p.rules.sessions))} / ${p.rules.sessions} 个交易日，到 ${day(p.ends)}`);
    const ask = p.state==='open' && p.pending;
    const wait = !p.ready && p.state!=='setup' && !p.ended;
    text('roundState', ask ? '先确认成交' : wait ? '等收盘价' : full || strong && p.state==='open' && late ? !strong ? '已拿满' : p.positions.length ? '拿住' : p.traded ? '已卖完' : '没有买入' : p.ended && !p.positions.length ? {goal:'已翻倍',floor:'这一轮结束了'}[p.state] || states[p.state] : states[p.state]);
    $('roundState').className = 'pill'+(ask || wait ? ' warn' : {open:' match',goal:' up',pause:' warn',floor:' warn',quit:' warn',over:' warn'}[p.state]||'');
    text('roundLead', (p.warning ? p.warning+' ' : '')+lead(p));
    const risk = [];
    if (p.state==='open' || p.state==='pause') {
      if (p.protect) risk.push(p.raised ? `加过仓了，卖出线提高到本轮起点 ${money.format(p.lowAt)}。收盘才判断，第二天开盘才卖，碰上大跌仍可能亏一两成。` :
        '你选了加仓后提高卖出线。记下加仓的股数以后才会提高。');
      const unanswered = p.pending || p.open && p.orders.some(o=>o.add && o.status!=='recorded');      // the real position may be larger
      if (p.ready && !p.typed && !unanswered && p.closing>0 && p.borrowed>0)
        risk.push(`按正股算，现在的仓位约是净值的 ${p.borrowed} 倍。正股一天都跌 5% 的话，大约亏 ${money.format(p.borrowed*.05*p.closing)}（${fmt(p.borrowed*5)}%）。`);
    }
    $('roundRisk').hidden = !risk.length;
    text('roundRisk', risk.join(''));
    $('roundTrack').hidden = p.state==='setup';
    if (p.state!=='setup') {
      const low = 1-p.lowAt/p.start, spot = change => Math.max(0,Math.min(100,(change/100+low)/(p.rules.goal+low)*100))+'%';
      $('trackNow').style.left = spot(p.change);
      $('trackBase').style.left = spot(0);
      $('trackLift').hidden = !strong || p.borrowed>=1.3 || !!p.raised || p.leverage<1.1;
      $('trackLift').style.left = spot(100*(p.liftAt/p.start-1));
      text('trackStop',(strong ? '全卖 ' : '暂停 ')+money.format(p.lowAt));
      text('trackGoal','翻倍 '+money.format(p.goalAt));
    }
    const held = $('roundHeld'), orders = $('roundOrders');
    held.replaceChildren();
    orders.replaceChildren();
    if (p.positions.length) held.append(element('h3','持仓'));
    if (selling(p) && p.positions.length>1) held.append(together('sold', p.positions));
    p.positions.forEach((item,i) => {
      const [say, cls] = advice(p,item);
      held.append(row(item.symbol, kinds[item.multiple], [
        ['买入', fmt(item.entry), `${item.shares} 股 · ${day(item.day)}`],
        [item.pricedAt ? (sessions[item.basis] || '盘外')+' '+etDay.format(item.pricedAt*1000)+' '+et.format(item.pricedAt*1000)+' 美东' : '最近报价', fmt(item.price), pct(item.gain), direction(item.gain)],
        valid(item.stop) ? [item.stock===item.symbol ? '止损' : `止损（${item.stock} 的价格）`, fmt(item.stop)] : ['正股', item.stock],
        ['现在该做', say, '', cls, 'say']
      ], [['已卖出','sold',i]]));
    });
    if (p.filled?.length) {
      orders.append(element('h3','之前给过的单，逐笔确认'));
      orders.append(element('p','以 IBKR 的成交记录为准。全部答完才会出新单。','hint'));
      const notes = {hit:['碰到过触发价',''], both:['触发价和止损价都碰过','warn'], unknown:['还没拿到那天的行情','warn'], sent:['开盘市价单，去 IBKR 看有没有成交','warn']};
      if (p.filled.length>1 && p.filled.every(o=>!valid(o.floor))) orders.append(together('filled', p.filled));
      p.filled.forEach((o,i) => orders.append(row(o.symbol, `美东 ${day(o.day)}`, [
        ...(valid(o.floor) ? [['触发价',fmt(o.trigger)], ['止损',fmt(o.floor)]] : [[o.add ? '计划再买' : '计划买正股', o.shares+' 股', '约 '+money.format(o.cost)]]),
        ['那天的行情', ...[notes[o.state][0],'',notes[o.state][1]]]
      ], o.add ? [['加好了','filled',i+':1'],['没加','missed',o.symbol+' '+o.day]] :
        [['买了正股','filled',i+':1'],['买了 2 倍 ETF','filled',i+':2'],['没买到','missed',o.symbol+' '+o.day],['买了又卖了','closed',i]])));
    }
    if (p.state==='open' && (p.orders.length || !full && !late)) {
      orders.append(element('h3',`美东 ${day(p.target)} 常规盘的单`));
      if (!p.listed) orders.append(element('p', p.open ? '盘中不出新单，收盘后再算下一场的。' : p.pending ? '先确认上面的成交和卖出，再算新单。' :
        !p.ready ? '等持仓的收盘价确认后再算。' : !p.scan ? '等最近一次收盘扫描完成。' : `还有 ${p.scan.incomplete} 只的收盘价没确认，等下一轮扫描。`,'hint'));
      else if (p.open && p.orders.length>1 && strong && p.orders.every(o=>o.status!=='recorded')) orders.append(together('bought', p.orders));
      else if (!p.orders.length) orders.append(element('p', !strong && p.scan && p.scan.count<p.scan.minimum ?
        `没有。近三日回升 ${p.scan.count} 次，不到 ${p.scan.minimum} 次，规则是不买。` : '没有能挂的单。','hint'));
      p.orders.forEach((o,i) => {
        const [note, cls] = p.open ? status[o.status] || ['收盘后已定好',''] : [strong ? '挂开盘市价单' : '开盘前挂好，当天有效',''];
        orders.append(row(o.symbol, note, order(p,o), !p.open && strong && !o.add ? [['不要这只','leave',o.symbol]] : !p.open || o.status==='recorded' ? [] : o.add ? [['加好了','bought',i+':1']] :
          [['买了正股','bought',i+':1'],['买了 2 倍 ETF','bought',i+':2']], cls));
      });
      const less = p.orders.filter(o=>o.was);
      if (less.length && !p.open) orders.append(element('p',`${less.map(o=>`${o.symbol} 从 ${o.was} 股减到 ${o.shares} 股`).join('，')}。已经挂了的先改过来。`,'warn'));
      const groups = {};
      for (const [symbol, why] of Object.entries(p.skipped || {})) (groups[why] ||= []).push(symbol);
      for (const [why, names] of Object.entries(groups)) orders.append(element('p',`${reasons[why]}，不挂：${names.join('、')}`,'hint'));
    }
    if (p.cancel?.length) orders.append(element('p',`已经挂了 ${p.cancel.join('、')} 的话，先撤掉，现在不买了。`,'warn'));
    text('roundBegin', p.state==='setup' ? '开始第一轮' : '开始新一轮');
    $('roundBegin').hidden = strong && p.positions.length>0;       // everything is sold before the next round
    for (const part of document.querySelectorAll('#round [data-way]')) part.hidden = p.state!=='setup' && part.dataset.way!==p.way;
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

  const boxes = [1,2,3,4].map(n => {
    const box = $('holding').content.firstElementChild.cloneNode(true);
    box.querySelector('legend').textContent = '持仓 '+n;
    $('holdings').append(box);
    return box;
  });
  const field = (box, name) => box.querySelector(`[name=${name}]`);
  function kind(box) {
    const fund = field(box,'multiple').value!=='1';
    field(box,'stock').parentElement.hidden = !fund;
    box.querySelector('.stopLabel').textContent = fund ? '止损价（填正股的价格）' : '止损价';
    field(box,'stop').parentElement.hidden = way==='strong';
  }

  function play(chosen) {
    way = chosen;
    $('protectOption').hidden = way!=='strong';
    boxes.forEach((box,i) => { box.hidden = i>=data.rules.ways[way].slots; kind(box); });
    $('stopHint').hidden = way==='strong';
  }

  function open(positions, fresh, answers=[], sold=false, guessed=false) {
    const slots = data.rules.ways[data.way || 'tight'].slots;
    if (positions.length>slots) return notify(`已经记了 ${slots} 只。先点「已卖出」清掉一只，再记这一只。`);
    answered = answers;
    begin = fresh || data.state==='setup';
    revision = data.revision;      // of what the form shows. The page behind it keeps updating.
    const running = begin && !['setup','goal','floor','over','quit'].includes(data.state);
    text('accountTitle', begin ? (data.state==='setup' ? '开始第一轮' : '开始新一轮') : '更新净值和持仓');
    $('accountWarning').hidden = !running;
    $('equity').value = '';
    $('equity').placeholder = data.live ? '上次估算 '+Math.round(data.live) : '';
    $('startEquity').value = data.start ?? '';
    $('startEquity').disabled = $('startEquity').parentElement.hidden = begin;
    $('leverage').value = data.leverage ?? data.rules.leverage;
    $('closedTrade').checked = sold;
    $('undoGoal').checked = false;
    $('undoGoal').parentElement.hidden = begin || !data.ended;
    $('ways').hidden = !begin;
    $('protect').checked = false;
    $('soldHint').hidden = $('closedTrade').parentElement.hidden = data.state==='setup';
    for (const choice of document.querySelectorAll('[name=way]')) choice.checked = choice.value===(data.way || 'tight');
    boxes.forEach((box,i) => {
      const p = positions[i];
      for (const name of ['symbol','stock','shares','entry','stop','day']) field(box,name).value = p?.[name] ?? '';
      if (p && p.stock===p.symbol) field(box,'stock').value = '';
      field(box,'multiple').value = p?.multiple ?? 1;
    });
    play(data.way || 'tight');
    $('heldNow').open = !begin || positions.length>0;
    $('guessHint').hidden = !guessed;
    text('accountError','');
    $('account').showModal();
  }

  function read() {
    const held = [];
    boxes.forEach((box,i) => {
      const symbol = field(box,'symbol').value.trim();
      if (box.hidden) {
        if (symbol) throw Error(`「${ways[way]}」最多拿 ${data.rules.ways[way].slots} 只。先卖掉多出来的，或者换一种打法。`);
        return;
      }
      const typed = ['stock','shares','entry'].some(name=>field(box,name).value);
      if (!symbol && !typed) return;
      if (!symbol) throw Error(`持仓 ${i+1} 没填代码。已经卖出的话，把这一行全部清空。`);
      const numbers = Object.fromEntries(['shares','entry',...(way==='tight' ? ['stop'] : [])].map(name=>[name,field(box,name).valueAsNumber]));
      if (!Object.values(numbers).every(valid)) throw Error(`请填完 ${symbol.toUpperCase()} 的股数、买入价${way==='tight' ? '和止损价' : ''}。`);
      const multiple = Number(field(box,'multiple').value);
      held.push({symbol, ...numbers, day:field(box,'day').value, multiple, stock:multiple>1 ? field(box,'stock').value.trim() : ''});
    });
    const result = {equity:$('equity').valueAsNumber, leverage:$('leverage').valueAsNumber, positions:held, revision, answered,
      closed:$('closedTrade').checked, undo:$('undoGoal').checked};
    if (begin) Object.assign(result, {begin:true, way, protect:way==='strong' && $('protect').checked});
    else if (valid($('startEquity').valueAsNumber)) result.start = $('startEquity').valueAsNumber;
    return result;
  }

  // A fund is bought at its own price and share count, so only the stock and its stop can be filled in.
  function record(list, multiple, bought) {
    const held = data.positions.map(p => ({...p}));
    for (const o of list) {
      const old = o.add && held.find(p => p.symbol===o.symbol);
      if (old) {
        old.entry = Number(((old.entry*old.shares+o.trigger*o.shares)/(old.shares+o.shares)).toFixed(2));
        old.shares += o.shares;
      } else held.push(multiple==='1' ? {symbol:o.symbol, stock:o.symbol, shares:o.shares, entry:o.trigger, stop:o.floor, day:o.day || bought, multiple:1} :
        {symbol:o.fund.symbol, stock:o.symbol, stop:o.floor, day:o.day || bought, multiple:2});
    }
    open(held, false, list.map(o => ({symbol:o.symbol, day:o.day || bought})), false, true);
  }

  function notify(message) {
    text('roundNote',message);
    $('roundNote').hidden = !message;
  }

  async function missed(o) {
    try { await send('plan',{dismiss:true, answered:[{symbol:o.symbol, day:o.day}]}); await load(); }
    catch (err) { notify(err.message); }
  }

  async function leaveOut(symbol) {
    try { await send('plan',{leave:true, symbol}); await load(); }
    catch (err) { notify(err.message); }
  }

  $('roundEdit').onclick = () => open(data.positions,false);
  $('roundBegin').onclick = () => open(data.positions,true);
  $('round').addEventListener('click', e => {
    if (e.detail>1) return;         // the rows move after an answer, so a double click would hit the next one
    const {sold, bought, filled, missed:none, closed, all, leave} = e.target.dataset;
    if (leave!==undefined) return leaveOut(leave);
    if (e.target.closest('button')) notify('');
    if (sold!==undefined) open(data.positions.filter((_,i)=>i!==Number(sold)),false);
    if (bought!==undefined) { const [i,m] = bought.split(':'); record([data.orders[i]],m,data.target); }
    if (filled!==undefined) { const [i,m] = filled.split(':'); record([data.filled[i]],m); }
    if (all==='sold') open([],false);
    else if (all!==undefined) record((all==='filled' ? data.filled : data.orders).filter(o=>o.shares),'1',data.target);
    if (none!==undefined) { const [symbol, answered] = none.split(' '); missed({symbol, day:answered}); }
    if (closed!==undefined) { const o = data.filled[closed]; open(data.positions,false,[{symbol:o.symbol, day:o.day}],true); }
  });
  for (const box of boxes) field(box,'multiple').onchange = () => kind(box);
  for (const choice of document.querySelectorAll('[name=way]')) choice.onchange = () => play(choice.value);
  function busy(on) {
    saving = on;
    $('accountSave').disabled = $('accountCancel').disabled = on;
  }
  $('accountCancel').onclick = () => $('account').close();
  $('account').addEventListener('cancel', e => { if (saving) e.preventDefault(); });
  $('accountForm').onsubmit = async e => {
    e.preventDefault();
    if (saving) return;
    let body;
    try { body = read(); } catch (err) { return text('accountError',err.message); }
    busy(true);
    text('accountError','正在保存并核对代码…');
    try {
      await send('plan',body,30000);
      $('account').close();
      await load();
    } catch (err) {
      // No answer: it may have been saved all the same. Look before asking for another try.
      if (err.unanswered) {
        await load();
        if ((data.revision ?? 0)>(body.revision ?? 0) && data.entered===body.equity) $('account').close();
        else text('accountError','没有收到回应，页面上也没看到这次的内容。请稍等再保存一次。');
      } else text('accountError',err.message);
    } finally { busy(false); }
  };
  document.addEventListener('kantu:plan',load);
  document.addEventListener('kantu:screen',load);
  // Quotes move every few seconds. The plan only needs them while something is held or could trigger.
  document.addEventListener('kantu:board',()=>{ if ((data?.positions.length || data?.orders.length) && Date.now()-last>10000) load(); });
  document.addEventListener('visibilitychange',()=>{ if (!document.hidden) load(); });
  load();
})();
