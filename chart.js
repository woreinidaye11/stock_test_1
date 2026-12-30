'use strict';

// The price chart: candles that zoom and scroll. Recent bars come with the board, older ones from /api/candles when they come into view.
const kchart = (() => {
  const AXIS=61, HEAD=12, FOOT=24;            // the price scale, and the room above and for dates
  const MOST=46, USUAL=6, YEAR=245;     // the widest bar in pixels, where minutes start, and the bars of a full year
  const NAMES=['regular','night','pre','post'];           // PHASES of tools/watch_bars.py
  // Everything that can be switched on and off. on: shown at first with days and with minutes, null where it makes no sense.
  const PARTS=[
    {id:'ema10',name:'EMA10',color:'--c-ema10',on:[1,0],say:'最近 10 根的指数均线，跟得最紧'},
    {id:'ema21',name:'EMA21',color:'--c-ema21',on:[1,0],say:'最近 21 根的指数均线，回踩常看这条'},
    {id:'ema50',name:'EMA50',color:'--c-ema50',on:[1,0],say:'最近 50 根的指数均线'},
    {id:'ma200',name:'MA200',color:'--ink',weight:2.2,on:[0,null],say:'200 日均线，分大盘强弱用的就是它'},
    {id:'vwap',name:'VWAP',color:'--c-vwap',on:[null,1],say:'当场按成交量加权的均价，每场重新算'},
    {id:'low',name:'低锚',color:'--c-vwap',dash:'9 4',on:[null,1],say:'从最近 30 分钟的最低点开始算的 VWAP'},
    {id:'high',name:'高锚',color:'--c-vwap',dash:'2 4',on:[null,1],say:'从最近 30 分钟的最高点开始算的 VWAP'},
    {id:'plan',name:'策略价',color:'--soft',dash:'6 4',on:[1,1],say:'我们的触发价和抄底价，只有 SOXL、TQQQ、QQQ、LABU 有'},
    {id:'volume',name:'成交量',pane:true,on:[1,1],say:'柱是每根的成交量，线是前 20 根的平均'},
    {id:'flow',name:'订单流 · 每根',pane:true,on:[0,0],say:'估算的净买卖：收在最高算全是买，收在最低算全是卖。没有逐笔数据，不是真实主动成交'},
    {id:'sum',name:'订单流 · 累计',pane:true,on:[0,0],say:'上面那个估算一路加起来。日线从图的左边开始加，分钟图每场重新算'},
    {id:'rsi14',name:'RSI 14',pane:true,on:[0,0],say:'高于 70 偏热，低于 30 偏冷'},
    {id:'rsi2',name:'RSI 2',pane:true,on:[0,null],say:'抄底规则看 SMH 和 QQQ 的这个数，收盘低于 5 才买'}];
  const PANE=74, side=()=>mode==='day'?0:1;
  let shown={};
  try { shown=JSON.parse(localStorage.getItem('chart-parts')) || {}; } catch {}
  const fits=(part,s)=>part.on[side()]!==null && (part.id!=='plan' || !s || levels(s).length>0) && !(['low','high'].includes(part.id) && s && !s.anchored);
  const wanted=part=>part.on[side()]!==null && (shown[part.id+side()] ?? part.on[side()]===1);
  const visible=(s,id)=>{ const part=PARTS.find(p=>p.id===id); return wanted(part) && fits(part,s); };
  const past=new Map();         // older bars by symbol, frame and session
  const kept={};                // pixels of a bar the owner zoomed to, for days and for minutes. Another symbol keeps them.
  let view=null, series=null, cursor=null, waiting=0, ready=false, off=true;

  const clamp=(x,a,b)=>Math.max(a,Math.min(b,x));
  const least=(n,edge)=>Math.min(.6,edge/Math.max(1,n));       // everything there is fits in
  const kind=()=>mode==='day'?'day':'minutes';
  const plot=()=>document.getElementById('plot');

  function older(symbol, frame, extended, session) {
    const key=[symbol,frame,extended?1:0,session].join('|');
    let found=past.get(key);
    if (!found) past.set(key,found={key,state:'new',rows:[],load() {
      if (found.state==='busy' || found.state==='done' || Date.now()<found.again) return;
      found.state='busy';
      fetch(`api/candles?symbol=${encodeURIComponent(symbol)}&frame=${frame}${extended?'&extended=1':''}`,{cache:'no-store',signal:AbortSignal.timeout(15000)})
        .then(r=>{ if (!r.ok) throw Error(); return r.json(); })
        .then(r=>{ found.rows=r.rows; found.state='done'; })
        .catch(()=>{ found.state='failed'; found.again=Date.now()+30000; })
        .finally(()=>{ if (series?.source===found) { series=null; update(); } });
    }});
    if (past.size>40) past.delete(past.keys().next().value);
    return found;
  }

  // Average price of each session, restarted with it.
  function average(rows) {
    let money=0, volume=0;
    return rows.map(b=>{ money+=(b[2]+b[3]+b[4])/3*b[5]; volume+=b[5]; return [b[0],b[1],b[2],b[3],b[4],b[5],volume?money/volume:undefined]; });
  }

  function build(d, data) {
    const daily=mode==='day', width=daily?0:Number(mode), extended=!daily && activePhase!=='regular';
    const source=older(d.symbol, daily?'1d':width===1?'1m':'5m', extended, daily?d.day:data.day+activePhase), tail=daily?d.daily.at(-1):data.minutes.at(-1);
    const key=[source.key,source.state,mode,tail,data.asOf].join('|');
    if (series?.key===key) return series;
    let bars=[], anchored=false;
    if (daily) {
      const own=new Map(d.daily.map(b=>[b[0],b])), last=d.daily.at(-1)[0];
      for (const b of source.rows) {
        if (b[0]>=last) break;
        const near=own.get(b[0]);           // the year of the board, with averages it could not know at its start
        bars.push(!near ? b : valid(near[8]) ? near : [...near.slice(0,6),...b.slice(6)]);
      }
      const end=bars.at(-1)?.[0] || '';
      bars.push(...d.daily.filter(b=>b[0]>end));
    } else {
      const first=data.minutes[0]?.[0] ?? Infinity;
      let part=[], mark=null;
      const close=()=>{ if (part.length) for (const b of groupMinutes(average(part),width)) bars.push([...b.slice(0,7),undefined,undefined,mark]); part=[]; };
      for (const b of source.rows) {
        if (b[0]>=first) break;
        if (!mark || mark.day!==b[7] || mark.phase!==NAMES[b[6]]) { close(); mark={day:b[7],phase:NAMES[b[6]]}; }
        part.push(b);
      }
      close();
      mark={day:data.day,phase:activePhase,live:true};
      const reading=data.entries?.[mode], anchors=[];
      if (reading?.low) for (const anchor of [reading.low,reading.high]) anchors.push(new Map(anchor.path.map(([t,value])=>[Math.floor(t/(width*60))*width*60,value])));
      anchored=anchors.length>0;
      for (const b of groupMinutes(data.minutes,width)) bars.push([...b.slice(0,7),anchors[0]?.get(b[0]),anchors[1]?.get(b[0]),mark]);
    }
    return series={key,source,bars,daily,width,data,anchored,symbol:d.symbol,made:{},complete:source.state==='done' || daily && d.daily.length<YEAR};
  }

  // The values behind a part, one for each bar, worked out when it is first shown.
  function values(s, id) {
    if (s.made[id]) return s.made[id];
    const b=s.bars, n=b.length, out=new Array(n), given={vwap:6,low:7,high:8}[id] ?? (s.daily ? {ema10:6,ema21:7,ema50:8}[id] : undefined);
    if (given) for (let i=0;i<n;i++) out[i]=b[i][given];
    else if (id.startsWith('ema')) {
      const k=Number(id.slice(3)), a=2/(k+1);
      let v;
      for (let i=0;i<n;i++) { v=i ? v+a*(b[i][4]-v) : b[i][4]; out[i]=i+1>=k ? v : undefined; }
    } else if (id==='ma200' || id==='usual') {
      const k=id==='ma200'?200:20, col=id==='ma200'?4:5, now=id==='ma200';     // the usual volume is that of the bars before
      for (let i=0,total=0;i<n;i++) { if (!now) out[i]=i>=k ? total/k : undefined; total+=b[i][col]-(i>=k?b[i-k][col]:0); if (now) out[i]=i+1>=k ? total/k : undefined; }
    } else if (id==='flow') for (let i=0;i<n;i++) { const [,,hi,lo,c,v]=b[i]; out[i]=hi>lo ? v*(2*c-hi-lo)/(hi-lo) : 0; }
    else if (id==='sum') { const f=values(s,'flow'); for (let i=0,total=0;i<n;i++) { if (!s.daily && i && b[i][9]!==b[i-1][9]) total=0; out[i]=total+=f[i]; } }
    else if (id.startsWith('rsi')) {
      const k=Number(id.slice(3));
      for (let i=1,up=0,down=0;i<n;i++) { const x=b[i][4]-b[i-1][4]; up=(up*(k-1)+Math.max(x,0))/k; down=(down*(k-1)+Math.max(-x,0))/k; out[i]=i>=3*k ? (up+down ? 100*up/(up+down) : 50) : undefined; }
    }
    return s.made[id]=out;
  }
  function drawn(s, id, from) {
    const v=values(s,id), start=id==='sum' && s.daily && from>0 ? v[from-1] : 0;
    return start ? v.map(x=>x-start) : v;
  }
  // The prices our two orders wait for.
  function levels(s) {
    const found=[], row=board.breakout?.rows.find(r=>r.fund===s.symbol), dip=board.dips?.rows.find(r=>r.fund===s.symbol || r.index===s.symbol);
    if (row?.step && valid(row.level)) found.push([`突破触发价 ${fmt(row.level)}`,row.level]);
    if (dip?.action==='wait' && valid(dip.buyAt)) {
      if (dip.index===s.symbol) found.push([`抄底：收盘 ≤ ${fmt(dip.buyAt)}`,dip.buyAt]);
      else if (valid(dip.price)) { const at=dip.price*(1+3*(dip.buyAt/dip.close-1)); found.push([`抄底约 ${at.toFixed(1)}（${dip.index} 收 ≤ ${fmt(dip.buyAt)}）`,at]); }
    }
    if (valid(dip?.sellAbove) && dip.index===s.symbol) found.push([`收盘 > ${fmt(dip.sellAbove)} 就卖`,dip.sellAbove]);
    return found;
  }

  function place(s, edge) {
    const key=[board.detail.symbol,mode,activePhase].join('|'), n=s.bars.length, last=s.bars.at(-1)[0];
    if (view?.key!==key) {
      const span=daySpan(), fit=edge/Math.max(1,s.complete?Math.min(n,span):span), own=kept[kind()];
      const gap=own ?? (s.daily ? fit : s.complete ? Math.max(USUAL,edge/n) : USUAL);
      view={key,gap:clamp(gap,least(Math.max(n,span),edge),own?MOST:18),back:0,stretch:1,preset:s.daily && !own ? span : 0,last,complete:s.complete};
    } else {
      if (view.last!==last) {           // new bars: stay with the latest one, or keep the past where it is
        const i=s.bars.findLastIndex(b=>b[0]===view.last);
        if (view.back>0 && i>=0) view.back+=n-1-i;
        view.last=last;
      }
      if (s.complete && !view.complete) {
        view.complete=true;
        if (view.preset && n<view.preset) view.gap=clamp(edge/n,least(n,edge),18);      // a young stock fills the width
        else if (!s.daily && !kept.minutes) view.gap=clamp(Math.max(USUAL,edge/n),least(n,edge),18);
      }
    }
    limit(n,edge);
  }
  function limit(n, edge) {
    const seen=edge/view.gap;
    view.back=clamp(view.back,-seen*.5,Math.max(0,n-seen*.3));
  }

  // Dates and times at natural borders, the important ones first, never closer than they can be read.
  function dates(s, from, to, x, edge) {
    const found=[], b=s.bars, many=to-from>130;            // single days would only clutter a long stretch
    for (let i=from;i<to;i++) {
      const now=b[i], before=b[i-1];
      let weight=0, label;
      if (s.daily) {
        const [y,m,d]=now[0].split('-');
        const day=Date.parse(now[0])/864e5, week=Math.floor((day+3)/7), was=before && Math.floor((Date.parse(before[0])/864e5+3)/7);
        weight=!before?0:before[0].slice(0,4)!==y?4:before[0].slice(5,7)!==m?Number(m)%3===1?3.5:3:was!==week?2:1;
        label=weight===4?y:weight>=3?Number(m)+'月':`${Number(m)}/${Number(d)}`;
      } else {
        const t=now[0], fresh=!before || before[9].day!==now[9].day;
        weight=fresh?5:before[9].phase!==now[9].phase?4:t%7200===0?3.5:t%3600===0?3:t%1800===0?2:t%900===0?1:t%300===0?.5:.2;
        label=fresh?()=>`${Number(now[9].day.slice(5,7))}/${Number(now[9].day.slice(8))}`:()=>et.format(t*1000);
      }
      if (weight && !(many && s.daily && weight<3)) found.push([weight,i,label]);
    }
    found.sort((a,c)=>c[0]-a[0] || a[1]-c[1]);
    const taken=[];
    for (const [weight,i,label] of found) {
      const at=x(i);
      if (at<20 || at>edge-16 || taken.some(o=>Math.abs(o.at-at)<58)) continue;
      taken.push({at,weight,label:typeof label==='function'?label():label});
      if (taken.length>edge/58) break;
    }
    return taken;
  }
  function step(range, room) {
    const rough=range/Math.max(2,room/52), ten=10**Math.floor(Math.log10(rough)), unit=rough/ten;
    return (unit<=1?1:unit<=2?2:unit<=2.5?2.5:unit<=5?5:10)*ten;
  }

  function draw() {
    waiting=0;
    const svg=plot(), d=board?.detail, w=svg.clientWidth, h=svg.clientHeight;
    if (!d || !w || !h || $('detail').hidden) return;
    const data=activeData(d), tools=$('zoom');
    off=mode!=='day' && !!data.points;
    tools.hidden=off;
    if (off) { view=cursor=null; svg.style.cursor=''; $('parts').hidden=true; $('chart').style.setProperty('--extra','0px'); return renderSamples(svg,w,h,d,data); }
    svg.onpointermove=svg.onpointerdown=svg.onpointerleave=null;
    $('legend').textContent='';
    init(svg);
    const s=build(d,data), edge=w-AXIS, base=h-FOOT, extra=PARTS.filter(p=>p.pane && p.id!=='volume' && visible(s,p.id));
    const room=extra.length*PANE, box=$('chart');
    if (box.style.getPropertyValue('--extra')!==room+'px') box.style.setProperty('--extra',room+'px');       // the page grows, prices keep their height
    const foot=base-room, bottom=foot-(visible(s,'volume')?55:8);
    if (!s.bars.length) { svg.innerHTML=''; return; }
    place(s,edge);
    const n=s.bars.length, end=n-view.back, gap=view.gap, x=i=>edge-(end-i-.5)*gap;
    const from=clamp(Math.floor(end-edge/gap),0,n-1), to=clamp(Math.ceil(end),from+1,n);
    if (!s.complete && end-edge/gap<Math.min(20,edge/gap/4)) s.source.load();
    let min=Infinity, max=-Infinity, most=1;
    for (let i=from;i<to;i++) { const b=s.bars[i]; if (b[3]<min) min=b[3]; if (b[2]>max) max=b[2]; if (b[5]>most) most=b[5]; }
    const half=Math.max(.01,(max-min)*.55)*view.stretch, middle=(max+min)/2, low=middle-half, high=middle+half;
    const y=p=>HEAD+(high-p)/(high-low)*(bottom-HEAD);
    const last=s.bars.at(-1), level=y(last[4]), inside=level>=HEAD-4 && level<=bottom+4;
    let body=`<defs><clipPath id="kclip"><rect width="${edge}" height="${h}"/></clipPath><clipPath id="pclip"><rect width="${edge}" height="${bottom+6}"/></clipPath></defs>`, grid='';
    // Names on the price scale, one for each line, pushed apart where lines meet.
    const lines=PARTS.filter(p=>!p.pane && p.id!=='plan' && visible(s,p.id)), marks=[];
    for (const p of lines) {
      const v=values(s,p.id);
      let i=to-1;
      while (i>=from && !valid(v[i])) i--;
      if (i>=from && y(v[i])>=HEAD && y(v[i])<=bottom) marks.push({name:p.name,color:p.color,at:y(v[i]),line:y(v[i])});
    }
    marks.sort((a,c)=>a.at-c.at);
    const taken=inside?[level]:[];
    for (let pass=0;pass<12;pass++) {
      for (let k=1;k<marks.length;k++) { const over=16-(marks[k].at-marks[k-1].at); if (over>0) { marks[k-1].at-=over/2; marks[k].at+=over/2; } }
      for (const m of marks) for (const t of taken) if (Math.abs(m.at-t)<18) m.at=m.line<=t ? t-18 : t+18;
    }
    for (const m of marks) m.at=clamp(m.at,HEAD,bottom);
    const unit=step(high-low,bottom-HEAD), digits=unit<.1?3:2;
    for (let p=Math.ceil(low/unit)*unit;p<high;p+=unit) {
      const at=y(p);
      if (at<HEAD-2 || at>bottom) continue;
      grid+=`M0 ${at.toFixed(1)}H${edge}`;
      if ((!inside || Math.abs(at-level)>=16) && !marks.some(m=>Math.abs(m.at-at)<13)) body+=`<text x="${w-2}" y="${at+4}" fill="var(--soft)" text-anchor="end">${p.toFixed(digits)}</text>`;
    }
    let shade='', borders='';
    if (!s.daily) for (let i=from,a=from;i<=to;i++) {
      if (i<to && i>a && s.bars[i][9]===s.bars[a][9] || i===a) continue;
      const left=x(a)-gap/2, mark=s.bars[a][9];
      if (mark.phase!=='regular' && activePhase!=='regular') shade+=`M${left.toFixed(1)} 0H${(x(i-1)+gap/2).toFixed(1)}V${base}H${left.toFixed(1)}Z`;
      if (a>0 && s.bars[a-1][9].day!==mark.day) borders+=`M${left.toFixed(1)} 0V${base}`;
      a=i;
    }
    for (const o of dates(s,from,to,x,edge)) {
      if (s.daily && o.weight>=3) borders+=`M${o.at.toFixed(1)} 0V${base}`;
      body+=`<text x="${o.at.toFixed(1)}" y="${h-4}" fill="var(${o.weight>=4?'--ink':'--soft'})" text-anchor="middle"${o.weight>=4?' font-weight="600"':''}>${o.label}</text>`;
    }
    const wide=gap<4?Math.max(1,gap*.72):Math.max(2,Math.min(34,Math.round(gap*.7))), line=gap<1.7, bars=visible(s,'volume');
    const paths=[['','',''],['','','']];            // rising and falling: wicks, bodies, volume
    let curve='';
    for (let i=from;i<to;i++) {
      const [,o,hi,lo,c,v]=s.bars[i], at=x(i), left=(at-wide/2).toFixed(2), way=paths[c>=o?0:1];
      if (line) curve+=(curve?'L':'M')+at.toFixed(1)+' '+y(c).toFixed(1);
      else {
        way[0]+=`M${at.toFixed(2)} ${y(hi).toFixed(1)}V${y(lo).toFixed(1)}`;
        way[1]+=`M${left} ${Math.min(y(o),y(c)).toFixed(1)}h${wide.toFixed(2)}v${Math.max(1.15,Math.abs(y(c)-y(o))).toFixed(1)}h-${wide.toFixed(2)}z`;
      }
      if (v && bars) way[2]+=`M${left} ${foot}h${wide.toFixed(2)}v-${(v/most*40).toFixed(1)}h-${wide.toFixed(2)}z`;
    }
    const trace=(v,scale,broken)=>{            // a line through the values, open where they are missing or a session begins
      let path='', on=false;
      for (let i=Math.max(0,from-1);i<Math.min(n,to+1);i++) {
        if (!valid(v[i])) { on=false; continue; }
        if (broken && on && s.bars[i][9]!==s.bars[i-1][9]) on=false;
        path+=(on?'L':'M')+x(i).toFixed(1)+' '+scale(v[i]).toFixed(1);
        on=true;
      }
      return path;
    };
    for (let k=0;k<=extra.length;k++) grid+=k || bars ? `M0 ${(foot-(k?-(k-1)*PANE:46)).toFixed(1)}H${edge}` : '';
    body+=`<path d="${grid}" stroke="var(--line)" fill="none"/><g clip-path="url(#kclip)">`+
      (shade?`<path d="${shade}" fill="var(--soft)" opacity=".08"/>`:'')+(borders?`<path d="${borders}" stroke="var(--line)" fill="none"/>`:'');
    paths.forEach((p,i)=>{
      const color=i?'var(--down)':'var(--up)';
      body+=`<path d="${p[2]}" fill="${color}" opacity=".5"/><g clip-path="url(#pclip)"><path d="${p[0]}" stroke="${color}"/><path d="${p[1]}" fill="${color}"/></g>`;
    });
    if (bars) body+=`<path d="${trace(values(s,'usual'),v=>foot-Math.min(44,v/most*40))}" fill="none" stroke="var(--ink)" stroke-width="1.2" opacity=".7"/>`;
    body+='<g clip-path="url(#pclip)" fill="none" stroke-linejoin="round" stroke-linecap="round">';
    if (line) body+=`<path d="${curve}" stroke="var(--ink)" stroke-width="1.6"/>`;
    for (const p of lines) {
      const v=values(s,p.id);
      body+=`<path d="${trace(v,y,!s.daily && !p.id.startsWith('ema'))}" stroke="var(${p.color})" stroke-width="${p.weight||1.8}"${p.dash?` stroke-dasharray="${p.dash}"`:''}/>`;
      const alone=p.id==='low' || p.id==='high' ? v.findIndex(valid) : -1;        // where the anchor lies
      if (alone>=from && alone<to) body+=`<circle cx="${x(alone)}" cy="${y(v[alone])}" r="4" fill="var(${p.color})" stroke="var(--card)" stroke-width="2"/>`;
    }
    body+='</g></g>';
    if (visible(s,'plan')) for (const [name,price] of levels(s)) {
      const at=y(price);
      if (at<HEAD || at>bottom) continue;
      const long=[...name].reduce((sum,c)=>sum+(c.charCodeAt(0)>255?12:6.8),0)+14;
      body+=`<path d="M0 ${at}H${edge}" stroke="var(--soft)" stroke-width="1.5" stroke-dasharray="6 4"/><rect x="6" y="${at-19}" width="${long}" height="16" rx="3" fill="var(--card)" opacity=".88"/><text x="10" y="${at-7}" fill="var(--ink)" font-weight="600">${name}</text>`;
    }
    for (const m of marks) body+=`<rect x="${edge+1}" y="${m.at-7.5}" width="${AXIS-1}" height="15" rx="3" fill="var(--card)" stroke="var(${m.color})" stroke-width="1.4"/><text x="${edge+AXIS/2}" y="${m.at+4}" text-anchor="middle" fill="var(--ink)" font-size="11">${m.name}</text>`;
    if (inside) {
      const color=last[4]>=last[1]?'var(--up)':'var(--down)';
      body+=`<path d="M0 ${level}H${edge}" stroke="${color}" stroke-dasharray="4 4" opacity=".65"/><rect x="${edge}" y="${level-10}" width="${AXIS}" height="20" rx="4" fill="${color}"/>
        <text x="${edge+AXIS/2-.5}" y="${level+4}" text-anchor="middle" fill="var(--card)" font-weight="bold">${fmt(last[4])}</text>`;
    }
    // One panel with its own scale for each of the others, its name at the top left.
    extra.forEach((p,k)=>{
      const v=drawn(s,p.id,from), top=foot+k*PANE+19, down=foot+(k+1)*PANE-5;
      if (p.id.startsWith('rsi')) {
        const scale=q=>down-(down-top)*q/100, bounds=p.id==='rsi2'?[5,95]:[30,70];
        for (const q of bounds) body+=`<path d="M0 ${scale(q)}H${edge}" stroke="var(--soft)" stroke-width="1" stroke-dasharray="6 4" opacity=".6"/><text x="${w-2}" y="${scale(q)+4}" fill="var(--soft)" text-anchor="end" font-size="11">${q}</text>`;
        body+=`<path clip-path="url(#kclip)" d="${trace(v,scale)}" fill="none" stroke="var(--c-ema50)" stroke-width="1.6"/>`;
      } else {
        let least=0, best=0;
        for (let i=from;i<to;i++) if (valid(v[i])) { if (v[i]<least) least=v[i]; if (v[i]>best) best=v[i]; }
        const span=(best-least)||1, scale=q=>down-(down-top)*(q-least)/span;
        if (p.id==='flow') {
          const two=['',''];
          for (let i=from;i<to;i++) if (v[i]) two[v[i]>0?0:1]+=`M${(x(i)-wide/2).toFixed(2)} ${scale(0).toFixed(1)}h${wide.toFixed(2)}V${scale(v[i]).toFixed(1)}h-${wide.toFixed(2)}z`;
          body+=`<g clip-path="url(#kclip)"><path d="${two[0]}" fill="var(--up)" opacity=".75"/><path d="${two[1]}" fill="var(--down)" opacity=".75"/></g>`;
        } else body+=`<path clip-path="url(#kclip)" d="${trace(v,scale,!s.daily)}" fill="none" stroke="var(--c-ema10)" stroke-width="1.8"/>`;
        body+=`<path d="M0 ${scale(0)}H${edge}" stroke="var(--soft)" opacity=".6"/><text x="${w-2}" y="${scale(0)+4}" fill="var(--soft)" text-anchor="end" font-size="11">0</text>`;
      }
    });
    if (from===0 && x(0)>150 && ['busy','failed'].includes(s.source.state)) body+=`<text x="12" y="${HEAD+12}" fill="var(--soft)">${s.source.state==='busy'?'正在读取更早的 K 线…':'更早的 K 线暂时读不到'}</text>`;
    svg.setAttribute('viewBox',`0 0 ${w} ${h}`);
    svg.setAttribute('aria-label',`${d.symbol} ${sessions[activePhase]}${s.daily?'日线':mode+' 分钟'}走势及成交量，${to-from} 根。滚轮缩放，拖动看以前的`);
    svg.innerHTML=body+'<g id="heads"></g><g id="cross"></g>';
    view.shape={n,end,edge,x,y,low,high,bottom,base,foot,bars,extra,from,to,w,h};
    for (const b of document.querySelectorAll('[data-span]')) b.setAttribute('aria-pressed',view.preset===Number(b.dataset.span));
    tools.querySelector('[data-zoom="reset"]').disabled=!moved();
    cross();
  }
  const moved=()=>!!view && (view.back!==0 || view.stretch!==1 || !!kept[kind()]);

  // The cross follows the pointer, with the price and the date on the scales.
  function cross() {
    const s=series, v=view?.shape, layer=document.getElementById('cross');
    if (!s || !v || !layer) return;
    const i=cursor ? clamp(Math.floor(v.end-(v.edge-cursor[0])/view.gap),v.from,v.to-1) : v.n-1, b=s.bars[i], before=s.bars[i-1];
    const stamp=s.daily ? b[0]+' 周'+'日一二三四五六'[new Date(b[0]).getUTCDay()] : `${b[9].day.slice(5).replace('-','/')} ${et.format(b[0]*1000)}`;
    const open=!s.daily && b[9].live && b[0]+s.width*60>Math.min(s.data.asOf,Date.now()/1000);
    text('readout',`${stamp}${s.daily?'':' 美东'+(b[9].phase==='regular'?'':' '+sessions[b[9].phase])+(open?' · 未收线':'')}　开 ${fmt(b[1])}　高 ${fmt(b[2])}　低 ${fmt(b[3])}　收 ${fmt(b[4])}${
      before?`　${pct(100*(b[4]/before[4]-1))}`:''}　量 ${b[5]?compact(b[5]):'—'}`);
    parts(s,i);
    // The names of the panels, with the value of this bar.
    const heads=[], big=q=>(q>0?'+':q<0?'−':'')+compact(Math.abs(q)), usual=values(s,'usual')[i];
    if (v.bars) heads.push([v.foot-43,'成交量',b[5]?compact(b[5])+(usual?`，平时的 ${(b[5]/usual).toFixed(2)} 倍`:''):'—']);
    v.extra.forEach((p,k)=>{ const q=drawn(s,p.id,v.from)[i]; heads.push([v.foot+k*PANE+13,p.name+(p.id==='flow' || p.id==='sum'?'（估算）':''),!valid(q)?'—':p.id.startsWith('rsi')?q.toFixed(1):big(q)]); });
    document.getElementById('heads').innerHTML=heads.map(([at,name,value])=>`<rect x="2" y="${at-11}" width="${(name.length+value.length*.62)*11+16}" height="15" rx="3" fill="var(--card)" opacity=".82"/><text x="6" y="${at}" font-size="11" fill="var(--soft)"><tspan fill="var(--ink)" font-weight="600">${name}</tspan>  ${value}</text>`).join('');
    if (!cursor) { layer.innerHTML=''; return; }
    const x=v.x(i), over=cursor[1]<=v.bottom+6, y=clamp(cursor[1],HEAD,v.bottom), price=v.high-(y-HEAD)/(v.bottom-HEAD)*(v.high-v.low), wide=s.daily?104:82, left=clamp(x-wide/2,0,v.edge-wide);
    layer.innerHTML=`<path d="M${x} 0V${v.base}${over?`M0 ${y}H${v.edge}`:''}" stroke="var(--soft)" stroke-dasharray="3 3" fill="none"/>
      ${over?`<rect x="${v.edge}" y="${y-10}" width="${AXIS}" height="20" rx="4" fill="var(--ink)"/><text x="${v.edge+AXIS/2-.5}" y="${y+4}" text-anchor="middle" fill="var(--card)">${fmt(price)}</text>`:''}
      <rect x="${left}" y="${v.h-19}" width="${wide}" height="19" rx="4" fill="var(--ink)"/><text x="${left+wide/2}" y="${v.h-5}" text-anchor="middle" fill="var(--card)">${stamp}</text>`;
  }

  // The switches: a sample of the line, its name and its value at the bar under the pointer.
  let built='';
  function parts(s, i) {
    const box=$('parts'), key=[side(),PARTS.map(p=>[fits(p,s),wanted(p)]).join()].join('|');
    box.hidden=false;
    if (built!==key) {
      built=key;
      for (const group of box.querySelectorAll('[data-group]')) group.replaceChildren(...PARTS.filter(p=>!!p.pane===(group.dataset.group==='pane')).map(p=>{
        const b=document.createElement('button'), mark=document.createElement('i'), value=document.createElement('b'), able=fits(p,s);
        b.type='button';
        b.dataset.part=p.id;
        b.title=able ? p.say : p.on[side()]===null ? (s.daily?'只有分钟图有':'只有日线有') : p.id==='plan' ? '这只没有我们的单' : '现在没有数据';
        b.disabled=!able;
        b.setAttribute('aria-pressed',able && wanted(p));
        mark.style.cssText=p.pane ? '' : `border-top:${p.weight||2}px ${p.dash?(p.id==='high'?'dotted':'dashed'):'solid'} var(${p.color})`;
        mark.className=p.pane ? 'bars' : 'line';
        b.append(mark,p.name,value);
        return b;
      }));
    }
    for (const b of box.querySelectorAll('[data-part]')) {
      const p=PARTS.find(q=>q.id===b.dataset.part), v=!p.pane && p.id!=='plan' && b.getAttribute('aria-pressed')==='true' ? values(s,p.id)[i] : null;
      b.lastChild.textContent=valid(v) ? fmt(v) : '';
    }
  }
  function toggle(id) {
    const part=PARTS.find(p=>p.id===id);
    if (!part) return;
    shown[id+side()]=!wanted(part);
    remember('chart-parts',JSON.stringify(shown));
    again();
  }
  function usual() { shown={}; remember('chart-parts','{}'); again(); }

  const again=()=>{ if (!waiting) waiting=requestAnimationFrame(draw); };
  function pan(pixels) {
    if (!view?.shape) return;
    view.back+=pixels/view.gap;
    view.preset=0;
    limit(view.shape.n,view.shape.edge);
    again();
  }
  function zoom(factor, at) {
    if (!view?.shape) return;
    const {n,edge}=view.shape, end=n-view.back, hold=clamp(at ?? edge,0,edge), i=end-(edge-hold)/view.gap;
    view.gap=clamp(view.gap*factor,least(n,edge),MOST);
    view.back=n-(i+(edge-hold)/view.gap);
    if (at===undefined && Math.abs(view.back)<1e-6) view.back=0;
    view.preset=0;
    kept[kind()]=view.gap;
    limit(n,edge);
    again();
  }
  function reset() { delete kept[kind()]; view=null; cursor=null; again(); }

  function init(svg) {
    if (ready) return;
    ready=true;
    svg.tabIndex=0;
    const fingers=new Map();
    let drag=null, pinch=null, timer=0, crossing=false, rolled=0, tapped=0;
    const at=e=>{ const r=svg.getBoundingClientRect(); return [e.clientX-r.left,e.clientY-r.top]; };
    const spread=()=>{ const [a,b]=[...fingers.values()]; return {gap:Math.max(10,Math.hypot(a[0]-b[0],a[1]-b[1])),middle:(a[0]+b[0])/2}; };
    const point=p=>{ cursor=p; cross(); };
    // A page that is being scrolled keeps scrolling when the chart comes under the pointer.
    addEventListener('wheel',e=>{ if (!svg.contains(e.target)) rolled=e.timeStamp; },{passive:true});
    svg.addEventListener('wheel',e=>{
      if (off || !view?.shape) return;
      if (e.timeStamp-rolled<250 && !e.ctrlKey) { rolled=e.timeStamp; return; }
      e.preventDefault();
      const unit=e.deltaMode===1?16:e.deltaMode===2?400:1, dx=e.deltaX*unit, dy=e.deltaY*unit;
      if (e.shiftKey || Math.abs(dx)>Math.abs(dy)) pan(-(Math.abs(dx)>Math.abs(dy)?dx:dy));
      else zoom(Math.exp(-dy*(e.ctrlKey?.01:.0016)),at(e)[0]);
    },{passive:false});
    svg.addEventListener('pointerdown',e=>{
      if (off || !view?.shape || e.button) return;
      const p=at(e);
      try { svg.setPointerCapture(e.pointerId); } catch {}
      fingers.set(e.pointerId,p);
      clearTimeout(timer);
      if (fingers.size===2) { pinch=spread(); drag=null; crossing=false; cursor=null; return; }
      drag={from:p,last:p,moved:false,scale:p[0]>view.shape.edge,touch:e.pointerType!=='mouse'};
      if (drag.touch) timer=setTimeout(()=>{ if (drag && !drag.moved) { crossing=true; point(drag.last); } },320);
    });
    svg.addEventListener('pointermove',e=>{
      if (off || !view?.shape) return;
      const p=at(e);
      if (fingers.has(e.pointerId)) fingers.set(e.pointerId,p);
      if (pinch && fingers.size===2) {
        const now=spread();
        zoom(now.gap/pinch.gap,now.middle);
        pan(now.middle-pinch.middle);
        pinch=now;
        return;
      }
      if (crossing) return point(p);
      if (!drag) { if (e.pointerType==='mouse') point(p[0]>view.shape.edge?null:p); return; }
      if (!drag.moved && Math.hypot(p[0]-drag.from[0],p[1]-drag.from[1])<(drag.touch?7:3)) return;
      if (!drag.moved) { drag.moved=true; clearTimeout(timer); svg.style.cursor=drag.scale?'ns-resize':'grabbing'; }
      if (drag.scale) { view.stretch=clamp(view.stretch*Math.exp((p[1]-drag.last[1])*.006),.3,8); again(); }
      else { if (!drag.touch) cursor=p; pan(p[0]-drag.last[0]); }
      drag.last=p;
    });
    const up=e=>{
      clearTimeout(timer);
      fingers.delete(e.pointerId);
      svg.style.cursor='';
      if (pinch) { if (fingers.size<2) { pinch=null; drag=null; } return; }
      if (drag && drag.touch && !drag.moved && !crossing && e.type==='pointerup') {
        if (e.timeStamp-tapped<320) { tapped=0; reset(); }          // two taps
        else { tapped=e.timeStamp; point(cursor?null:drag.last); }
      }
      if (crossing) crossing=false;         // the cross stays where the finger left it, a tap takes it away
      drag=null;
    };
    svg.addEventListener('pointerup',up);
    svg.addEventListener('pointercancel',up);
    svg.addEventListener('pointerleave',e=>{ if (e.pointerType==='mouse' && !drag) point(null); });
    svg.addEventListener('touchmove',e=>{ if (crossing || pinch || drag?.scale) e.preventDefault(); },{passive:false});
    svg.addEventListener('dblclick',()=>{ if (!off) reset(); });
    svg.addEventListener('keydown',e=>{
      if (off || e.ctrlKey || e.metaKey || e.altKey) return;
      const act={ArrowLeft:()=>pan(60),ArrowRight:()=>pan(-60),'+':()=>zoom(1.25),'=':()=>zoom(1.25),'-':()=>zoom(.8),ArrowUp:()=>zoom(1.25),ArrowDown:()=>zoom(.8),Home:reset,End:reset,Escape:()=>point(null)}[e.key];
      if (act) { e.preventDefault(); act(); }
    });
  }

  function update() { if (!waiting) draw(); }
  return {update,reset,zoom,pan,toggle,usual};
})();

function renderChart() { kchart.update(); }
