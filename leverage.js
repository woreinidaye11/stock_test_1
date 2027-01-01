'use strict';

(() => {
  // Shares for the size the owner picks. A pick also changes the amounts on the first card, never a signal, and nothing is sent to a broker.
  const table=$('lvPlans'), money=$('lvMoney'), top=$('dipBudget'), reset=$('lvReset');
  let drawn;
  const el=(tag,value='',cls='')=>{ const node=document.createElement(tag); node.textContent=value; node.className=cls; return node; };
  const dollars=x=>x.toLocaleString('en-US',{style:'currency',currency:'USD',maximumFractionDigits:0});
  const share=x=>(100*x).toFixed(Math.abs(100*x-Math.round(100*x))<.05 ? 0 : 1)+'%';
  const names={breakout:'突破',bounce:'急跌反弹',large:'大公司急跌',short:'弱市急涨',failure:'反弹失败'};
  const reasons={
    pending:'数据未齐，暂停新仓。', none:'没有符合原规则的新仓候选。', sample:'样本不足，全部观察。',
    split:'胜率与平均净收益第一名不同，暂不开新仓。', tie:'两项并列第一，暂不开新仓。',
    negative:'最高平均净收益不为正，暂不开新仓。', busy:'已有计划占用资金，暂停新仓。',
    late:'信号迟到或行情异常，暂停新仓。', passed:'已过开盘窗口，不追单。', hit:'已触价，核对原单，不再分配新仓。'
  };
  function summary(pick, winner) {
    const line = [el('strong','现金账户 · 最多一只'), '　'];
    if (winner) line.push(el('b',winner.symbol),' · ',el('span',names[winner.kind]),' · ',el('span','两项第一'));
    else line.push(el('span',reasons[pick.reason] || reasons.pending));
    for (const [field,label] of [['bestRate','胜率第一'],['bestNet','收益第一']]) {
      const matches=pick.rows.filter(r=>r[field]);
      if (!matches.length) continue;
      const r=matches[0];
      line.push('　',el('span',label),' ',matches.map(m=>m.symbol).join(' / '),' ',
        field==='bestRate' ? (100*r.wins/r.n).toFixed(2)+'%' : (100*r.mean).toFixed(3)+'%');
    }
    return line;
  }
  function render() {
    if (!board) return;
    const picked=pickedSize(), parts=picked||{dip:1/dipDivisor(),breakout:board.breakout?.share||.25};
    const account=money.validity.valid && money.valueAsNumber>0 ? money.valueAsNumber : 0;
    const stale=offline || Math.abs(Date.now()/1000-board.now)>90;
    const pick=!stale && board.cashPick || {rows:[],reason:'pending'};
    const day=board.breakout?.day;
    const inverse=(board.dips?.inverses||[]).filter(r=>r.next===day);
    const key=JSON.stringify([sizing,account,parts,pick,board.breakout?.rows.map(r=>[r.fund,r.level,r.state]),board.dips,board.large]);
    if (key===drawn) return;
    drawn=key;
    const winner=pick.rows.find(r=>r.key===pick.key);
    for (const id of ['lvWinner','pickFocus']) $(id).replaceChildren(...summary(pick,winner));
    $('pickRows').replaceChildren(...pick.rows.map(r=>{
      const tr=el('tr','',r===winner?'selected':''), title=el('th',r.symbol);
      title.append(el('small',names[r.kind]));
      tr.append(title,el('td',r.n?r.wins+' / '+r.n:'—'),
         el('td',r.n?(100*r.wins/r.n).toFixed(2)+'%':'—',r.bestRate?'best':''),
         el('td',r.n?(100*r.mean).toFixed(3)+'%':'—',r.bestNet?'best':''),
         el('td',r.n?pct(100*r.worst):'—','down'),
         el('td',!r.eligible?'样本不足':r===winner?'两项第一':r.bestNet && r.bestRate?'仅观察':r.bestRate?'胜率第一':r.bestNet?'收益第一':'仅观察'));
      return tr;
    }));
    $('inverseRows').replaceChildren(...inverse.flatMap(r=>['failure','short'].map(kind=>{
      const tr=el('tr'), stats=pick.inverseStats?.[kind+'|'+r.fund];
      const state=kind==='failure' ? r.previousFailed?'核对开盘退出':r.failed?'反弹失败':'未触发' :
        {buy:'弱市急涨',hold:'持有观察',sell:'核对开盘退出'}[r.action]||'未触发';
      tr.append(el('th',r.index+' → '+r.fund),el('td',names[kind]),el('td',state),
        el('td',stats?stats.wins+' / '+stats.n:'—'),el('td',stats?(stats.wins*100/stats.n).toFixed(1)+'%':'—'),
        el('td',stats?pct(stats.mean*100):'—'),el('td',stats?pct(stats.worst*100):'—','down'));
      return tr;
    })));
    for (const row of table.children) {
      const on=row.dataset.plan===sizing;
      row.classList.toggle('selected',on);
      row.querySelector('button').setAttribute('aria-pressed',on);
    }
    reset.hidden=!picked;
    $('lvRows').replaceChildren();
    $('lvOrders').hidden=!winner;
    if (winner) {
      const {kind,symbol}=winner, breakout=kind==='breakout';
      const source=breakout ? board.breakout.rows.find(r=>r.fund===symbol) :
        kind==='large' ? board.large.find(r=>r.symbol===symbol) :
        (kind==='bounce' ? board.dips.rows : inverse).find(r=>r.fund===symbol);
      const part=breakout ? breakPart(source,parts.breakout) : kind==='bounce' ? parts.dip : .25;
      const price=breakout ? source?.level : source?.price;
      const n=account && valid(price) && price>0 ? Math.floor(account*part/price) : 0;
      const row=el('tr'), name=el('th',symbol), buy=el('td');
      name.append(el('small',breakout?'等触发价确认':'下一个开盘 · 前收估算'));
      buy.append(el('span',share(part)+(account?' · '+dollars(part*account):'')), el('small',
        valid(price) && price>0 ? (n?'约 '+n+' 股，按 '+fmt(price):account?'不足一股':'按 '+fmt(price)+' 算') : '等待有效价格'));
      row.append(name,buy);
      for (const loss of [winner.loss,winner.worst]) {
        const cell=el('td',!valid(loss)?'—':'−'+(account?dollars(-loss*part*account):share(-loss*part)),'down');
        if (valid(loss) && account) cell.append(el('small','账户的 '+share(-loss*part)));
        row.append(cell);
      }
      $('lvRows').append(row);
    }
    text('lvLead',winner ? '已有仓位和卖出计划另行核对。' : '本场不分配新仓股数。');
    text('lvNote','仅按现金估算，不借款。请核对可用现金和真实成交。历史统计不代表下一笔胜率。');
  }
  function pick(plan) {
    pickSize(plan);
    render();
    top.dispatchEvent(new Event('input'));      // the first card draws its amounts again
    renderBreakout();
    renderHot();
  }
  table.onclick=e=>{ const row=e.target.closest('button')?.closest('tr'); if (row) pick(row.dataset.plan); };
  reset.onclick=()=>pick(null);
  // The same amount as on the first card. It is not saved anywhere.
  money.value=top.value;
  money.oninput=()=>{ top.value=money.value; top.dispatchEvent(new Event('input')); render(); };
  top.addEventListener('input',()=>{ if (money.value!==top.value) money.value=top.value; render(); });
  $('dipShare').addEventListener('change',()=>{ pickSize(null); render(); });
  for (const name of ['boardrender','watchchange']) document.addEventListener(name,render);
  render();
})();

(() => {
  const ticker=$('lcTicker'), price=$('lcPrice'), equity=$('lcEquity');
  const cash=n=>n.toLocaleString('en-US',{style:'currency',currency:'USD'});
  let symbols='';
  function calculate() {
    const rows=board?.quotes||[], key=rows.map(r=>r.symbol).join();
    if (key!==symbols) {
      const old=ticker.value;
      ticker.replaceChildren(new Option('手动输入',''),...rows.map(r=>new Option(r.symbol,r.symbol)));
      ticker.value=rows.some(r=>r.symbol===old)?old:'';
      symbols=key;
    }
    const q=rows.find(r=>r.symbol===ticker.value);
    price.readOnly=!!q;
    if (q) price.value=valid(q.price)&&!q.error?q.price:'';
    text('lcStamp',q?.asOf?`${q.symbol} 常规盘 ${q.day} 美东 ${etSeconds.format(q.asOf*1000)}${q.stale||offline?' · 报价已延迟':''}`:
      q?'当前无报价':'按输入的假设股价试算。');
    const fields=[equity,price,$('lcInitial'),$('lcKeep'),$('lcApr'),$('lcDays')];
    const [account,unit,initial,keep,apr,days]=fields.map(i=>i.valueAsNumber);
    if (!fields.every(i=>i.validity.valid&&valid(i.valueAsNumber))||initial<keep) {
      text('lcResult',initial<keep?'初始保证金比例不能低于维持比例。':'请填写有效净值和股价，检查保证金和期限。');
      text('lcStress','');
      return;
    }
    const part=Number($('lcBase').value)*Number($('lcRatio').value);
    const wanted=Math.floor(account*part/unit), cap=Math.floor(account*100/initial/unit);
    const shares=Math.min(wanted,cap), value=shares*unit, loan=Math.max(0,value-account);
    const interest=loan*apr/100*days/365, buffer=account-value*keep/100;
    const loss=value*.10+interest, left=account-loss-value*.90*keep/100;
    text('lcResult',`目标 ${fmt(part*100)}% · ${wanted} 股${wanted>cap?'，超初始保证金上限，试算降至 '+shares+' 股':''}。市值 ${cash(value)}（${fmt(100*value/account)}%），借款 ${cash(loan)}，利息 ${cash(interest)}，初始维持余量 ${cash(buffer)}。`);
    text('lcStress',`若标的跌 10%，含利息损失 ${cash(loss)}（净值的 ${fmt(100*loss/account)}%），维持余量 ${cash(left)}${left<0?'，保证金不足':''}。`);
  }
  $('lvCalc').oninput=calculate;
  $('lvCalc').ontoggle=()=>{
    if (!equity.value) equity.value=$('lvMoney').value;
    calculate();
  };
  for (const name of ['boardrender','watchchange']) document.addEventListener(name,calculate);
  calculate();
})();
