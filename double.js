'use strict';

// The bold trade: whether now is a time for it, the prices of its two resting orders, and what the owner has typed so far.
(() => {
  const input = $('dipBudget'), form = $('doubleForm');
  let mode = '', saving = false, drawn = '';
  const dollars = x => x.toLocaleString('en-US',{style:'currency',currency:'USD',maximumFractionDigits:0});
  const short = value => value.slice(5).replace('-','/');
  const part = x => Math.round(100*x)+'%';
  const typed = () => $('doubleMoney').valueAsNumber>0 ? $('doubleMoney').valueAsNumber : input.valueAsNumber>0 ? input.valueAsNumber : 0;
  const odds = {half:{doubled:18, quarter:12, other:5, loss:15, signal:23, won:3}, full:{doubled:30, quarter:21, other:9, loss:30, signal:40, won:6}};      // tools/double_study.py

  function when(due) {
    const clock = board.clock, today = clock.open ? clock.day : null, next = localFull.format(clock.nextOpen*1000);
    return due===today ? '今天开盘' : due && due<(today || clock.day) ? `${short(due)} 开盘就该做，还没做就在下一个开盘` : `下一个开盘（${next}）`;
  }

  function begin(d) {
    const way = $('doubleWay').value, w = d.ways[way], o = odds[way], money = typed(), sky = d.weather, cost = money*w.first, s = d.signal;
    if (!d.stopped && sky?.fit && !s?.wait) {
      const guard = riskNotice('double',d.fund,board.breakout?.day);
      if (guard) {
        text('doubleState','风险观察');
        $('doubleState').className='pill warn';
        return 'SOXL '+guard+'。保留长线模型对照，暂不显示新单仓位。';
      }
    }
    text('doubleState', d.stopped ? '停手' : !sky ? '读取中' : !sky.fit ? '现在别做' : s?.fresh ? '机会最高的时候' : s?.wait ? '先等几天' : '现在适合做');
    $('doubleState').className = 'pill'+(d.stopped || sky && !sky.fit ? ' warn' : !sky ? '' : s?.wait && !s.fresh ? ' match' : ' up');
    if (d.stopped) return '连亏两次了，按规则停手。这时候最想翻本，也最容易越亏越多。';
    if (!sky) return '正在读取 SMH 和 SOXL 的收盘价。';
    const now = `SMH 这三个月里从一年高点最多跌过 ${part(-sky.fall)}，现在每天波动约 ${(100*sky.move).toFixed(1)}%。`;
    if (!sky.fit) return now+`要跌过 30%、每天波动 3% 以上才做。平时做，半年内翻倍的只有 ${o.other}%，亏的一样多。`;
    const buy = `下一个开盘（${localFull.format(board.clock.nextOpen*1000)}）用账户的 ${part(w.first)} 买 SOXL${money ? `，${dollars(cost)}，约 ${Math.floor(cost/d.close)} 股（按收盘 ${fmt(d.close)}）` : ''}。买到后点「买到了」，这里会算出后面的价格。`;
    if (s?.fresh) return now+`${short(s.fired)} 还出现了普涨信号：大多数股票刚一起跌过，十天内又一起涨。这时候半年内翻倍的约 ${o.signal}%，十次里约 ${o.won} 次赚钱。没有信号时翻倍的是 ${o.doubled}%。`+
      (way==='half' ? `直接满仓更划算，约 ${odds.full.signal}% 翻倍，但没成会亏三成。` : '')+`信号出现后五个交易日内买都算。要做的话：`+buy;
    if (s?.wait) return now+`可以做，但等到 ${localFull.format(s.look*1000)} 看这里再决定更好。${short(s.low)} 大多数股票一起跌过，美东 ${short(s.until)} 收盘前要是又一起涨回来，就是翻倍机会最高的时候：直接满仓半年内约 ${odds.full.signal}% 翻倍，现在是 ${odds.full.doubled}%。多半等不到，但等一下不吃亏，到时候照样可以先半仓。`;
    return now+`像现在这样的时候，半年内翻倍的约 ${o.doubled}%，一个季度内约 ${o.quarter}%。没翻倍的多数亏 ${o.loss}% 左右。要做的话：`+buy;
  }

  // How far the breadth signal is, in small print
  function note(d) {
    const s = d.signal;
    if (!s || s.fresh || d.trade || d.stopped || !d.weather?.fit) return '';
    if (!s.wait) return '还有更好的时候：大多数股票先一起跌、十天内又一起涨。几年才一次，出现了这里会写出来。';
    return `还差多少：近十天平均 ${part(s.average)} 的股票上涨，要到 ${(100*s.goal).toFixed(1)}%，剩下 ${s.left} 个交易日每天要有约 ${part(s.need)} 的股票涨。`;
  }

  function running(d) {
    const t = d.trade, shares = t.fills.length>1 || !t.add ? t.shares : t.fills[0].shares, count = x => x.toLocaleString('en-US',{maximumFractionDigits:2});
    text('doubleState', {hold:'拿着', add:'要加仓', goal:'到过翻倍价', stop:'到过止损价', check:'去核对', time:'到期要卖', split:'价格变了'}[t.state]);
    $('doubleState').className = 'pill'+(t.state==='hold' ? ' match' : t.state==='add' || t.state==='goal' ? ' up' : ' warn');
    const orders = `IBKR 里挂两张卖单，都选 GTC，各 ${count(shares)} 股：限价 ${fmt(t.goal)}，止损 ${fmt(t.stop)}。绑成 OCA，成交一张就自动撤掉另一张。`;
    const worth = valid(t.value) ? `账户按 ${short(d.day)} 收盘约 ${dollars(t.value)}（${pct(100*t.change)}）。` : '';
    return worth+{
      hold:() => orders+(valid(t.add) ? `SOXL 收盘到 ${fmt(t.add)}，就在下一个开盘把剩下的 ${dollars(t.cash)} 全部买进。` : '别的不用管，也别提前卖。'),
      add:() => `${short(t.since)} 收盘到了加仓线。${when(t.due)}把剩下的 ${dollars(t.cash)} 全部买 SOXL，约 ${Math.floor(t.cash/d.close)} 股。买到后点「加好了」，再按新的价格改那两张卖单。`,
      goal:() => `${short(t.since)} 碰到过翻倍价 ${fmt(t.goal)}。去 IBKR 看卖掉没有，卖掉了就点「卖掉了」。`,
      stop:() => `${short(t.since)} 碰到过止损价 ${fmt(t.stop)}。去 IBKR 看卖掉没有，没卖掉就现在卖，然后点「卖掉了」。`,
      check:() => `${short(t.since)} 翻倍价和止损价都碰过，去 IBKR 看成交了哪一张，然后点「卖掉了」。`,
      time:() => `满 ${d.sessions} 个交易日了。${when(t.due)}全部卖出，先撤掉那两张单，然后点「卖掉了」。`,
      split:() => 'SOXL 的价格被重新折算过，可能拆股或并股了。先撤销记录，再按 IBKR 里现在的股数和均价重新填。'
    }[t.state]();
  }

  function open(next) {
    mode = mode===next ? '' : next;
    text('doubleError','');
    if (mode) {
      const d = board.double, t = d.trade;
      $('doublePrice').value = '';
      $('doubleShares').value = '';
      $('doubleDay').value = board.clock.day;
      if (mode==='begin' && !$('doubleMoney').value && input.valueAsNumber>0) $('doubleMoney').value = input.value;
      if (mode==='add') $('doubleShares').placeholder = '约 '+Math.floor(t.cash/d.close);
    }
    drawn = '';
    render();
    if (mode) $(mode==='begin' && !$('doubleMoney').value ? 'doubleMoney' : 'doublePrice').focus();
  }

  function render() {
    const d = board?.double;
    $('double').hidden = !d;
    if (!d) return;
    const key = JSON.stringify([d, board.guards, mode, saving, offline, $('doubleWay').value, typed(), board.clock.open, board.clock.nextOpen]);
    if (key===drawn) return;
    drawn = key;
    const t = d.trade;
    text('doubleLead', (offline ? '页面没有更新，请先核对行情。' : '')+(t ? running(d) : begin(d))+(d.warning ? `行情读取有问题（${d.warning}），正在重试。` : ''));
    text('doubleNote', note(d));
    $('doubleChoose').hidden = !!t;
    $('doubleLevels').hidden = !t || t.state==='split';
    if (t) $('doubleLevels').replaceChildren(...[['加仓线', valid(t.add) ? '收盘 '+fmt(t.add) : t.fills.length>1 ? '已加满' : '不加仓'], ['止损价', fmt(t.stop)], ['翻倍价', fmt(t.goal)], ['最晚卖出', `${short(t.last)} 开盘，第 ${t.lasted} / ${d.sessions} 天`]].map(([label, value]) => {
      const box = document.createElement('div'), b = document.createElement('b');
      b.textContent = value;
      box.append(label, b);
      return box;
    }));
    const past = d.past.map(p=>`${short(p.began)} 到 ${short(p.ended)} ${pct(100*p.change)}`).join('，');
    text('doublePast', past ? '做过的：'+past+'。' : '');
    const buttons = !t ? (d.stopped ? [] : [['begin','买到了']]) : [...(valid(t.add) && t.fills.length===1 ? [['add','加好了']] : []), ['end','卖掉了'], ['undo', t.fills.length>1 ? '撤销加仓' : '填错了，撤销']];
    $('doubleActions').replaceChildren(...buttons.map(([name, label]) => {
      const b = document.createElement('button');
      b.textContent = label;
      b.dataset.go = name;
      b.disabled = saving || offline;
      b.setAttribute('aria-expanded', mode===name);
      return b;
    }));
    form.hidden = !mode;
    for (const [id, shown] of [['doubleMoney',mode==='begin'],['doubleShares',mode!=='end']]) { $(id).closest('label').hidden = !shown; $(id).required = shown; }
    text('doubleSave', saving ? '保存中…' : '保存');
    $('doubleSave').disabled = saving;
    $('doubleError').hidden = !$('doubleError').textContent;
  }

  async function save(payload) {
    saving = true;
    text('doubleError','');
    render();
    try {
      await send('double', {...payload, revision:board.double.revision});
      mode = '';
    } catch (error) { text('doubleError', error.message); }
    saving = false;
    await load();
    drawn = '';
    render();
  }

  $('doubleActions').onclick = e => {
    const name = e.target.closest('button')?.dataset.go;
    if (name==='undo') { if (confirm(KantuLang.text(board.double.trade.fills.length>1 ? '去掉加仓那一笔？' : '删掉这条记录？IBKR 里的单和持仓不受影响。'))) save({do:'undo'}); }
    else if (name) open(name);
  };
  form.onsubmit = e => {
    e.preventDefault();
    save({do:mode, way:$('doubleWay').value, start:$('doubleMoney').valueAsNumber, price:$('doublePrice').valueAsNumber, shares:$('doubleShares').valueAsNumber || undefined, day:$('doubleDay').value});
  };
  $('doubleCancel').onclick = () => open(mode);
  $('doubleWay').onchange = render;
  for (const field of [input, $('doubleMoney')]) field.addEventListener('input', render);
  for (const name of ['boardrender','watchchange']) document.addEventListener(name, render);
})();
