// Replay is local and read-only. Minute lows determine touches, never account fills.
(() => {
  let report, current, selectedEvent, loading=false;
  const timeAt=t=>et.format(t*1000);
  const net=n=>valid(n)?pct(100*n):'—';
  const offsets = new Map();
  function plot(id,series,marker,reference=null) {
    const svg=$(id), w=Math.max(265,svg.clientWidth), h=128, edge=w-52;
    const prices=series.filter(valid);
    if (!prices.length) { svg.replaceChildren(); return; }
    const top=Math.max(...prices), bottom=Math.min(...prices);
    const x=i=>5+(edge-10)*((i+1)/series.length);
    const y=v=>10+(top-v)*84/Math.max(.0001,top-bottom);
    const items=[];
    const add=(tag,attrs,label)=>{
      const n=document.createElementNS('http://www.w3.org/2000/svg',tag);
      for (const [k,v] of Object.entries(attrs)) n.setAttribute(k,v);
      if (label) n.textContent=label;
      items.push(n);
    };
    for (const level of [top,bottom]) {
      add('line',{x1:4,x2:edge,y1:y(level),y2:y(level),stroke:'var(--line)'});
      add('text',{x:w-2,y:y(level)+4,'text-anchor':'end'},fmt(level));
    }
    add('text',{x:4,y:120},'09:30');
    add('text',{x:edge,y:120,'text-anchor':'end'},timeAt(current.close));
    let path='',move=true;
    series.forEach((v,i)=>{
      if (!valid(v)) { move=true; return; }
      path+=(move?'M':'L')+x(i)+' '+y(v);
      move=false;
    });
    add('path',{d:path,fill:'none',stroke:'var(--blue)','stroke-width':1.6});
    if (valid(reference) && reference<=top && reference>=bottom) {
      add('line',{x1:4,x2:edge,y1:y(reference),y2:y(reference),stroke:'var(--warn)','stroke-dasharray':'4 3'});
    }
    if (marker>=0 && valid(series[marker])) {
      const cx=x(marker);
      add('line',{x1:cx,x2:cx,y1:4,y2:100,stroke:'var(--warn)','stroke-dasharray':'3 2'});
      add('circle',{cx,cy:y(series[marker]),r:4,fill:'var(--warn)'});
    }
    svg.setAttribute('viewBox','0 0 '+w+' '+h);
    svg.replaceChildren(...items);
  }
  function fund(){
    if (!current) return;
    const n=$('mrLevel').valueAsNumber, level=valid(n)&&n>0?n:null;
    const tape=current.muu;
    const ix=level?tape.findIndex(x=>x && x[0]<=level+1e-6):-1;
    const low=Math.min(...tape.filter(Boolean).map(b=>b[0]));
    text('mrFund','MUU 收 '+fmt(current.prices.MUU)+' · 低 '+fmt(low));
    plot('mrFundChart',tape.map(x=>x?.[2]),ix,level);
    let line='输入参考价，核对首次跌至该价的分钟和此后反弹。';
    if (level) {
      if (ix<0) line='有效行情中未触及 '+fmt(level)+'。';
      else {
        const after=tape.slice(ix+1).filter(Boolean);
        const high=after.length?Math.max(...after.map(x=>x[1])):null;
        line=timeAt(current.start+60*ix)+' 触及 '+fmt(level)+'，该分钟最低 '+fmt(tape[ix][0])+'。'+
          (high?'之后最高 '+fmt(high)+'。':'')+'收盘较参考价 '+net(current.prices.MUU/level-1)+'。';
      }
    }
    if (tape.includes(null)) line+=' 部分分钟缺失，只反映已知行情。';
    text('mrStop',line);
  }
  function explain(){
    const r=selectedEvent;
    plot('mrStockChart',current.path,r?(r.end-current.start)/300-1:-1);
    const grid=$('mrResults');
    grid.replaceChildren();
    if (!r) { text('mrNote',''); return; }
    const card=(title,body,rate)=>{
      const box=document.createElement('div'), value=document.createElement('b'), detail=document.createElement('span');
      value.textContent=title+(valid(rate)?'　'+net(rate):'');
      detail.textContent=body;
      detail.className='hint';
      box.append(value,detail);
      grid.append(box);
    };
    const order=r.order;
    card('延迟 5 分钟做空',timeAt(order.active)+' 模拟卖出 '+fmt(r.direct)+' · '+timeAt(current.close-300)+' 回补 '+fmt(current.exit),r.net);
    card('等反弹限价',fmt(order.limit)+' · '+timeAt(order.active)+'–'+timeAt(order.expires)+' · '+
      (r.status==='filled'?timeAt(order.filled)+' 这根模拟成交 '+fmt(order.paid):r.status==='missed'?'未成交':'行情不完整'),r.limitNet);
    text('mrNote',timeAt(r.end)+' 收 '+fmt(r.price)+'，跌破 '+fmt(r.level)+'，量比 '+r.ratio.toFixed(2)+'×，SOXX 相对 QQQ '+signed(r.lead)+' 个百分点。'+
      '限价按原始破位价向上取到分，穿过至少 1 美分才算成交。两种模拟均扣往返 0.20%。');
  }
  function choose(day){
    current=report.sessions.find(s=>s.day===day) || report.sessions[0];
    if (!current) return;
    $('mrDay').value=current.day;
    $('mrLevel').value=offsets.get(current.day) ?? (report.reference?.day===current.day?report.reference.price:'');
    text('mrStock','MU 收 '+fmt(current.prices.MU)+'　'+net(current.prices.MU/current.reference-1));
    text('mrStockNote','5 分钟收线 · 美东');
    const rows=current.records;
    selectedEvent=rows[0];
    text('mrHint',(rows.length?'这一天出现 '+rows.length+' 次，按日统计只算第一次。点时间对比两种模拟入场。':'这一天没有符合条件的收线。')+
      (current.missing?' 部分时段缺少行情。':''));
    const list=$('mrOptions');
    list.replaceChildren(...rows.map((r,i)=>{
      const btn=document.createElement('button');
      btn.type='button';
      btn.textContent=timeAt(r.end);
      btn.setAttribute('aria-pressed',String(i===0));
      btn.onclick=()=>{
        selectedEvent=r;
        for(const other of list.children) other.setAttribute('aria-pressed',String(other===btn));
        explain();
      };
      return btn;
    }));
    fund();
    explain();
  }
  async function sync(){
    if (offline) { text('mrStatus','连接中断 · 仅回看'); return; }
    if (!valid(board?.reviewAt)||loading) return;
    if (report && board.reviewAt===report.updated) {
      text('mrStatus',report.warning || (current?'历史回放':'等待收盘行情'));
      return;
    }
    loading=true;
    try {
      const res=await fetch('/api/mu-review',{cache:'no-store',signal:AbortSignal.timeout(10000)});
      if (!res.ok) throw Error();
      report=await res.json();
      const sessions=report.sessions || [];
      $('mrContent').hidden=$('mrDay').hidden=!sessions.length;
      text('mrStatus',report.warning || (sessions.length?'历史回放':'等待收盘行情'));
      if (!sessions.length) return;
      $('mrDay').replaceChildren(...sessions.map(s=>new Option('美东 '+s.day,s.day)));
      choose(sessions[0].day);
    } catch { text('mrStatus','复盘行情暂不可用'); }
    finally { loading=false; }
  }
  $('mrDay').onchange=e=>choose(e.target.value);
  $('mrLevel').oninput=()=>{offsets.set(current.day,$('mrLevel').value);fund();};
  new ResizeObserver(()=>{if(current){fund(); explain();}}).observe($('mrContent'));
  for (const event of ['boardrender','watchchange']) document.addEventListener(event,sync);
  if (board) sync();
})();
