'use strict';

// Every message for the phone, with everything that stands behind it. The newest one is open. Nothing is sent from here.
(() => {
  const lang=(zh,en)=>window.KantuLang?.en?en:zh;
  const el=(tag,value='',cls='')=>{ const n=document.createElement(tag); n.textContent=value; n.className=cls; return n; };
  const when=new Intl.DateTimeFormat('zh-CN',{timeZone:'Australia/Adelaide',month:'numeric',day:'numeric',weekday:'short',hourCycle:'h23',hour:'2-digit',minute:'2-digit'});
  const ways=()=>({breakout:lang('突破单','Breakout'),bounce:lang('急跌反弹','Sharp fall, fund'),large:lang('大公司急跌','Sharp fall, large stock'),
    short:lang('弱市做空','Short in a weak market'),failure:lang('反弹失败','Failed rally')});
  let data, drawn='';

  // The few marks the messages use: **bold**, numbered lines, dashes and a rule. Never as markup.
  function write(text) {
    const box=el('div','','msText');
    for (const line of text.split('\n')) {
      if (!line.trim()) continue;
      if (/^-{3,}$/.test(line.trim())) { box.append(el('hr')); continue; }
      const p=el('p');
      line.replace(/^- /,'· ').split('**').forEach((part,i)=>{ if (part) p.append(i%2 ? el('b',part) : part); });
      box.append(p);
    }
    return box;
  }
  function row(m, open) {
    const box=el('article','','msRow'+(m.act && m.open ? ' act' : '')), more=el('details'), head=el('summary',lang('完整说明','Full message'));
    const valid=!m.act ? '' : m.open ? lang(' · 还有效，到 ',' · valid until ')+when.format(m.until*1000) : lang(' · 已过时间',' · expired');
    const state=m.kind==='conflict' && m.state==='requested'?lang('Claude 已提交','Requested via Claude'):m.stateText;
    box.append(el('small',when.format(m.at*1000)+' · '+state+valid),el('strong',m.text));
    more.open=open;
    more.append(head,write(m.detail));
    box.append(more);
    return box;
  }
  function render() {
    if (!data?.rows) return;
    const key=JSON.stringify([data,lang('zh','en')]);
    if (key===drawn) return;
    drawn=key;
    window.KantuLab?.alerts({conflict24h:data.conflict24h,rows:data.rows.filter(r=>r.kind==='conflict')});
    const rows=data.rows, first=rows.find(m=>m.act && m.open) || rows[0], rest=rows.filter(m=>m!==first);
    $('msState').textContent=!data.enabled ? lang('手机提醒没开','Phone alerts are off') : data.listening ? lang('手机通道待命中','Phone line is listening') : lang('手机提醒已开','Phone alerts are on');
    $('msState').className='pill'+(data.enabled ? data.listening ? ' up' : ' match' : ' warn');
    if(data.conflict24h) $('msState').append(lang(' · 军事冲突全天提醒',' · 24/7 conflict alerts'));
    $('msLatest').replaceChildren(first ? row(first,true) : el('p',lang('还没有提醒。开盘前 3 小时会发第一条，先写要做什么。','No messages yet. The first one comes three hours before the opening and starts with what to do.')));
    $('msOlder').hidden=!rest.length;
    $('msCount').textContent=lang('之前的提醒 ','Earlier messages ')+rest.length;
    $('msRows').replaceChildren(...rest.map(m=>row(m,false)));
    const p=data.picks, list=p?.rows || [], price=v=>valid(v) ? fmt(v) : '—';
    $('msPicks').hidden=!list.length;
    $('msPickSum').textContent=lang('提醒过的单子','What became of the picks')+(p?.closed ? lang(` · 已结 ${p.closed} 笔，赚钱 ${p.won} 笔，平均 ${pct(100*p.mean)}，账户 ${pct(100*p.account)}`,` · ${p.closed} closed, ${p.won} won, mean ${pct(100*p.mean)}, account ${pct(100*p.account)}`) : '');
    $('msPickRows').replaceChildren(...list.map(i=>{
      const tr=el('tr'), name=el('th',i.symbol), state={planned:lang('等开盘','Waiting for the opening'),missed:lang('没触发','Not triggered'),open:lang('拿着','Held'),sell:lang('下一个开盘卖','Sold at the next opening'),
        half:lang(`${price(i.half)} 卖了一半，剩下止损 ${price(i.guard)}`,`Half sold at ${price(i.half)}, stop for the rest ${price(i.guard)}`)};
      name.append(el('small',i.day.slice(5).replace('-','/')));
      tr.append(name,el('td',ways()[i.kind]||i.kind),el('td',price(i.paid)),el('td',i.half && i.sold ? price(i.half)+' / '+price(i.sold) : price(i.sold || i.half)),
        el('td',i.state==='closed' ? pct(100*i.net)+(i.why==='stop' ? lang(' 止损',' stopped') : '') : state[i.state]||i.state,i.state==='closed' ? direction(i.net) : ''));
      return tr;
    }));
  }
  async function load() {
    try {
      const reply=await fetch('/api/messages',{cache:'no-store'});
      if (reply.ok) { data=await reply.json(); render(); }
    } catch {}
  }
  document.addEventListener('kantulanguage',()=>{ drawn=''; render(); });
  document.addEventListener('visibilitychange',()=>{ if (!document.hidden) load(); });
  setInterval(()=>{ if (!document.hidden) load(); },15000);
  load();
})();
