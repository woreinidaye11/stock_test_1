'use strict';

(() => {
  // Sizes of single orders under a chosen plan. No signal depends on this and nothing is sent to a broker.
  const MARGIN=.75;           // equity a 3x fund needs
  // Part of the account for a dip and for a breakout, the same while QQQ is under its 200-day average, and the largest total.
  const PLANS={calm:[.25,.25,.25,.25,1], weak:[.25,.25,.5,.5,1], weakest:[.25,.25,.625,.625,1.25], cash:[.5,.5,.5,.5,1],
    1:[.5,.25,.5,.25,1], 1.25:[.625,.3125,.625,.3125,1.25], 1.5:[.75,.375,.75,.375,1.5], 2:[1,.5,1,.5,2]};
  // Trades, share won, mean loss and worst loss of one order, from tools/gear_study.py
  const ODDS={'breakout|SOXL':[416,.618,-.0387,-.1925], 'breakout|LABU':[425,.593,-.0317,-.153],
    'bounce|SOXL':[105,.686,-.0745,-.2755], 'bounce|TQQQ':[105,.714,-.0494,-.1915]};
  const table=$('lvPlans'), money=$('lvMoney'), top=$('dipBudget'), style=$('lvStyle');
  let plan='1', drawn;
  try { const saved=localStorage.getItem('kantu-gear'); if (PLANS[saved]) plan=saved; } catch {}
  const el=(tag,value='',cls='')=>{ const node=document.createElement(tag); node.textContent=value; node.className=cls; return node; };
  const dollars=x=>x.toLocaleString('en-US',{style:'currency',currency:'USD',maximumFractionDigits:0});
  const share=x=>(100*x).toFixed(Math.abs(100*x)%1<.05 || Math.abs(100*x)%1>.95 ? 0 : 1)+'%';

  // {size, loan, call, short}: parts of the account, and the fall after which the broker wants more equity.
  function size(part) {
    const most=1/MARGIN/1.001, taken=Math.min(part,most), loan=Math.max(0,taken-1);
    return {size:taken, loan, call:loan ? Math.max(0,1-loan/((1-MARGIN)*taken)) : null, short:part>most+1e-9};
  }
  function orders(weak) {
    const full=/^[12]/.test(plan) && style.value==='full', p=full ? Array(5).fill(Number(plan)) : PLANS[plan], b=board.breakout, found=[];
    for (const x of b?.rows||[]) {
      const flagged=x.step && !hotReplay(x) && riskNotice('breakout',x.fund,b.day);
      found.push({key:'breakout|'+x.fund, name:x.fund+' 突破单', part:weak?p[3]:p[1], price:valid(x.level)?x.level:x.close+(x.step||0),
        note:!x.step?'今晚没有这张单':flagged?'今晚有，但标了风险':'今晚可以挂'});
    }
    for (const r of board.dips?.rows||[]) {
      const level=r.action==='wait' && valid(r.buyAt) && valid(r.price) ? r.price*(1+3*(r.buyAt/r.close-1)) : r.price;
      found.push({key:'bounce|'+r.fund, name:r.fund+' 抄底', part:weak?p[2]:p[0], price:level,
        note:{buy:'下一个开盘买',hold:'拿着',sell:'要卖'}[r.action]||'还没跌到'});
    }
    // One order seldom needs a loan. Two on the same evening do.
    if (found.length && !full) found.push({key:'', name:'两张一起买进', part:Math.min(p[4],2*Math.max(weak?p[2]:p[0],weak?p[3]:p[1])), price:null, note:'同一晚都成交的时候'});
    return found;
  }
  function render() {
    if (!board) return;
    const idle=board.dips?.idle, weak=idle ? !idle.hold : false, account=money.validity.valid && money.valueAsNumber>0 ? money.valueAsNumber : 0;
    const list=orders(weak), key=JSON.stringify([plan,style.value,account,weak,list,!!idle]);
    if (key===drawn) return;
    drawn=key;
    for (const row of table.children) {
      const on=row.dataset.plan===plan;
      row.classList.toggle('selected',on);
      row.querySelector('button').setAttribute('aria-pressed',on);
    }
    style.disabled=!/^[12]/.test(plan);
    const amount=x=>account ? dollars(x*account) : share(x);
    $('lvRows').replaceChildren(...list.map(o=>{
      const s=size(o.part), odds=ODDS[o.key], row=el('tr'), name=el('th',o.name), buy=el('td'), n=account && valid(o.price) && o.price>0 ? Math.floor(s.size*account/o.price) : 0;
      name.append(el('small',o.note));
      buy.append(el('span',share(s.size)+(account?'，'+dollars(s.size*account):'')),el('small',(n?`约 ${n} 股，按 ${fmt(o.price)}`:valid(o.price)?'按 '+fmt(o.price)+' 算':'')+(s.short?' · 已到保证金上限':'')));
      row.append(name,buy,el('td',s.loan>5e-4?amount(s.loan):'不用借'),
        el('td',s.call===null?'—':s.call<.005?'一跌就要补':'跌 '+share(s.call),s.call!==null && s.call<.1?'down':''));
      for (const loss of odds ? [odds[2],odds[3]] : [null,null]) {
        const cell=el('td',loss===null?'—':'−'+amount(-loss*s.size),'down');
        if (loss!==null && account) cell.append(el('small','账户的 '+share(-loss*s.size)));
        row.append(cell);
      }
      return row;
    }));
    const asked=Number(plan)||0;
    text('lvLead',(idle ? `现在 QQQ 在 200 日均线${weak?'下':'上'}方。` : '')+(asked>1.33 ? `3 倍基金隔夜要 75% 的保证金，最多约 1.33 倍，${asked} 倍用不满。` : '')+
      (style.value==='full' && asked ? '整笔用足是把整个账户押在一张单上。' : ''));
    $('lvLead').hidden=!$('lvLead').textContent;
    text('lvNote',(account?'':'填上账户金额，就会算出股数和美元。')+'每行都按手上没有别的仓位算。券商可以提高保证金，下单前在 IBKR 的订单预览里核对。');
  }
  table.onclick=e=>{
    const row=e.target.closest('button')?.closest('tr');
    if (!row) return;
    plan=row.dataset.plan;
    remember('kantu-gear',plan);
    render();
  };
  style.onchange=render;
  // The same amount as on the first card. It is not saved anywhere.
  money.value=top.value;
  money.oninput=()=>{ top.value=money.value; top.dispatchEvent(new Event('input')); render(); };
  top.addEventListener('input',()=>{ if (money.value!==top.value) { money.value=top.value; render(); } });
  for (const name of ['boardrender','watchchange']) document.addEventListener(name,render);
  render();
})();
