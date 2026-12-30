'use strict';

// The price chart: candles that zoom and scroll. Recent bars come with the board, older ones from /api/candles when they come into view.
const kchart = (() => {
  const AXIS=61, HEAD=12, LOWER=79, FOOT=24;            // the price scale, and the room above, for volume and for dates
  const MOST=46, USUAL=6, YEAR=245;     // the widest bar in pixels, where minutes start, and the bars of a full year
  const NAMES=['regular','night','pre','post'];           // PHASES of tools/watch_bars.py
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
    const lines=daily?[['EMA10','e10'],['EMA21','e21'],['EMA50','e50']]:[['VWAP 估算','e10']];
    let bars=[];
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
      if (reading?.low) for (const [anchor,label,color] of [[reading.low,'低锚','e21'],[reading.high,'高锚','e50']]) {
        anchors.push(new Map(anchor.path.map(([t,value])=>[Math.floor(t/(width*60))*width*60,value])));
        lines.push([label,color]);
      }
      for (const b of groupMinutes(data.minutes,width)) bars.push([...b.slice(0,7),anchors[0]?.get(b[0]),anchors[1]?.get(b[0]),mark]);
    }
    return series={key,source,bars,lines,daily,width,data,complete:source.state==='done' || daily && d.daily.length<YEAR};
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
    if (off) { view=cursor=null; svg.style.cursor=''; return renderSamples(svg,w,h,d,data); }
    svg.onpointermove=svg.onpointerdown=svg.onpointerleave=null;
    init(svg);
    const s=build(d,data), edge=w-AXIS, bottom=h-LOWER, base=h-FOOT;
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
    const unit=step(high-low,bottom-HEAD), digits=unit<.1?3:2;
    for (let p=Math.ceil(low/unit)*unit;p<high;p+=unit) {
      const at=y(p);
      if (at<HEAD-2 || at>bottom) continue;
      grid+=`M0 ${at.toFixed(1)}H${edge}`;
      if (!inside || Math.abs(at-level)>=16) body+=`<text x="${w-2}" y="${at+4}" fill="var(--soft)" text-anchor="end">${p.toFixed(digits)}</text>`;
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
    const wide=gap<4?Math.max(1,gap*.72):Math.max(2,Math.min(34,Math.round(gap*.7))), line=gap<1.7;
    const paths=[['','',''],['','','']];            // rising and falling: wicks, bodies, volume
    let curve='';
    for (let i=from;i<to;i++) {
      const [,o,hi,lo,c,v]=s.bars[i], at=x(i), left=(at-wide/2).toFixed(2), side=paths[c>=o?0:1];
      if (line) curve+=(curve?'L':'M')+at.toFixed(1)+' '+y(c).toFixed(1);
      else {
        side[0]+=`M${at.toFixed(2)} ${y(hi).toFixed(1)}V${y(lo).toFixed(1)}`;
        side[1]+=`M${left} ${Math.min(y(o),y(c)).toFixed(1)}h${wide.toFixed(2)}v${Math.max(1.15,Math.abs(y(c)-y(o))).toFixed(1)}h-${wide.toFixed(2)}z`;
      }
      if (v) side[2]+=`M${left} ${base}h${wide.toFixed(2)}v-${(v/most*40).toFixed(1)}h-${wide.toFixed(2)}z`;
    }
    body+=`<path d="${grid}M0 ${bottom+9}H${edge}" stroke="var(--line)" fill="none"/><g clip-path="url(#kclip)">`+
      (shade?`<path d="${shade}" fill="var(--soft)" opacity=".08"/>`:'')+(borders?`<path d="${borders}" stroke="var(--line)" fill="none"/>`:'');
    paths.forEach((p,i)=>{
      const color=i?'var(--down)':'var(--up)';
      body+=`<path d="${p[2]}" fill="${color}" opacity=".5"/><g clip-path="url(#pclip)"><path d="${p[0]}" stroke="${color}"/><path d="${p[1]}" fill="${color}"/></g>`;
    });
    body+='<g clip-path="url(#pclip)" fill="none" stroke="currentColor" stroke-linejoin="round">';
    if (line) body+=`<path class="ink" d="${curve}" stroke-width="1.6"/>`;
    s.lines.forEach(([,color],j)=>{
      let path='', on=false, alone=null;
      for (let i=Math.max(0,from-1);i<Math.min(n,to+1);i++) {
        const v=s.bars[i][6+j];
        if (!valid(v)) { on=false; continue; }
        if (!s.daily && on && s.bars[i][9]!==s.bars[i-1][9]) on=false;
        path+=(on?'L':'M')+x(i).toFixed(1)+' '+y(v).toFixed(1);
        on=true;
        if (!s.daily && j>0 && alone===null) alone=i;       // a new extreme may only fill one bar so far
      }
      body+=`<path class="${color}" d="${path}" stroke-width="1.55"/>`;
      if (alone!==null) body+=`<circle class="${color}" cx="${x(alone)}" cy="${y(s.bars[alone][6+j])}" r="3.2" fill="currentColor"/>`;
    });
    body+='</g></g>';
    if (inside) {
      const color=last[4]>=last[1]?'var(--up)':'var(--down)';
      body+=`<path d="M0 ${level}H${edge}" stroke="${color}" stroke-dasharray="4 4" opacity=".65"/><rect x="${edge}" y="${level-10}" width="${AXIS}" height="20" rx="4" fill="${color}"/>
        <text x="${edge+AXIS/2-.5}" y="${level+4}" text-anchor="middle" fill="var(--card)" font-weight="bold">${fmt(last[4])}</text>`;
    }
    if (from===0 && x(0)>150 && ['busy','failed'].includes(s.source.state)) body+=`<text x="12" y="${HEAD+12}" fill="var(--soft)">${s.source.state==='busy'?'正在读取更早的 K 线…':'更早的 K 线暂时读不到'}</text>`;
    svg.setAttribute('viewBox',`0 0 ${w} ${h}`);
    svg.setAttribute('aria-label',`${d.symbol} ${sessions[activePhase]}${s.daily?'日线':mode+' 分钟'}走势及成交量，${to-from} 根。滚轮缩放，拖动看以前的`);
    svg.innerHTML=body+'<g id="cross"></g>';
    view.shape={n,end,edge,x,y,low,high,bottom,base,from,to,w,h};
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
    $('legend').innerHTML=s.lines.map(([title,color],k)=>`<b class="${color}">${title} ${fmt(b[k+6])}</b>`).join('');
    if (!cursor) { layer.innerHTML=''; return; }
    const x=v.x(i), y=clamp(cursor[1],HEAD,v.bottom), price=v.high-(y-HEAD)/(v.bottom-HEAD)*(v.high-v.low), wide=s.daily?104:82, left=clamp(x-wide/2,0,v.edge-wide);
    layer.innerHTML=`<path d="M${x} 0V${v.base}M0 ${y}H${v.edge}" stroke="var(--soft)" stroke-dasharray="3 3" fill="none"/>
      <rect x="${v.edge}" y="${y-10}" width="${AXIS}" height="20" rx="4" fill="var(--ink)"/><text x="${v.edge+AXIS/2-.5}" y="${y+4}" text-anchor="middle" fill="var(--card)">${fmt(price)}</text>
      <rect x="${left}" y="${v.h-19}" width="${wide}" height="19" rx="4" fill="var(--ink)"/><text x="${left+wide/2}" y="${v.h-5}" text-anchor="middle" fill="var(--card)">${stamp}</text>`;
  }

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
  return {update,reset,zoom,pan};
})();

function renderChart() { kchart.update(); }
