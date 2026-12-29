'use strict';

(() => {
  const size = 15;
  let data, filter = 'hits', theme = '', page = 0, timer, pending;
  function matches(row, key) {
    if (key==='plan') return !!data?.latest?.strategy?.plan.candidates[row.symbol];
    if (key==='short') return row.side==='short';
    if (key==='both') return !!row.side;
    return key==='all' || (key==='hits' ? !!row.signal : row.signal===key);
  }

  function element(tag,value,cls='') {
    const el = document.createElement(tag);
    el.textContent = value;
    el.className = cls;
    return el;
  }

  const seoul = new Intl.DateTimeFormat('zh-CN', {
    timeZone:'Asia/Seoul', hourCycle:'h23', hour:'2-digit', minute:'2-digit', second:'2-digit'
  });
  const won = new Intl.NumberFormat('zh-CN',{maximumFractionDigits:2});
  function renderKorea(info) {
    const {rows,state,direction:pair,meanRelative}=info;
    const live=state==='open';
    const stateLabel={open:'盘中',closed:'收盘回看',stale:'行情滞后或不同步',missing:'暂无完整报价'};
    text('krState',[rows[0]?.day,stateLabel[state]].filter(Boolean).join(' · '));
    $('krState').className='pill'+(live?' match':'');
    const cards=$('krCards');
    cards.replaceChildren();
    for (const r of rows) {
      const box=element('div','','krQuote');
      const title=element('div','','title');
      title.append(element('b',r.name),element('small',seoul.format(r.asOf*1000),'hint'));
      const price=element('div','','title');
      price.append(element('strong',won.format(r.price)+(r.symbol==='KOSPI'?' 点':'')),element('b',pct(r.change),direction(r.change)));
      const gap=element('span','开盘 '+won.format(r.open)+' ('+pct(r.gap)+')');
      const ref=element('span','开盘至今 '+pct(r.rebound));
      const range=element('span','区间 '+won.format(r.low)+' – '+won.format(r.high));
      const rel=valid(r.relative) ? '较大盘 '+signed(r.relative)+' 个百分点' :
        r.symbol==='KOSPI' ? '韩国大盘基准' : '相对强度暂停';
      box.append(title,price,gap,ref,range,element('b',rel,direction(r.relative)));
      cards.append(box);
    }
    const summary = {weaker:'两股均弱于 KOSPI',stronger:'两股均强于 KOSPI',mixed:'两股相对表现分化或持平'}[pair];
    text('krNote',(summary ? summary+'，平均相差 '+signed(meanRelative)+' 个百分点。' : '等待时间一致的有效报价。')+
      'Naver Finance · 行情可能延迟。韩股强弱仅作参考，不参与美股信号判定。');
  }

  let krTimer, krRequest;
  async function updateKorea() {
    clearTimeout(krTimer);
    krRequest?.abort();
    if (!$('korea').open) { krRequest = null; return; }
    const request=krRequest=new AbortController();
    const timeout=setTimeout(()=>request.abort(),6000);
    try {
      const response=await fetch('api/korea',{cache:'no-store',signal:request.signal});
      if (!response.ok) throw Error();
      const info=await response.json();
      if (request===krRequest) renderKorea(info);
    } catch {
      if (request===krRequest) {
        renderKorea({rows:[],state:'missing'});
        text('krNote','暂时无法读取韩国行情，稍后自动重试。');
      }
    } finally {
      clearTimeout(timeout);
      if (request===krRequest) krTimer=setTimeout(updateKorea,streaming?60000:15000);
    }
  }

  document.addEventListener('kantu:korea', e => {
    if (!$('korea').open) return;
    if (!e.detail?.korea) return updateKorea();
    clearTimeout(krTimer);
    krRequest?.abort();
    krRequest = null;
    renderKorea(e.detail.korea);
    krTimer = setTimeout(updateKorea,60000);
  });

  function renderChips(day, chips, source) {
    const box=$('chipContext');
    box.hidden=!chips || !day;
    if (box.hidden) return;
    const directionLabel={up:'偏强',down:'偏弱',mixed:'两只方向冲突',none:'未触发'};
    const label=source+'日线 · '+day+' · 半导体'+directionLabel[chips.state];
    const names=chips.signals.map(s=>s.symbol+(s.side==='long'?' 偏多':' 偏空')+(s.confirmed?'':'（暂估）'));
    const from=names.length ? names.join('、') : '未出现回踩回升或反弹失败';
    const target=chips.focus ? ' · 对应观察 '+chips.focus : '';
    box.replaceChildren(element('b',label),element('span',from+target));
  }

  function renderMarket(last, names) {
    renderFunds(last,names);
    text('themeDate',last ? '美东 '+last.day+' · 点击查看成分' : '等待美股扫描');
    const panel = $('themes');
    panel.replaceChildren();
    const groups = last?.themes || [];
    if (!groups.length) panel.textContent = '等待完整扫描…';
    else {
      const header = element('div','','themeRow hint');
      for (const title of ['主题 / 领涨','今日相对','5 日相对','上涨','额比'])
        header.append(element('span',title));
      panel.append(header);
    }
    const scale = Math.max(...groups.map(g=>Math.abs(g.relative)),0.01);
    for (const g of groups) {
      const row = element('button','','themeRow');
      row.dataset.theme = g.name;
      row.setAttribute('aria-pressed',g.name===theme);
      row.title = '当日均涨跌 '+pct(g.change)+' · 覆盖 '+g.members.length+'/'+g.total+' · '+g.members.join(', ');
      const name = element('span',g.name);
      name.append(element('small',g.members[0]));
      const relative = element('span',signed(g.relative),direction(g.relative));
      const bar = element('i','');
      bar.style.width = (100*Math.abs(g.relative)/scale)+'%';
      relative.append(bar);
      row.append(name,relative,element('span',signed(g.weekly),direction(g.weekly)),
        element('span',g.up+'/'+g.members.length),element('span',valid(g.turnover)?fmt(g.turnover)+'×':'—'));
      panel.append(row);
    }
  }

  const share = $('dipShare'), budget = $('dipBudget');
  try {
    const saved = localStorage.getItem('kantu-dip-denominator');
    if (['2','3','4'].includes(saved)) share.value = saved;
  } catch {}
  share.onchange = () => {
    try { localStorage.setItem('kantu-dip-denominator',share.value); } catch {}
    renderBounce(data?.bounce);
    renderClassic();
    renderFocus();
  };
  budget.oninput = () => { renderBounce(data?.bounce); renderClassic(); renderFocus(); };

  // What the rule holds, not what the owner holds. The amounts typed here stay in the page.
  let classicDrawn = '';
  function renderClassic() {
    const c = board?.classic, info = data?.bounce;
    $('classic').hidden = !c;
    if (!c) return;
    const divisor = Number(share.value), input = budget.validity.valid && budget.valueAsNumber>0 ? budget.valueAsNumber : 0;
    const key = JSON.stringify([c, divisor, input, info?.rows, info?.idle, offline, board.clock.open]);
    if (key===classicDrawn) return;
    classicDrawn = key;
    const day = value => value.slice(5).replace('-','/');
    const when = value => board.clock.open && board.clock.day===value ? '今天开盘' : `美东 ${day(value)} 开盘`;
    const dollars = x => x.toLocaleString('en-US',{style:'currency',currency:'USD',maximumFractionDigits:0});
    const used = (info?.rows || []).filter(r=>r.action==='buy' || r.action==='hold').length/divisor;
    const room = Math.min(c.most, Math.floor((1-used)/c.share+1e-9)), size = `${100*c.share}%${input ? `（${dollars(input*c.share)}）` : ''}`;
    const buys = c.rows.filter(r=>r.action==='buy'), sells = c.rows.filter(r=>r.action==='sell'), near = c.rows.find(r=>valid(r.buyAt));
    const weak = info?.idle && !info.idle.hold && info.idle.day===c.day;
    const old = offline || !c.rows.length;
    text('classicDay', `按美东 ${day(c.day)} 收盘`);
    text('classicState', old ? '等收盘价' : buys.length && room ? '要买' : sells.length ? '要卖' : '没有新买卖');
    $('classicState').className = 'pill'+(old || sells.length || buys.length && room ? ' warn' : ' match');
    const lines = [];
    if (old) lines.push('正在读取 7 只 ETF 的收盘价。');
    else {
      if (sells.length) lines.push(`手上有 ${sells.map(r=>r.fund).join('、')} 的，${when(sells[0].next)}卖掉。`);
      if (buys.length) lines.push(room ? `${when(buys[0].next)}买 ${buys.slice(0,room).map(r=>r.fund).join('、')}，每只 ${size}。${buys.length>room ? '其余的不买，同时最多两笔。' : ''}手上已经有两笔就不加。` :
        `${buys.map(r=>r.fund).join('、')} 有信号，但钱都给急跌反弹用了，这次不买。`);
      else lines.push(near ? `现在没有要买的。最近的是 ${near.index}：下次收盘在 ${fmt(near.buyAt)} 或更低（${pct(near.change)}），再下一个开盘买 ${near.fund}，${size}。` : '现在没有要买的，也没有快到的。');
      if (weak && room && (buys.length || near)) lines.push('不过 QQQ 在 200 日均线下方，这种时候历史上几乎没有优势（28 次，平均 +0.4%），可以不做。');
      if (c.missing.length) lines.push(`${c.missing.join('、')} 的收盘价还没读到。`);
    }
    text('classicLead', lines.join(''));
    $('classicTable').hidden = old;
    $('classicRows').replaceChildren(...c.rows.map(r => {
      const tr = element('tr',''), now = element('td', {buy:`${when(r.next)}买`, sell:`${when(r.next)}卖`, hold:`拿着，第 ${r.held} 天`,
        wait:!r.above ? '在 200 日均线下方，不看' : valid(r.buyAt) ? `等。收盘 ${fmt(r.buyAt)} 或更低才买` : '等。跌到那里就破均线了，不买'}[r.action], r.action==='wait' ? '' : 'up');
      if (r.action==='hold') now.append(element('small',`收盘高过 ${fmt(r.sellAbove)} 或低过 ${fmt(r.sellBelow)} 就卖。当时没买的别补`));
      tr.append(element('th',r.index), element('td',r.fund), element('td',fmt(r.close)), element('td',r.rsi.toFixed(0)), now);
      return tr;
    }));
  }

  // One line for each of the three funds, taken from the dip rule, the breakout and the morning trend.
  let focusDrawn = '';
  function renderFocus() {
    const b = board?.breakout, t = board?.trend, info = data?.bounce;
    $('focus').hidden = !b || !info?.rows?.length;
    if ($('focus').hidden) return;
    const divisor = Number(share.value), input = budget.validity.valid && budget.valueAsNumber>0 ? budget.valueAsNumber : 0;
    const old = offline || Math.abs(Date.now()/1000-board.now)>90;
    const cutoff = b.cutoff || b.start+7200, ended = Math.max(Date.now()/1000,board.now)>=cutoff;
    const key = JSON.stringify([b.rows, b.day, b.open, b.busy, ended, t?.state, t?.signal, t?.next, info, divisor, input, old]);
    if (key===focusDrawn) return;
    focusDrawn = key;
    const dollars = x => x.toLocaleString('en-US',{style:'currency',currency:'USD',maximumFractionDigits:0});
    const amount = (part, price) => `${Math.round(100*part)}%${input ? `（${dollars(input*part)}${valid(price) && price>0 ? `，约 ${Math.floor(input*part/price)} 股` : ''}）` : ''}`;
    const opening = b.open ? '现在' : `${adelaideTime(b.start)} 开盘`, later = `美东 ${b.sale.slice(5).replace('-','/')} 开盘`;
    const dips = info.rows, used = dips.filter(r=>r.next===b.day && (r.action==='buy' || r.action==='hold')).length/divisor;
    let room = b.busy?.round ? 0 : 1-used;
    const rows = [['SOXL','半导体 3 倍'],['TQQQ','纳指 3 倍'],['LABU','生物科技 3 倍']].map(([fund, what]) => {
      const say = [], dip = dips.find(r=>r.fund===fund), x = b.rows.find(r=>r.fund===fund), late = dip && dip.next!==b.day;
      let rank = 9, tag = '不做';
      const todo = (level, label, line) => { if (level<rank) { rank = level; tag = label; } say.push(line); };
      if (dip && !late) {
        if (dip.action==='sell') todo(0,'要卖',`${opening}卖掉急跌反弹买的。`);
        if (dip.action==='buy') todo(1,'要买',`${opening}买，用 ${amount(1/divisor)}。${dip.index} 急跌了。`);
        if (dip.action==='hold') todo(4,'拿着',`急跌反弹拿着，第 ${dip.held} 天。${dip.index} 收盘高过 ${fmt(dip.sellAbove)}，再下一个开盘卖。`);
      }
      if (x?.held && !valid(x.held.net)) todo(0,'核对退出',`若上一场突破单已成交，请核对本场开盘退出。`);
      if (x?.step && ended && x.state!=='hit') {
        todo(4, '已截止', '突破观察已结束。请在 IBKR 核对成交并撤销未成交委托。');
      } else if (x?.step) {
        const fits = room>=b.share-1e-9 || x.state==='hit';
        if (fits) room -= b.share;
        if (!fits) say.push('有突破单，但闲钱不够，这场不挂。');
        else if (x.state==='hit') todo(3,'已触发',`突破单在 ${fmt(x.paid)} 触发，买到的在${later}卖。`);
        else if (old || (b.open && !x.live)) say.push('等待有效开盘价和当前报价，暂不提示入场。');
        else if (valid(x.level)) todo(2,'观察突破',`触发价 ${fmt(x.level)}，规则仓位 ${amount(b.share, x.level)}。`+(x.live ? `现价 ${fmt(x.live.price)}，当天均价 ${fmt(x.live.average)}。` : ''));
        else todo(2,'待开盘',`${opening}后，观察开盘价加 ${fmt(x.step)}，规则仓位 ${amount(b.share)}。`);
        if (fits && x.state!=='hit') say.push(`阿德莱德 ${adelaideTime(cutoff)} 前有效，到时手动核对撤单。`);
        const signs = fund==='SOXL' && [x.fell>=2 && `连跌 ${x.fell} 天`, valid(x.opening) && x.opening<=.97*x.close && `低开 ${(100*(1-x.opening/x.close)).toFixed(1)}%`].filter(Boolean);
        if (fits && x.state!=='hit' && signs?.length) say.push(`加分项：${signs.join('、')}。`);
      } else if (x?.state==='loading') say.push('等收盘价。');
      if (fund==='TQQQ' && t && rank>4) {
        const checks = t.checks.filter(c=>!c.quiet).map(c=>adelaideTime(c.time)).join('、'), s = t.signal;
        if (used || b.busy?.round) say.push('钱已经在用，今晚不看早盘顺势。');
        else if (t.state==='signal') todo(1,'要买',`早盘顺势触发 ${s.fund}，用 ${amount(s.part, s.price)}，止损 ${fmt(s.stop)}，当天收盘前卖。`);
        else if (['waiting','loading','watching'].includes(t.state)) todo(5,'等检查',`${checks} 看早盘顺势。涨触发买 TQQQ，跌触发买 SQQQ，当天卖。`);
        else if (['late','stale','stopped','closed'].includes(t.state)) say.push(`早盘顺势今晚出现过 ${s?.fund || '信号'}，细节看下面。`);
        else say.push(t.state==='short' ? '今天提前收盘，早盘顺势不做。' : '早盘顺势今晚没有触发。');
      }
      if (dip && !late && dip.action==='wait' && valid(dip.buyAt)) say.push(`${dip.index} 收在 ${fmt(dip.buyAt)} 或更低，才在下一个开盘抄底。`);
      if (!say.length) say.push(x ? '上一场没有收跌，今晚不挂突破单。' : '今晚没有要做的。');
      return {fund, what, rank, tag, say:say.join('')};
    }).sort((a, c)=>a.rank-c.rank);
    const now = rows.filter(r=>r.rank<=2), check = rows.some(r=>r.rank===5) && t.checks.find(c=>!c.quiet && c.time>=board.now), weak = info.idle && !info.idle.hold;
    text('focusDay', `美东 ${b.day.slice(5).replace('-','/')} · 阿德莱德 ${adelaideTime(b.start)} 开盘`);
    text('focusState', old ? '等待更新' : now.length ? `${now.length} 件事` : '不用挂单');
    $('focusState').className = 'pill'+(old || now.some(r=>r.rank===0) ? ' warn' : now.length ? ' up' : ' match');
    text('focusLead', old ? '页面没有更新，请先核对行情。' : b.busy?.round ? '本轮计划在进行，这 3 只先不加新单。' :
      (now.length ? `今晚要动手的是 ${now.map(r=>r.fund).join('、')}。` : '开盘不用挂单。')+(check ? `${adelaideTime(check.time)} 再看一眼 TQQQ。` : now.length ? '其余的不用管。' : '拿着现金就好。'));
    $('focusRows').replaceChildren(...rows.map(r => {
      const box = element('div','','focusRow'), name = element('div','');
      name.append(element('b',r.fund), element('small',r.what));
      box.append(name, element('span', old ? '—' : r.tag, 'pill'+(old ? '' : r.rank===0 ? ' warn' : r.rank===1 ? ' up' : r.rank<4 ? ' match' : '')), element('p',r.say));
      return box;
    }));
    text('focusWeak', weak ? 'QQQ 在 200 日均线下方，大盘偏弱。没用上的钱留现金。' : '没用上的钱可以放 QQQ，它在 200 日均线上方。');
  }

  function renderBounce(info) {
    $('bounce').hidden = !info?.rows?.length || !info.idle;
    if ($('bounce').hidden) return;
    const {rows, idle} = info, day = value => value.slice(5).replace('-','/'), last = rows.map(r=>r.day).concat(idle.day).sort()[0];
    const when = value => board?.clock.open && board.clock.day===value ? '今天开盘' : `美东 ${day(value)} 开盘`;
    const divisor = Number(share.value), input = budget.validity.valid && budget.valueAsNumber>0 ? budget.valueAsNumber : 0;
    const dollars = x => x.toLocaleString('en-US',{style:'currency',currency:'USD',maximumFractionDigits:0});
    const part = n => Math.round(100*n/divisor)+'%'+(input ? `（${dollars(input*n/divisor)}）` : '');
    const active = rows.filter(r=>r.action==='buy' || r.action==='hold');
    const left = divisor-active.length;
    const next = [...active.map(r=>r.fund+' '+part(1)), ...(left ? [(idle.hold?'QQQ ':'现金 ')+part(left)] : [])].join('，');
    const change = rows.some(r=>['buy','sell'].includes(r.action)) || (left>0 && idle.before!==idle.hold);
    const old = !board || offline || rows.length!==2 || !valid(idle.average) || idle.day!==last ||
      rows.some(r=>r.day!==last || (board.clock.open ? r.next!==board.clock.day : r.day!==board.clock.day));
    text('bounceDay',`按美东 ${day(last)} 收盘`);
    text('bounceState', old ? '等收盘价' : change ? '要换仓' : '没有新买卖');
    $('bounceState').className = 'pill'+(old || change ? ' warn' : ' match');
    text('bounceLead', old ? '等待 QQQ 和 SMH 同一交易日的确认收盘价，暂不显示换仓计划。' :
      change ? `模型计划在${when(rows[0].next)}调为 ${next}。` : `模型配置为 ${next}。${when(rows[0].next)}没有新的买卖。${rows.some(r=>r.sold) ? '最近刚卖过，漏卖的看下面。' : ''}`);
    const worst = {2:36,3:27,4:25};
    const risk = .05*(active.length*3+(idle.hold?left:0))/divisor;
    text('bounceStress', !budget.validity.valid ? '请填 1 到 10 亿之间的美元数，或者留空。' :
      `按每只 ${Math.round(100/divisor)}% 来做，整个账户 2010 年以来从高点最多跌过 ${worst[divisor]}%${input ? `（现在约合 ${dollars(input*worst[divisor]/100)}）` : ''}。`+(old ? '' : risk ?
        `上面这样拿，QQQ 和 SMH 一天都跌 5% 的话，整个账户大约亏 ${fmt(risk*100)}%${input ? `（${dollars(risk*input)}）` : ''}。` : change ? '换完全是现金。' : '现在全是现金。'));
    if (old) { $('bounceRows').replaceChildren(); return; }
    const row = (title, note, cells) => {
      const box = element('div','','planRow'), name = element('div','');
      name.append(element('b',title), element('small',note));
      box.append(name);
      for (const [label, value, extra, wide] of cells) {
        const cell = element('div','',wide||'');
        cell.append(element('small',label), element('span',value));
        if (extra) cell.append(element('small',extra));
        box.append(cell);
      }
      return box;
    };
    const line = r => valid(r.buyAt) ? [`${r.index} 收盘在这里或更低才买`, fmt(r.buyAt), (r.fall<0 ? `比上次收盘低 ${(-r.fall).toFixed(1)}%。` : '')+'不是挂单价'] :
      valid(r.sellAbove) ? [`${r.index} 收盘高过这里就卖`, fmt(r.sellAbove), '次日开盘卖。不是挂单价'] :
      r.action==='wait' ? ['下次收盘', '跌多少都不买', '刚大涨过，跌再多两日 RSI 也到不了 5'] : ['为什么卖', r.held>=10 ? '拿满 10 天' : '回到 5 日均线上方'];
    $('bounceRows').replaceChildren(...rows.map(r => row(r.fund, '看 '+r.index, [
      [r.index+' 收盘', fmt(r.close)], ['两日 RSI', fmt(r.rsi), '低于 5 才买'], line(r),
      ['模型计划', {wait:r.sold ? `等待。模型在 ${day(r.sold)} 开盘已经卖出。按模型买的，IBKR 里还有就在下一个开盘卖` : '等待',
        buy:`${when(r.next)}买入 ${r.fund}，计划比例 ${part(1)}`+(r.sold ? '。手上还有上次没卖的，就只补到这个比例' : ''), hold:`持有。到 ${day(r.day)} 收盘共 ${r.held} 天，最多 10 天。当时没买的别补，那一份先按闲钱放`,
        sell:board.clock.open ? `模型计划在今天开盘卖出 ${r.fund}。在 IBKR 核对，还没卖就现在卖` : `${when(r.next)}卖出 ${r.fund}`}[r.action], '', 'say']
    ])), row('闲钱', '看 QQQ', [['QQQ 收盘', fmt(idle.close)], ['200 日均线', fmt(idle.average)],
      ['离均线', pct(100*(idle.close/idle.average-1))], ['放在哪', !left ? '模型满仓，没有闲钱' : (idle.hold?'QQQ ':'现金 ')+part(left), '', 'say']]));
  }

  function renderNight() {
    const box = $('nightChips'), s = !offline && board?.night?.sector;
    box.hidden = !s;
    if (!s) return;
    const moves = ['SOXX','SMH'].map(k=>k+' '+pct(s.changes[k])).join('，');
    const against = valid(s.relative) ? `，比 QQQ ${s.relative<0?'弱':'强'} ${fmt(Math.abs(s.relative))} 个百分点` : '';
    box.querySelector('b').textContent = '隔夜 · 半导体'+{up:'上涨',down:'下跌',mixed:'涨跌不一'}[s.state];
    box.querySelector('span').textContent = `${moves}${against}（美东 ${et.format(s.asOf*1000)}）。只反映现在的价格，不预告开盘后的方向。`;
  }

  function renderFunds(last, names) {
    renderNight();
    const current = !offline && board?.funds?.length ? board.funds : [];
    if (current.length) renderChips(board.clock.day, board.chips, current.length===1 ? current[0].symbol+' 自选' : '自选');
    else renderChips(last?.day, data?.chips, '扫描回看 · ');
    const funds = $('funds');
    const focused = funds.contains(document.activeElement) && document.activeElement.dataset.code;
    funds.replaceChildren();
    for (const code of ['SOXL','SOXS']) {
      const quote = current.find(s=>s.symbol===code);
      const r = quote || last?.funds?.find(s=>s.symbol===code);
      const box=element('div','','fundRow');
      const info = element('div','');
      const label = code==='SOXL'?' +3×':' −3×';
      const trend = r?.side==='short'?'偏空 · 反弹失败':r?.side==='long'?'偏多 · 回踩回升':'自身无信号';
      const live = !offline && board?.quotes.find(q=>q.symbol===code);
      const outer = live?.outer;
      const direct = outer && !live.error && outer.phase===board.clock.phase && !outer.late &&
        outer.asOf<=board.now && board.now-outer.asOf<=120 && valid(outer.price) && valid(outer.change);
      const main = direct ? outer : r;
      const phase = direct ? sessions[outer.phase] : !quote ? '回看' : r.confirmed ? '收盘' : '常规';
      info.append(element('b',code+label),element('strong',main ? phase+' '+fmt(main.price)+'　'+pct(main.change) : '—',direction(main?.change)));
      if (direct) info.append(element('small','美东 '+etSeconds.format(outer.asOf*1000)+' · 常规收盘 '+fmt(outer.ref ?? live.price)));
      if (r) info.append(element('small',(r.day || last?.day || '')+' 日线 · '+(r.confirmed?'收盘':'暂估')+' · '+trend+
        (direct?'':' · 美东 '+etSeconds.format(r.asOf*1000))));
      if (!main) info.append(element('small','等待有效报价'));
      if (outer && !direct) info.append(element('small',sessions[outer.phase]+'最近报价 '+fmt(outer.price)+' · 美东 '+etSeconds.format(outer.asOf*1000)+' · 暂不作为现价','warn'));
      const guess = !offline && board?.night?.sector?.implied[code];
      if (r && valid(guess) && !direct && r.day===board.clock.day)
        info.append(element('small','隔夜按 SOXX 推算约 '+fmt(r.price*(1+guess/100))+'　'+pct(guess)+' · 不是成交价','guess'));
      const btn = element('button',names.has(code)?'查看':'加入自选');
      btn.dataset.code = code;
      btn.disabled = !board || offline;
      box.append(info,btn);
      funds.append(box);
      if (focused===code) btn.focus({preventScroll:true});
    }
  }

  function showPlan(last) {
    const strategy = last?.strategy;
    $('plan').hidden = !strategy;
    if (!strategy) return;
    const {plan,review,incomplete} = strategy;
    const count = Object.keys(plan.candidates).length, list = data.list;
    text('listNote', list?.quarter ? `只看自动名单：${list.quarter.replace('Q',' 年第 ')} 季度，${list.size} 只日均成交 5,000 万美元以上的科技股，每季度重选。` :
      `自动名单还没取到，暂用原来的 ${list?.size ?? ''} 只。`);
    text('planCount', `三日回升 ${plan.count} 次 · ${count} 只观察`);
    const reason = plan.count < plan.minimum ? `未达到 ${plan.minimum} 次门槛` :
      count ? `观察 ${plan.target} 常规盘高点触及情况` : '最后一日没有已回升股票';
    text('planSummary', `${plan.first} 至 ${plan.day} 每日分别 ${plan.counts.join(' / ')} 次。 ${reason}。`);
    $('planWarning').hidden = !incomplete;
    text('planWarning', incomplete ? `${incomplete} 只缺少确认收盘报价，未计入当日信号。` : '');
    const results = Object.entries(review?.candidates || {}).map(([symbol,item]) =>
      `${symbol} ${observationLabels[item.state]}（${levels(item)}）`);
    text('review',review ? `${review.target} 常规盘 · ${results.join('，') || '上个信号日没有符合条件的股票'}。` : '常规盘结束后显示当日结果。');
  }

  function warn(message) {
    text('scanWarning',message);
    $('scanWarning').hidden = !message;
  }

  function render() {
    const last = data?.latest;
    showPlan(last);
    renderBounce(data?.bounce);
    renderClassic();
    renderFocus();
    const names = new Set(board?.quotes.map(q=>q.symbol));
    renderMarket(last,names);
    const group = last?.themes?.find(g=>g.name===theme);
    if (!group) theme='';
    const pool = [...(last?.rows || []), ...(last?.funds || [])];
    const all = group ? pool.filter(r=>group.members.includes(r.symbol)).sort((a,b)=>b.change-a.change) : pool;
    $('themeReset').hidden=!group;
    text('themeReset',theme+' · 清除板块筛选 ×');
    const kind = last?.phase==='closed' ? 'post' : last?.phase;
    text('resultLabel',filter==='plan' ? '常规盘观察' : '日线形态');
    const outerName = kind && kind!=='regular' ? sessions[kind] : '盘外';
    text('outerPrice',outerName+'价');
    text('outerGap',outerName+'涨跌');
    const term = $('search').value.trim().toUpperCase();
    const rows = all.filter(r => matches(r, filter) && r.symbol.includes(term));
    document.querySelectorAll('[data-filter]').forEach(b => {
      const key = b.dataset.filter;
      b.setAttribute('aria-pressed',key===filter);
      b.textContent = {hits:'回踩候选',short:'反弹失败',both:'多空信号',plan:'次日观察',look:'已回升',soon:'待回升',all:'全部'}[key] +
        (last ? ' '+all.filter(r=>matches(r,key)).length : '');
    });
    $('shortNote').hidden = !['short','both'].includes(filter);
    $('results').replaceChildren();
    $('noMatch').hidden = !!rows.length;
    text('noMatch',last ? (term?'没有匹配的代码，请尝试“全部”。':'当前条件下没有匹配的股票。') : '等待首轮完整扫描…');
    const pages = Math.ceil(rows.length/size);
    page = Math.max(0, Math.min(pages-1,page));
    $('pages').hidden = pages<=1;
    $('before').disabled = page===0;
    $('after').disabled = page+1>=pages;
    text('page',`${page+1} / ${pages}`);
    for (const row of rows.slice(page*size,(page+1)*size)) {
      const tr = $('results').insertRow();
      function cell(value,cls='') {
        const td = tr.insertCell();
        td.textContent = value;
        td.className = cls;
        return td;
      }
      cell(row.symbol);
      const item = last.strategy?.plan.candidates[row.symbol];
      const label = row.side==='short'?'偏空 · 反弹失败':row.signal==='look'?'偏多 · 已回升':row.signal==='soon'?'待回升':'未满足';
      const status = cell(filter==='plan' ? observationLabels[item.state] : label+(row.side&&!row.confirmed?' · 暂估':''),
        row.side==='short'?'down':row.side==='long'?'up':row.signal || item ? 'e10':'');
      if (item) {
        const note = document.createElement('small');
        note.className = 'levels';
        note.textContent = (filter==='plan' ? '' : '次日观察 · ') + levels(item);
        status.append(note);
      }
      const tests = {strong:'强度',trend:'均线',liquid:'量价',touch:'回踩',rebound:'回升'};
      const failed = Object.keys(tests).filter(k=>!row[k]).map(k=>tests[k]);
      status.title = row.side==='short' ? '弱势股反弹至下行均线后收阴' : failed.length ? '多头未满足 '+failed.join('、') : '满足全部条件';
      cell(fmt(row.price));
      cell(pct(row.change),direction(row.change));
      const quote = row.outer;
      const value = cell(fmt(quote?.price));
      if (quote) {
        const ts = document.createElement('small');
        ts.textContent = et.format(quote.asOf*1000)+' 美东';
        value.append(ts);
        value.title = quote.source+' · '+quote.day;
      }
      cell(pct(quote?.change),direction(quote?.change));
      cell(pct(row.gain));
      cell(row.ago+' 天');
      cell(pct(row.worst));
      cell(valid(row.troughAge)?row.troughAge+' 天':'—');
      cell(fmt(row.ema9));
      cell(fmt(row.ema));
      cell(pct(row.gap));
      cell(et.format(row.asOf*1000));
      const action = document.createElement('button');
      action.dataset.code = row.symbol;
      action.textContent = names.has(row.symbol) ? '查看' : '加入自选';
      action.disabled = !board || offline;
      cell('').append(action);
    }
    const missing = Object.entries(last?.missing || {});
    $('missed').hidden = !missing.length;
    text('missCount',`${missing.length} 只未参与筛选，查看原因`);
    text('missing',missing.map(([k,v])=>k+' · '+v).join('，'));
  }

  function scanStatus() {
    const last = data.latest;
    const outside = last && last.phase!=='regular' ? ` · ${sessions[last.phase==='closed'?'post':last.phase]}报价 ${last.rows.filter(r=>r.outer).length} 只` : '';
    const summary = last ? `${last.day} ${last.provisional?'盘中暂估':'常规收盘'}${outside} · 本机 ${localFull.format(last.finished*1000)} 完成` : '';
    const state = data.busy ? `正在扫描 ${data.progress} / ${data.scanTotal || data.total}` :
      data.due ? '下次扫描 '+localFull.format(data.due*1000) : '准备扫描';
    text('scanStatus',[summary,state,'交易时段每 15 分钟扫描一次'].filter(Boolean).join('　·　'));
    $('progress').hidden = !data.busy;
    $('progress').max = data.scanTotal || data.total;
    $('progress').value = data.progress;
  }

  async function update() {
    clearTimeout(timer);
    pending?.abort();
    const request = pending = new AbortController();
    const timeout = setTimeout(()=>request.abort(),5000);
    try {
      const reply = await fetch('api/screen',{cache:'no-store',signal:request.signal});
      if (!reply.ok) throw new Error();
      const result = await reply.json();
      if (request !== pending) return;
      const changed = !data || result.latest?.finished !== data.latest?.finished;
      data = result;
      const last = data.latest;
      text('coverage',last ? `${last.rows.length} / ${data.total} 只股票 · ${last.funds?.length || 0} 只 ETF` : `${data.total} 只`);
      scanStatus();
      $('scan').disabled = data.busy || Date.now()/1000<data.retry;
      $('scan').title = $('scan').disabled ? '两次扫描至少间隔 3 分钟' : '';
      const msg = data.warning ? data.warning+(last?'，以下为上次结果。':'。') : '';
      const old = last && board && (last.day !== board.clock.day || last.phase!==board.clock.phase ||
        (board.clock.phase!=='closed' && Date.now()/1000-last.finished>1200));
      const night = last?.phase==='night' ? (last.rows.some(r=>r.outer?.source==='Alpaca BOATS') ? 'BOATS 隔夜成交至少延迟 15 分钟。' : '隔夜时段仅显示行情源实际返回的数据。') : '';
      warn(msg || (old?'上次扫描对应较早行情，请留意交易日与报价时间。':night));
      if (changed) render();
    } catch {
      if (request !== pending) return;
      warn('无法连接本机筛选服务，等待自动重试。');
      $('scan').disabled=true;
    } finally {
      clearTimeout(timeout);
      if (request === pending) timer=setTimeout(update,streaming?60000:data?.busy?2500:15000);
    }
  }

  $('scan').onclick = async () => {
    $('scan').disabled = true;
    try { await send('screen'); update(); }
    catch (err) { warn(err.message); }
  };
  $('search').oninput = () => { page=0; render(); };
  $('filters').onclick = e => {
    if (!e.target.dataset.filter) return;
    filter=e.target.dataset.filter;
    page=0;
    render();
  };
  $('before').onclick = () => { page--; render(); };
  $('after').onclick = () => { page++; render(); };
  $('themes').onclick = e => {
    const name = e.target.closest('[data-theme]')?.dataset.theme;
    if (!name) return;
    theme = name===theme ? '' : name;
    filter = 'all';
    $('search').value='';
    page=0;
    render();
    if (theme) $('filters').scrollIntoView({block:'start'});
  };
  $('themeReset').onclick = () => { theme=''; page=0; render(); };
  $('results').onclick = $('funds').onclick = async e => {
    const symbol = e.target.dataset.code;
    if (!symbol || !board) return;
    const names = board.quotes.map(q=>q.symbol);
    e.target.disabled = true;
    try {
      if (!names.includes(symbol)) await send('watchlist',[...names,symbol]);
      selected = symbol;
      remember('watch-symbol',symbol);
      await load();
      $('watch').scrollIntoView({block:'start'});
      $('list').querySelector('[aria-pressed=true]')?.scrollIntoView({block:'nearest',inline:'nearest'});
    } catch (err) { warn(err.message); }
    finally { e.target.disabled=false; }
  };
  document.addEventListener('watchchange',render);
  document.addEventListener('boardrender',()=>{
    renderFunds(data?.latest,new Set(board.quotes.map(q=>q.symbol)));
    renderBounce(data?.bounce);
    renderClassic();
    renderFocus();
  });
  document.addEventListener('kantu:screen',update);
  document.addEventListener('kantu:progress',e=>{
    if (data?.busy && valid(e.detail?.progress)) {
      data.progress=e.detail.progress;
      scanStatus();
    }
  });
  document.addEventListener('visibilitychange',()=>{ if(!document.hidden) {update();updateKorea();} });
  function openKorea() {
    if (location.hash !== '#korea') return;
    $('korea').open = true;
    $('korea').scrollIntoView({block:'start'});
  }
  $('korea').addEventListener('toggle',updateKorea);
  document.querySelector('.krLink').addEventListener('click',()=>{ $('korea').open = true; });
  window.addEventListener('hashchange',openKorea);
  openKorea();
  update();
})();
