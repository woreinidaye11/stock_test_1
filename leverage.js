'use strict';

(() => {
  // Shares for the size the owner picks. A pick also changes the amounts on the first card, never a signal, and nothing is sent to a broker.
  // Trades, share won, mean loss and worst loss of one order, from tools/gear_study.py
  const ODDS={'breakout|SOXL':[416,.618,-.0387,-.1925], 'breakout|LABU':[425,.593,-.0317,-.153],
    'breakout|TQQQ':[166,.627,-.0336,-.1414], 'short|SQQQ':[44,.705,-.094,-.302],
    'bounce|SOXL':[105,.686,-.0745,-.2755], 'bounce|TQQQ':[105,.714,-.0494,-.1915]};
  const table=$('lvPlans'), money=$('lvMoney'), top=$('dipBudget'), reset=$('lvReset');
  let drawn;
  const el=(tag,value='',cls='')=>{ const node=document.createElement(tag); node.textContent=value; node.className=cls; return node; };
  const dollars=x=>x.toLocaleString('en-US',{style:'currency',currency:'USD',maximumFractionDigits:0});
  const share=x=>(100*x).toFixed(Math.abs(100*x-Math.round(100*x))<.05 ? 0 : 1)+'%';

  function orders(parts) {
    const b=board.breakout, found=[];
    for (const x of b?.rows||[]) {
      const flagged=x.step && caution('breakout',x.fund,b.day);
      found.push({key:'breakout|'+x.fund, name:x.fund+' 突破单', part:breakPart(x,parts.breakout), price:valid(x.level)?x.level:x.close+(x.step||0),
        note:!x.step?(x.calm?'只在弱市做':'今晚没有这张单'):missed(x)?'触发过了，别追':flagged?'今晚可以挂，有风险提示':'今晚可以挂'});
    }
    for (const r of board.dips?.rows||[]) {
      const level=r.action==='wait' && valid(r.buyAt) && valid(r.price) ? r.price*(1+3*(r.buyAt/r.close-1)) : r.price;
      found.push({key:'bounce|'+r.fund, name:r.fund+' 抄底', part:parts.dip, price:level,
        note:{buy:'下一个开盘买',hold:'拿着',sell:'要卖'}[r.action]||'还没跌到'});
    }
    const s=board.dips?.short;
    if (s && (s.weak || s.action!=='wait')) found.push({key:'short|SQQQ', name:'SQQQ 做空', part:.25, price:s.price,
      note:{buy:'下一个开盘买',hold:'拿着',sell:'要卖'}[s.action]||'等 QQQ 急涨'});
    return found;
  }
  function render() {
    if (!board) return;
    const picked=pickedSize(), parts=picked||{dip:1/dipDivisor(),breakout:board.breakout?.share||.25}, idle=board.dips?.idle;
    const account=money.validity.valid && money.valueAsNumber>0 ? money.valueAsNumber : 0, list=orders(parts), key=JSON.stringify([sizing,account,list,idle?.hold]);
    if (key===drawn) return;
    drawn=key;
    for (const row of table.children) {
      const on=row.dataset.plan===sizing;
      row.classList.toggle('selected',on);
      row.querySelector('button').setAttribute('aria-pressed',on);
    }
    reset.hidden=!picked;
    $('lvRows').replaceChildren(...list.map(o=>{
      const odds=ODDS[o.key], row=el('tr'), name=el('th',o.name), buy=el('td'), n=account && valid(o.price) && o.price>0 ? Math.floor(o.part*account/o.price) : 0;
      name.append(el('small',o.note));
      buy.append(el('span',share(o.part)+(account?'，'+dollars(o.part*account):'')),el('small',n?`约 ${n} 股，按 ${fmt(o.price)}`:valid(o.price)?'按 '+fmt(o.price)+' 算':''));
      row.append(name,buy);
      for (const loss of odds ? [odds[2],odds[3]] : [null,null]) {
        const cell=el('td',loss===null?'—':'−'+(account?dollars(-loss*o.part*account):share(-loss*o.part)),'down');
        if (loss!==null && account) cell.append(el('small','账户的 '+share(-loss*o.part)));
        row.append(cell);
      }
      return row;
    }));
    text('lvLead',(idle ? `现在 QQQ 在 200 日均线${idle.hold?'上方，算平时':'下方，算弱市'}。` : '')+
      (picked ? '首页和突破单也按选中的仓位显示。' : '还没选，下面是首页现在用的仓位。'));
    text('lvNote',(account?'':'填上账户金额，就会算出股数和美元。')+'下单前看一眼 IBKR 的可用资金。今天卖出的钱，IBKR 澳洲 Trading 型现金账户当场能用，其他现金账户一般要等下一个交易日。');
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
