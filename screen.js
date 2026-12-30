'use strict';

(() => {
  const size = 15;
  const tabs = {large:'大公司急跌', dip:'强势急跌', near:'快到价', pop:'弱势反抽', luk:'回踩', all:'全部'};
  let data, filter = '', theme = '', page = 0, timer, pending;
  function matches(row, key) {
    if (key==='luk') return !!row.signal || !!data?.latest?.strategy?.plan.candidates[row.symbol];
    if (key==='large') return !!row.large;
    return key==='all' || row.pick===key && (key!=='near' || row.fall>=-10);
  }
  // The deepest fall first, then the one that is nearest to its price.
  const turn = {buy:0, sell:1, hold:2, wait:3}, gap = r => valid(r.large.buyAt) ? 100*(r.large.buyAt/r.price-1) : 0;
  const order = {large:(a,b)=>turn[a.large.action]-turn[b.large.action] || gap(b)-gap(a), dip:(a,b)=>a.rsi-b.rsi, near:(a,b)=>b.fall-a.fall, pop:(a,b)=>b.rsi-a.rsi};
  function advice(key) {
    const idle = data?.bounce?.idle, weak = idle && !idle.hold;
    const strong = weak ? ['现在先看，钱留给 SOXL 和 TQQQ。','QQQ 在 200 日均线下方，这种时候个股急跌只有 80 次，61% 赚钱，平均 +0.41%。同样的弱市，两只 ETF 的急跌反弹有 77% 赚钱，平均 +6.0%。'] :
      ['可以做，每只最多用一成。','QQQ 在 200 日均线上方，十年 1,253 次，66% 赚钱，平均 +1.06%。收盘确认后，下一个开盘买，跌 20% 就卖。'];
    if (key==='large') {
      const rows = (data?.latest?.rows || []).filter(r=>r.large).sort(order.large), list = k => rows.filter(k).slice(0,4).map(r=>r.symbol).join('、');
      const buys = list(r=>r.large.action==='buy'), sells = list(r=>r.large.action==='sell'), there = list(r=>r.large.action==='wait' && gap(r)>=0), next = rows.find(r=>r.large.action==='wait' && gap(r)<0);
      return [[buys && `${buys} 跌够了，按规则开盘买。`, sells && `${sells} 开盘卖。`, there && `${there} 盘中已到价，收盘还在就买。`, !buys && !there && next && `还没到价，最近的是 ${next.symbol}：收盘跌到 ${fmt(next.large.buyAt)} 就买。`].filter(Boolean).join(''),
        '每只用一份 25%，跌 20% 就卖。'+(weak ? '弱市里这样做过 342 次，66% 赚钱，平均 +1.8%，最差 −37%。' : '大盘强的时候这样做过 1,101 次，64% 赚钱，平均 +0.7%，最差 −36%。')];
    }
    return {dip:strong, near:[strong[0],strong[1]+'收盘跌到「收盘 ≤ 才算」那个价才算，盘中碰到不算。'],
      pop:['只看，别照着做空。','66% 赚钱，但好处集中在少数几天，按天平均只有 +0.18%，最差一笔亏 87%。'],
      luk:['原来的回踩规则，只作参考。','756 次里 49% 赚钱，和随便买差不多。本轮计划仍在用它。'], all:['','']}[key];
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

  const share = $('dipShare'), budget = $('dipBudget'), waits = $('idleFund');
  // Quarters that made money, mean, worst and deepest fall of the three rules in one account, from tools/account_study.py
  const past = {QQQ:{2:[54,10.9,30,43], 3:[53,10.2,26,38], 4:[53,9.7,24,36]}, SGOV:{2:[56,8.5,22,35], 3:[58,7.6,16,30], 4:[57,'7.0',13,27]}};
  try {
    const saved = localStorage.getItem('kantu-dip-denominator');
    if (['2','3','4'].includes(saved)) share.value = saved;
    if (localStorage.getItem('kantu-idle-fund')==='SGOV') waits.value = 'SGOV';
  } catch {}
  share.onchange = () => {
    pickSize(null);         // the last choice counts
    try { localStorage.setItem('kantu-dip-denominator',share.value); } catch {}
    renderBounce(data?.bounce);
    renderClassic();
    renderFocus();
  };
  budget.oninput = () => { renderBounce(data?.bounce); renderClassic(); renderFocus(); };
  waits.onchange = () => {
    try { localStorage.setItem('kantu-idle-fund',waits.value); } catch {}
    renderBounce(data?.bounce);
    renderFocus();
  };

  // What the rule holds, not what the owner holds. The amounts typed here stay in the page.
  let classicDrawn = '';
  function renderClassic() {
    const c = board?.classic, info = data?.bounce;
    $('classic').hidden = !c;
    if (!c) return;
    const divisor = dipDivisor(), input = budget.validity.valid && budget.valueAsNumber>0 ? budget.valueAsNumber : 0;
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
    const divisor = dipDivisor(), input = budget.validity.valid && budget.valueAsNumber>0 ? budget.valueAsNumber : 0;
    const now = Math.max(Date.now()/1000, board.now), old = offline || Math.abs(Date.now()/1000-board.now)>90;
    const picked = pickedSize(), part = picked?.breakout ?? b.share;
    if (picked) share.value = String(divisor);
    const bold = board.double, trade = bold?.trade;            // the bold trade takes the whole account
    const key = JSON.stringify([b.rows, board.hot?.rows, board.large, board.guards, b.day, b.open, b.busy, bold, t?.state, t?.signal, t?.next, info, divisor, part, input, old, waits.value, Math.floor(now/60)]);
    if (key===focusDrawn) return;
    focusDrawn = key;
    const dollars = x => x.toLocaleString('en-US',{style:'currency',currency:'USD',maximumFractionDigits:0});
    const amount = (part, price) => `${Math.round(100*part)}%${input ? `（${dollars(input*part)}${valid(price) && price>0 ? `，约 ${Math.floor(input*part/price)} 股` : ''}）` : ''}`;
    const start = adelaideTime(b.start), opening = b.open ? '现在' : `${start} 开盘`, later = `美东 ${b.sale.slice(5).replace('-','/')} 开盘`;
    const dips = info.rows, used = dips.filter(r=>r.next===b.day && (r.action==='buy' || r.action==='hold')).length/divisor;
    let room = b.busy?.round ? 0 : 1-used;
    const rows = [['SOXL','半导体 3 倍'],['TQQQ','纳指 3 倍'],['LABU','生物科技 3 倍']].map(([fund, what]) => {
      const say = [], steps = [], dip = dips.find(r=>r.fund===fund), x = b.rows.find(r=>r.fund===fund), late = dip && dip.next!==b.day;
      const mine = breakPart(x,part), keeps = dip && !late && (dip.action==='buy' || dip.action==='hold'), lot = keeps ? `${fund} 的突破单` : fund;     // the dip rule's own part stays
      let rank = 9, tag = '不做', resting = false;
      const todo = (level, label, line) => { if (level<rank) { rank = level; tag = label; } say.push(line); };
      if (trade && fund===bold.fund) {
        const orders = `限价卖 ${fmt(trade.goal)}，止损卖 ${fmt(trade.stop)}`;
        if (trade.state==='hold') todo(4,'翻倍单',`翻倍单拿着${valid(trade.change) ? `，账户${trade.change<0?'亏':'赚'} ${(100*Math.abs(trade.change)).toFixed(1)}%` : ''}。${orders}，挂着就行。`+(valid(trade.add) ? `收盘到 ${fmt(trade.add)} 再加满。` : ''));
        else if (trade.state==='add') { todo(1,'加仓',`翻倍单到了加仓线，${opening}用剩下的 ${dollars(trade.cash)} 全部买进。`); steps.push([b.start,`加满 ${fund}`]); }
        else if (trade.state==='time') { todo(0,'要卖',`翻倍单到期，${opening}全部卖掉，先撤掉那两张单。`); steps.push([b.start,`卖 ${fund}`]); }
        else todo(0,'去核对', trade.state==='split' ? 'SOXL 的价格被重新折算过，翻倍单要重新填。' : `翻倍单碰到过${{goal:'翻倍价',stop:'止损价',check:'翻倍价和止损价'}[trade.state]}，去 IBKR 看卖掉没有。`);
      }
      if (dip && !late && !(trade && dip.action==='buy')) {
        if (dip.action==='sell') { todo(0,'要卖',`${opening}卖掉急跌反弹买的。`); steps.push([b.start,`卖 ${fund}`]); }
        if (dip.action==='buy') {
          todo(1,'要买',`${opening}买，用 ${amount(1/divisor, dip.price)}。${dip.index} 急跌了，${dip.index} 收盘回到 5 日均线上方再卖，最多拿 10 天。`);
          steps.push([b.start,`买 ${fund}`]);
        }
        if (dip.action==='hold') todo(4,'拿着',`急跌反弹拿着，第 ${dip.held} 天。${dip.index} 收盘高过 ${fmt(dip.sellAbove)}，再下一个开盘卖。`);
      }
      if (x?.held && !valid(x.held.net)) {
        todo(0,'核对持仓',`上一场在 ${fmt(x.held.paid)} 触发。若确实成交，核对原模型的开盘退出。${keeps ? '急跌反弹单独计算。' : ''}`);
        steps.push([b.start,`核对 ${lot}`]);
      }
      if (x?.step) {
        const fits = room>=mine-1e-9 || x.state==='hit';
        const guard = missed(x), risk = caution('breakout',fund,b.day);
        if (fits && !guard) room -= mine;
        if (guard) todo(4,'别追','突破在页面看到之前就触发了，没挂单就别追。挂了的话去 IBKR 看成交。');
        else if (!fits) say.push(trade ? '有突破单，但翻倍单在进行，不挂。' : '有突破单，但闲钱不够，这场不挂。');
        else if (x.state==='hit') {
          todo(3,'已触发',`突破单 ${adelaideTime(x.hit)} 在 ${fmt(x.paid)} 触发。原模型在${later}退出，实际持仓请在券商核对。`);
          steps.push([b.next,`卖 ${lot}`]);
        } else {
          const price = x.live && !old ? `现价 ${fmt(x.live.price)}，${x.live.price>=x.level ? '已经到了，马上核对成交。' : `还差 ${(100*(x.level/x.live.price-1)).toFixed(1)}%。`}` : '';
          if (valid(x.level)) todo(2,'挂单',`挂买入止损单（STP，当天有效），触发价 ${fmt(x.level)}，用 ${amount(mine, x.level)}。${price}`);
          else todo(2,'挂单',`${b.open ? '等开盘价出来' : opening+'价出来后'}，加 ${fmt(x.step)} 就是触发价，挂买入止损单（STP，当天有效），用 ${amount(mine)}。`);
          say.push('整场有效，不用守，也不用撤。'+(risk ? `风险提示：${risk}。` : ''));
          resting = true;
          steps.push([b.start,`挂 ${fund}`], [b.next,`卖 ${lot}（买到的话）`]);
          const signs = fund==='SOXL' && [x.fell>=2 && `连跌 ${x.fell} 天`, valid(x.opening) && x.opening<=.97*x.close && `低开 ${(100*(1-x.opening/x.close)).toFixed(1)}%`].filter(Boolean);
          if (signs?.length) say.push(`加分项：${signs.join('、')}。`);
        }
      } else if (x?.state==='loading') say.push('等收盘价。');
      if (fund==='TQQQ' && t && rank>4) {
        const checks = t.checks.filter(c=>!c.quiet), s = t.signal, exit = t.sell[0];
        if (used || b.busy?.round) say.push(trade ? '翻倍单在进行，不看早盘顺势。' : '钱已经在用，今晚不看早盘顺势。');
        else if (t.state==='signal') {
          const guard=riskNotice('trend',s.fund,t.day);
          if (guard) todo(4,'仅观察',`早盘顺势 ${s.fund}，${guard}。止损参考 ${fmt(s.stop)}，模型收盘前退出。`);
          else { todo(1,'要买',`早盘顺势触发 ${s.fund}，用 ${amount(s.part, s.price)}，止损 ${fmt(s.stop)}，当天收盘前卖。`); steps.push([exit,`收盘前卖 ${s.fund}`]); }
        }
        else if (['waiting','loading','watching'].includes(t.state)) {
          todo(5,'等检查',`${checks.map(c=>adelaideTime(c.time)).join('、')} 看早盘顺势。涨触发买 TQQQ，跌触发买 SQQQ，当天卖。`);
          for (const c of checks) steps.push([c.time,'看 TQQQ']);
        } else if (['late','stale','stopped','closed'].includes(t.state)) say.push(`早盘顺势今晚出现过 ${s?.fund || '信号'}，细节看下面。`);
        else say.push(t.state==='short' ? '今天提前收盘，早盘顺势不做。' : '早盘顺势今晚没有触发。');
      }
      if (dip && !late && dip.action==='wait' && valid(dip.buyAt)) say.push(`${valid(dip.price) ? `想搏反弹，等 ${fund} 跌到约 ${dipLevel(dip).toFixed(1)}：` : ''}${dip.index} 收在 ${fmt(dip.buyAt)} 或更低，下一个开盘才买。`);
      if (!say.length) say.push(x?.calm ? '突破单只在弱市做，现在大盘强。' : x ? '上一场没有收跌，今晚不挂突破单。' : '今晚没有要做的。');
      return {fund, what, rank, tag, steps, resting, say:say.join(''), name:rank===1 && t?.state==='signal' && fund==='TQQQ' ? t.signal.fund : fund};
    });
    // The short side: the inverse fund after a jump of QQQ, only in a weak market.
    const s = info.short;
    if (s && s.next===b.day && !trade && (s.weak || s.action!=='wait')) {
      const say = {buy:`${opening}买，用 ${amount(.25, s.price)}。QQQ 在弱市里急涨，之后回落的多。QQQ 收盘跌回 5 日均线下方，再下一个开盘卖，最多拿 10 天。`,
        hold:`拿着，第 ${s.held} 天。QQQ 收盘低于 ${fmt(s.sellBelow)}，再下一个开盘卖。`, sell:`${opening}卖掉。`}[s.action] ||
        (valid(s.buyAt) ? `QQQ 收在 ${fmt(s.buyAt)} 或更高，还要再涨 ${s.rise}%，下一个开盘才买。` : '等 QQQ 急涨。它这一场涨多少都还不够。');
      rows.push({fund:s.fund, what:'做空纳指 3 倍', rank:{sell:0,buy:1,hold:4}[s.action] ?? 9, tag:{sell:'要卖',buy:'要买',hold:'拿着'}[s.action] || '等价位',
        steps:s.action==='sell' ? [[b.start,'卖 '+s.fund]] : s.action==='buy' ? [[b.start,'买 '+s.fund]] : [], resting:false, name:s.fund, say});
    }
    // Single stocks: the twenty most traded ones by the rule of the dip.
    const large = (board.large || []).filter(r=>r.next===b.day), pickOf = k => large.filter(r=>r.action===k);
    if (large.length && !trade) {
      const buys = pickOf('buy'), sells = pickOf('sell'), holds = pickOf('hold'), away = r => 100*(r.buyAt/r.price-1);
      const near = pickOf('wait').sort((a, c)=>away(c)-away(a)).slice(0,3), names = list => list.map(r=>r.symbol).join('、');
      const say = [sells.length && `${opening}卖 ${names(sells)}（买过的话）。`, buys.length && `${opening}买 ${buys.map(r=>`${r.symbol}（收盘高过 ${fmt(r.sellAbove)} 再卖）`).join('、')}，每只用 ${amount(.25)}，先给 SOXL 和 TQQQ 留钱。`,
        holds.length && `还拿着 ${names(holds)} 的继续拿。`, near.length && `下一批等收盘跌到：${near.map(r=>`${r.symbol} ${fmt(r.buyAt)}`).join('、')}。`].filter(Boolean).join('');
      rows.push({fund:'个股', what:'大公司急跌', rank:buys.length ? 1 : sells.length ? 0 : 5.5, tag:buys.length ? '要买' : sells.length ? '要卖' : '等价位', resting:false, name:buys.length ? names(buys) : sells.length ? names(sells) : '个股', say,
        steps:[...(sells.length ? [[b.start,'卖 '+names(sells)]] : []), ...(buys.length ? [[b.start,'买 '+names(buys)]] : [])]});
    }
    // The stock of the trial rule, only on evenings that have one. Its money comes last.
    const candidate = trade || b.busy?.round ? null : board.hot?.rows.find(r=>r.step && !r.rank);
    const risk = candidate && caution('hot',candidate.fund,b.day), runner = missed(candidate) ? null : candidate;
    const priorHot = board.hot?.rows.find(r=>r.held && !valid(r.held.net));
    const sold = hotReplay(priorHot?.held) ? null : priorHot;
    if (candidate && !runner) rows.push({fund:candidate.fund, what:'热门强股 · 补录', rank:4,
      tag:'仅复盘', steps:[], resting:false, name:candidate.fund,
      say:'开盘后才记录或行情延迟，不按历史触发价追单。若已自行成交，请在券商核对持仓。'});
    if (priorHot && !sold && priorHot!==candidate) rows.push({fund:priorHot.fund, what:'上一场补录', rank:4,
      tag:'核对持仓', steps:[], resting:false, name:priorHot.fund,
      say:'上一场仅有历史触价记录，未确认实际持仓。若已买入，核对原计划的开盘退出。'});
    if (sold && sold!==runner) rows.push({fund:sold.fund, what:'热门强股 · 试用', rank:0, tag:'开盘卖', steps:[[b.start,`卖 ${sold.fund}`]], resting:false, name:sold.fund,
      say:`${opening}卖掉，赚亏都卖。上一场在 ${fmt(sold.held.paid)} 触发，当时没买到就不用管。`});
    if (runner && (room>=board.hot.share-1e-9 || runner.state==='hit')) {
      const h = board.hot, hit = runner.state==='hit', price = runner.live && !old ? `现价 ${fmt(runner.live.price)}。` : '';
      const twice = sold===runner, more = twice ? `${opening}先卖掉上一场买的。` : '', begin = twice ? [[b.start,`卖 ${runner.fund}（上一场的）`]] : [];
      const use = `${100*h.share}%${input ? `（${dollars(input*h.share)}${valid(runner.level) ? `，约 ${Math.floor(input*h.share/runner.level)} 股` : ''}）` : ''}`;
      rows.push({fund:runner.fund, what:'热门强股 · 试用', rank:twice ? 0 : hit ? 3 : 2, tag:twice ? '开盘卖' : hit ? '已触发' : '挂单', resting:!hit, name:runner.fund,
        steps:[...begin, ...(hit ? [[b.next,`卖 ${runner.fund}`]] : [[b.start,`挂 ${runner.fund}`],[b.next,`卖 ${runner.fund}（买到的话）`]])],
        say:more+(hit ? `${adelaideTime(runner.hit)} 在 ${fmt(runner.paid)} 触发。${price}买到的在${later}卖，赚亏都卖。` :
          `一个月涨了 ${Math.round(100*runner.gain)}%。${valid(runner.level) ? `挂买入止损单，触发价 ${fmt(runner.level)}` : `开盘价加 ${fmt(runner.step)} 是触发价，挂买入止损单`}，用 ${use}。${price}${risk ? `风险提示：${risk}。` : ''}`)});
    }
    rows.sort((a, c)=>a.rank-c.rank);
    const hot = rows.filter(r=>r.rank<=2), check = rows.some(r=>r.rank===5) && t.checks.find(c=>!c.quiet && c.time>=board.now), weak = info.idle && !info.idle.hold;
    text('focusTitle', `今晚关注 ${new Set(rows.map(r=>r.name)).size} 只`);
    text('focusDay', `美东 ${b.day.slice(5).replace('-','/')} · 阿德莱德 ${start} 开盘`);
    text('focusState', old ? '等待更新' : hot.length ? `${hot.length} 件事` : '不用挂单');
    $('focusState').className = 'pill'+(old || hot.some(r=>r.rank===0) ? ' warn' : hot.length ? ' up' : ' match');
    text('focusLead', old ? '页面没有更新，请先核对行情。' : trade ? `翻倍单在进行，别的都先停。${hot.length ? '今晚要处理 '+hot.map(r=>r.name).join('、')+'。' : '今晚不用动。'}` : b.busy?.round ? '本轮计划在进行，这 3 只先不加新单。' :
      (hot.length ? `今晚有信号：${hot.map(r=>r.name).join('、')}。` : '今晚没有新单。')+(check ? `${adelaideTime(check.time)} 再看一眼 TQQQ。` : ''));
    // The evening in order. Bedtime is the first 03:00 in Adelaide after the opening, a resting order needs nobody.
    const plan = new Map();
    for (const [at, what] of rows.flatMap(r=>r.steps)) plan.set(at, [...new Set([...(plan.get(at) || []), what])]);
    const bed = Array.from({length:48}, (_, i)=>b.start-b.start%1800+1800*i).find(at=>at>=b.start && adelaideTime(at)==='03:00');
    if (bed && bed<b.close && plan.size) plan.set(bed, [rows.some(r=>r.resting) ? '去睡，单子留着' : '去睡']);
    const order = [];
    for (const [at, list] of old ? [] : [...plan].sort((a, c)=>a[0]-c[0])) {
      const what = list.join('、'), last = order.at(-1);
      if (last?.what===what) last.times.push(at); else order.push({what, times:[at]});         // three looks at TQQQ are one line
    }
    const coming = order.find(({times})=>times.at(-1)+300>now);
    $('focusSteps').hidden = order.length<2;
    $('focusSteps').replaceChildren(...order.map(step => {
      const {what, times} = step, item = element('li','', step===coming ? 'coming' : times.at(-1)+300<=now ? 'gone' : '');
      item.append(element('b',(times[0]>=b.next ? '明晚 ' : '')+times.map(adelaideTime).join(' ')), ' '+what);
      return item;
    }));
    $('focusRows').replaceChildren(...rows.map(r => {
      const box = element('div','','focusRow'), name = element('div','');
      name.append(element('b',r.fund), element('small',r.what));
      box.append(name, element('span', old ? '—' : r.tag, 'pill'+(old ? '' : r.rank===0 ? ' warn' : r.rank===1 ? ' up' : r.rank<4 ? ' match' : '')), element('p',r.say));
      return box;
    }));
    $('focusBold').hidden = !bold?.weather?.fit || !!trade || bold.stopped;
    if (!$('focusBold').hidden) {
      const link = element('a','SOXL 翻倍单');
      link.href = '#double';
      const s = bold.signal;
      const risk=riskNotice('double',bold.fund,b.day);
      $('focusBold').replaceChildren(link,s?.wait ? ` · 等待 ${localFull.format(s.look*1000)} 的市场宽度。` :
        risk ? ` · ${risk}，仅观察。` : ' · 长线高风险模型，单独统计。');
    }
    // With a pick: quarters that made money, mean, worst and deepest fall in a cash account, from tools/gear_study.py
    const own = {calm:[54,6.6,14,28], weak:[56,8.8,19,36], 1:[54,7.8,22,35], cash:[52,11.3,24,46]}[sizing];
    const [won, mean, worst, deepest] = own || past[waits.value][divisor];
    text('focusRisk', `${own ? '你选的仓位，按现金账户算' : '原模型历史数据'}（未应用风险提醒） · 2010 年以来 67 个季度有 ${won} 个赚钱，平均每季度 +${mean}%，最差 −${worst}%，从高点最多跌过 ${deepest}%${input ? `（现在约合 ${dollars(input*deepest/100)}）` : ''}。`);
    const inFund = !weak && waits.value==='QQQ';
    text('focusWeak', (weak ? 'QQQ 在 200 日均线下方。' : 'QQQ 在 200 日均线上方。')+
      `历史模型的闲置资金按 ${inFund ? 'QQQ' : 'SGOV'} 估算。隔夜跳空和杠杆可能扩大亏损，模型仓位仅作对照。`);
  }

  // The level of the plain fund, said in the price of its 3x fund. They follow slightly different indexes, so it is an estimate.
  function dipLevel(r) { return r.price*(1+3*(r.buyAt/r.close-1)); }
  function dipAhead(r, next) { return r.price*(1+3*(next.close/r.close-1))*(1+3*(next.buyAt/next.close-1)); }

  function renderBounce(info) {
    $('bounce').hidden = !info?.rows?.length || !info.idle;
    if ($('bounce').hidden) return;
    const {rows, idle} = info, day = value => value.slice(5).replace('-','/'), last = rows.map(r=>r.day).concat(idle.day).sort()[0];
    const when = value => board?.clock.open && board.clock.day===value ? '今天开盘' : `美东 ${day(value)} 开盘`;
    const divisor = dipDivisor(), input = budget.validity.valid && budget.valueAsNumber>0 ? budget.valueAsNumber : 0;
    const dollars = x => x.toLocaleString('en-US',{style:'currency',currency:'USD',maximumFractionDigits:0});
    const part = n => Math.round(100*n/divisor)+'%'+(input ? `（${dollars(input*n/divisor)}）` : '');
    const active = rows.filter(r=>r.action==='buy' || r.action==='hold');
    const left = divisor-active.length, index = waits.value==='QQQ' && idle.hold, rest = index ? 'QQQ ' : 'SGOV ';
    const next = [...active.map(r=>r.fund+' '+part(1)), ...(left ? [rest+part(left)] : [])].join('，');
    const change = rows.some(r=>['buy','sell'].includes(r.action)) || (left>0 && waits.value==='QQQ' && idle.before!==idle.hold);
    const old = !board || offline || rows.length!==2 || !valid(idle.average) || idle.day!==last ||
      rows.some(r=>r.day!==last || (board.clock.open ? r.next!==board.clock.day : r.day!==board.clock.day));
    text('bounceDay',`按美东 ${day(last)} 收盘`);
    text('bounceState', old ? '等收盘价' : change ? '要换仓' : '没有新买卖');
    $('bounceState').className = 'pill'+(old || change ? ' warn' : ' match');
    text('bounceLead', old ? '等待 QQQ 和 SMH 同一交易日的确认收盘价，暂不显示换仓计划。' :
      change ? `模型计划在${when(rows[0].next)}调为 ${next}。` : `模型配置为 ${next}。${when(rows[0].next)}没有新的买卖。${rows.some(r=>r.sold) ? '最近刚卖过，漏卖的看下面。' : ''}`);
    const risk = .05*(active.length*3+(index?left:0))/divisor;
    text('bounceStress', !budget.validity.valid ? '账户金额请填 1 到 10 亿之间的美元数，或者留空。' : old ? '' : risk ?
      `上面这样拿，QQQ 和 SMH 一天都跌 5% 的话，整个账户大约亏 ${fmt(risk*100)}%${input ? `（${dollars(risk*input)}）` : ''}。` : '');
    $('bounceStress').hidden = !$('bounceStress').textContent;
    const waiting = old ? [] : rows.filter(r=>r.action==='wait' && r.fall<0 && valid(r.price));
    text('bounceNext', waiting.length ? `想搏反弹，等 ${waiting.map(r=>`${r.fund} 跌到约 ${dipLevel(r).toFixed(1)}`).join('，或 ')}，收盘还在那里或更低，下一个开盘买。`+
      (waiting.every(r=>r.ahead?.length) ? `没到也会变近：这一场 QQQ 和 SMH 只跌 1% 的话，下一场的门槛是 ${waiting.map(r=>`${r.fund} 约 ${dipAhead(r, r.ahead[0]).toFixed(1)}`).join('、')}。` : '') : '');
    $('bounceNext').hidden = !waiting.length;
    text('bounceOdds', old ? '' : idle.hold ? 'QQQ 在 200 日均线上方时，2010 年以来这样买过 154 次，68% 赚，平均 +1.4%，亏的平均 −6.2%，最差 −28%。' :
      'QQQ 在 200 日均线下方时，2010 年以来这样买过 56 次，77% 赚，平均 +6.0%，亏的平均 −6.5%，最差 −17%。平均三周多才来一次。2026 年 11 月的三笔是赚 8.8%、亏 11.7%、亏 7.1%。');
    const s = info.short;
    text('bounceShort', old || !s || !s.weak && s.action==='wait' ? '' : `弱市也做反向：QQQ 两日 RSI 冲过 95，下一个开盘买 SQQQ。`+
      ({buy:'现在符合，下一个开盘买。',hold:`正在拿着，第 ${s.held} 天。QQQ 收盘低于 ${fmt(s.sellBelow)} 就在下一个开盘卖。`,sell:'下一个开盘卖。'}[s.action] ||
        (valid(s.buyAt) ? `下一次要等 QQQ 收在 ${fmt(s.buyAt)} 或更高（再涨 ${s.rise}%）。` : '现在离得还远。'))+
      '1999 年以来 44 次，70% 赚，平均 +2.5%，最差 −30%。真实的 SQQQ 从 2010 年起 17 次，76% 赚，平均 +2.0%，最差 −11%。');
    $('bounceShort').hidden = !$('bounceShort').textContent;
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
    const line = r => valid(r.buyAt) ? [`${r.index} 收盘在这里或更低才买`, fmt(r.buyAt), [r.fall<0 && `再跌 ${(-r.fall).toFixed(1)}%`, valid(r.price) && `约等于 ${r.fund} ${dipLevel(r).toFixed(1)}`].filter(Boolean).join('，')] :
      valid(r.sellAbove) ? [`${r.index} 收盘高过这里就卖`, fmt(r.sellAbove), '次日开盘卖。不是挂单价'] :
      r.action==='wait' ? ['下次收盘', '跌多少都不买', '刚大涨过，跌再多两日 RSI 也到不了 5'] : ['为什么卖', r.held>=10 ? '拿满 10 天' : '回到 5 日均线上方'];
    $('bounceRows').replaceChildren(...rows.map(r => row(r.fund, '看 '+r.index, [
      [r.index+' 收盘', fmt(r.close)], ['两日 RSI', fmt(r.rsi), '低于 5 才买'], line(r),
      ['模型计划', {wait:r.sold ? `等待。模型在 ${day(r.sold)} 开盘已经卖出。按模型买的，IBKR 里还有就在下一个开盘卖` : '等待',
        buy:`${when(r.next)}买入 ${r.fund}，计划比例 ${part(1)}`+(r.sold ? '。手上还有上次没卖的，就只补到这个比例' : ''), hold:`持有。到 ${day(r.day)} 收盘共 ${r.held} 天，最多 10 天。当时没买的别补，那一份先按闲钱放`,
        sell:board.clock.open ? `模型计划在今天开盘卖出 ${r.fund}。在 IBKR 核对，还没卖就现在卖` : `${when(r.next)}卖出 ${r.fund}`}[r.action], '', 'say']
    ])), row('闲钱', '看 QQQ', [['QQQ 收盘', fmt(idle.close)], ['200 日均线', fmt(idle.average)],
      ['离均线', pct(100*(idle.close/idle.average-1))], ['放在哪', !left ? '模型满仓，没有闲钱' : rest+part(left), index ? '' : '短期国债 ETF', 'say']]));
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
    $('plan').hidden = !strategy || filter!=='luk';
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
    // Start where there is something to see.
    if (!filter && last) filter = ['large','dip','near'].find(k=>last.rows.some(r=>matches(r,k))) || 'dip';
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
    const outerName = kind && kind!=='regular' ? sessions[kind] : '盘外';
    text('outerPrice',outerName+'价');
    text('outerGap',outerName+'涨跌');
    const term = $('search').value.trim().toUpperCase();
    const rows = all.filter(r => matches(r, filter) && r.symbol.includes(term));
    if (order[filter]) rows.sort(order[filter]);
    document.querySelectorAll('[data-filter]').forEach(b => {
      const key = b.dataset.filter;
      b.setAttribute('aria-pressed',key===filter);
      b.textContent = tabs[key]+(last ? ' '+all.filter(r=>matches(r,key)).length : '');
    });
    const [head,why] = last && filter ? advice(filter) : ['',''];
    $('scanAdvice').hidden = !head;
    $('scanAdvice').replaceChildren(element('b',head),why);
    $('results').replaceChildren();
    $('noMatch').hidden = !!rows.length;
    text('noMatch',last ? (term?'没有匹配的代码，请尝试“全部”。':filter==='dip'?'现在没有跌够的强势股。「快到价」列出要等的价。':'当前条件下没有匹配的股票。') : '等待首轮完整扫描…');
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
      const back = {look:'已回升',soon:'待回升'}[row.signal], kind = row.pick==='near' && row.fall<-10 ? '强势' : tabs[row.pick];
      const label = filter==='large' ? {buy:'要买',sell:'要卖',hold:`拿着 · 第 ${row.large.held} 天`,wait:gap(row)>=0 ? '盘中到价' : '等'}[row.large.action] : filter==='luk' ? back || '次日观察' : filter!=='all' ? '' : kind || (back ? '回踩 · '+back : '—');
      const status = cell([label,filter!=='large' && (row.pick || back) && (row.confirmed ? !label && '已收盘' : '暂估')].filter(Boolean).join(' · '),(filter==='large' ? row.large.action==='buy' : row.pick==='dip')?'up':row.pick==='pop'?'down':back || item?'e10':'');
      if (item && filter==='luk') {
        const note = document.createElement('small');
        note.className = 'levels';
        note.textContent = '次日观察 · '+levels(item);
        status.append(note);
      }
      cell(fmt(row.price));
      const wait = filter==='large' ? row.large : row, reached = filter==='large' ? row.large.action==='buy' || gap(row)>=0 : row.pick==='dip';
      cell(filter==='large' && valid(wait.sellAbove) ? '收盘 > '+fmt(wait.sellAbove)+' 卖' : fmt(wait.buyAt),reached?'up':'');
      cell(filter==='large' ? valid(wait.buyAt) ? gap(row)>=0 ? '已到' : pct(gap(row)) : '—' : !valid(row.fall) ? '—' : row.pick==='dip' ? '已到' : pct(row.fall));
      cell(pct(row.change),direction(row.change));
      cell(valid(row.rsi) ? row.rsi.toFixed(1) : '—');
      cell(pct(row.half),direction(row.half));
      cell(pct(row.fifty));
      cell(pct(row.long));
      const quote = row.outer;
      const value = cell(fmt(quote?.price));
      if (quote) {
        const ts = document.createElement('small');
        ts.textContent = et.format(quote.asOf*1000)+' 美东';
        value.append(ts);
        value.title = quote.source+' · '+quote.day;
      }
      cell(pct(quote?.change),direction(quote?.change));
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
