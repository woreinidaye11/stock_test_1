'use strict';

const byId = id => document.getElementById(id);
const label = (id, s) => { byId(id).textContent = s; };
const pct = (n,digits=2) => (n>0?'+':'')+n.toFixed(digits)+'%';
const usd = n => n.toFixed(2);
const band = values => values.map(usd).join(' – ');
// Each date: button, what the prices showed that evening, the news of the day, where it was reported.
const events = {
  '06-18':['硬盘先见顶','WDC 和 STX 创下今年最高价，成交量超过平时两倍，却收在当天最低附近。'],
  '06-23':['高位急跌','DRAM 跌 14.2%，成交量是前 20 日均量的 1.87 倍。MU 和 DRAM 同日收破 10 日 EMA。','韩国大盘当天跌 10%，触发熔断。','https://stocktwits.com/news-articles/markets/equity/mu-sndk-dram-fall-sharply-from-record-highs-korean-market-crashes-10-crash-on-sk-hynix-samsung-pullback/cZKvUsaR79M'],
  '06-25':['财报反弹','MU 盘中创出 1,255 美元新高，但收盘低于当天开盘价。四股全部回到 10 日线上，第一次警报看起来像虚惊。','美光前一天盘后公布了创纪录的业绩。','https://investors.micron.com/news/press-release/2026/Micron-Technology-Inc--Reports-Record-Results-for-the-Third-Quarter-of-Fiscal-2026/default.aspx'],
  '07-01':['二次破位','DRAM 和 MU 再次跌破 10 日 EMA，DRAM 也收在 21 日 EMA 下，四股同时在线下。收盘才能确认，卖出要等次日。'],
  '07-29':['恐慌低点','DRAM 盘中跌到 44.40，MU 收在日内低点附近，四股仍在线下。只有 STX 涨了 2.3%。这时还不能确认底部。','希捷前一天盘后公布业绩。','https://www.nasdaq.com/articles/seagate-technology-q4-earnings-call-highlights-ai-storage-demand'],
  '07-30':['集体反攻','DRAM 涨 16.7%，收在当天最高价。四股全部上涨，但只有 WDC、STX 站回 10 日 EMA。','微软前一晚业绩大好，当天涨 15.5%。三星提醒存储供应会更紧。','https://247wallst.com/investing/2026/07/30/memory-stocks-blast-off-micron-sk-hynix-sandisk-western-digital-and-seagate-all-rally-double-digits/'],
  '08-04':['回到均线','前一天回踩到 47.68，没碰到 44.40。DRAM 和四股重新站上 10 日 EMA。随后仍有反复，第一次站回不能保证趋势持续。'],
  '09-22':['反弹高点','DRAM 盘中 63.82，是反弹的最高价，比 6 月高点低 22%。'],
  '10-02':['板块背离','SMH 收涨约 2.1%，四只存储股全跌，WDC 与 STX 各跌约 10%。此时仅 MU 还站在 10 日线上。','日经报道，东芝要把硬盘产能翻倍。','https://www.investing.com/news/stock-market-news/seagate-and-western-digital-shares-fall-on-toshiba-hdd-expansion-4929584'],
  '10-06':['同步转弱','DRAM 收破 10 日和 21 日 EMA，四股全部在 10 日线下。SMH 同一天还创了反弹新高。'],
  '10-15':['连跌四天','DRAM 四天跌了 13.7%。','长鑫计划年底前推出新一代服务器内存，市场担心供应变多。','https://247wallst.com/investing/2026/10/15/memory-stocks-extend-selloff-on-china-competition-fears-western-digital-slides-5-sandisk-drops-3-micron-slips/'],
  '11-20':['再次大跌','DRAM 跌 13.2%，收在当天最低附近。','TrendForce 前一天调低 NAND 涨价预期，现货价已经跌了两成多。','https://247wallst.com/investing/2026/12/03/is-the-memory-chip-boom-over-nand-prices-just-cracked/'],
  '11-23':['假反弹','DRAM 一天涨 18.6%。两天后又创新低，说明一天大涨不能当作见底。','英伟达宣布黄仁勋重新担任 CEO，芯片股跟着涨。','https://www.webull.com/news/15973691275079680'],
  '11-25':['二次探底','DRAM 盘中跌到 31.92。MU 盘中跌到 548.13，收回到 601.25，但四股仍在 10 日线下。','TrendForce 看淡 2027 年 DRAM 涨幅，又传出新关税。','https://247wallst.com/investing/2026/11/25/micron-falls-7-as-a-weaker-dram-outlook-and-new-tariffs-hit-memory-stocks-sandisk-drops-7-are-micron-and-memory-stocks-now-a-value-play/'],
  '11-30':['修复确认','DRAM 和 MU 同日重新站上 10 日 EMA，四股有三只回到线上。'],
  '12-17':['再度冲高','MU 收在 859.81，四股全在线上。DRAM 最高 44.40，没过 12 月 3 日的 44.90。'],
  '12-18':['业绩好也跌','MU 跌 6.2%，DRAM 跌 5.5%。','美光前一晚收入又创纪录，但预计下季只增长约 7%，上季增长 17%。','https://www.cnbc.com/investingclub/2026/12/17/micron-earnings-q1-2027-stock-reaction.html'],
  '12-28':['最近收盘','四股里只有 WDC 与 STX 同时高于 10、21、50 日 EMA。MU 和 SNDK 全部低于这三条线，存储内部明显分化。','五角大楼把长鑫移出涉军名单，市场担心多一个对手。','https://finance.yahoo.com/markets/stocks/articles/memory-stocks-slide-pentagon-removes-144108446.html']
};

function init({days,series,levels,breadth}) {
  const svg=byId('curve'), range=byId('cursor'), end=days.length-1;
  let ticker='DRAM', at=end, left=0, span=1;
  range.max=end;
  function button(id, title, value, click) {
    const b=document.createElement('button');
    b.textContent=title;
    b.dataset.key=value;
    b.addEventListener('click',click);
    byId(id).append(b);
  }
  function press(id, key) {
    for (const b of byId(id).children) b.setAttribute('aria-pressed',String(b.dataset.key===key));
  }
  function pick(i) {
    at=Math.min(end,Math.max(0,i));
    range.value=at;
    const stamp=days[at], day=stamp.slice(5), [n,avg,mid,v,change]=series[ticker][at];
    label('date',stamp);
    range.setAttribute('aria-valuetext',stamp);
    press('dates',day);
    label('indexMove',pct(n-100));
    label('distance',pct(100*(n/avg-1)));
    label('volume',v===null?'—':v.toFixed(2)+' 倍');
    label('breadth',breadth[at]+' / 4 只');
    const status=change>0?'当日站回':change<0?'当日跌破':n>avg?'高于':'不高于';
    label('diagnosis',ticker+' '+status+' 10 日 EMA'+(mid===null?'。':'，距 21 日 EMA '+pct(100*(n/mid-1))+'。'));
    byId('story').hidden=!events[day];
    const [,shown='',news,link]=events[day]||[];
    label('story',shown+(news?' 消息：'+news+' ':''));
    if (link) {
      const a=document.createElement('a');
      a.href=link;a.target='_blank';a.rel='noreferrer';a.textContent='来源 ↗';
      byId('story').append(a);
    }
    const marker=byId('marker');
    marker.setAttribute('transform','translate('+(left+span*at/end)+' 0)');
    byId('dot').setAttribute('cy',marker.dataset.base-n*marker.dataset.scale);
  }
  function draw() {
    const w=svg.clientWidth,h=svg.clientHeight;
    if (!w || !h) return;
    const ref=ticker==='SMH'?'QQQ':'SMH', seq=series[ticker], other=series[ref];
    label('reference',ref);
    const all=seq.flatMap((r,i)=>[r[0],r[1],other[i][0]]);
    const low=Math.floor(Math.min(...all)/20)*20, high=Math.ceil(Math.max(...all)/20)*20;
    left=32; span=w-45;
    const scale=(h-40)/(high-low), base=h-26+low*scale;
    const x=i=>left+span*i/end, y=n=>base-n*scale;
    const parts=[];
    for (let n=low;n<=high;n+=high-low>140?40:20) {
      parts.push(`<path d="M${left} ${y(n)}H${w-9}" stroke="var(--line)"/><text x="0" y="${y(n)+4}">${n}</text>`);
    }
    for (let i=1;i<=end;i++) {
      if (days[i].slice(5,7)!==days[i-1].slice(5,7)) {
        parts.push(`<text x="${x(i)}" y="${h-4}">${Number(days[i].slice(5,7))}月</text>`);
      }
    }
    for (const [points,j,color,dash] of [[other,0,'soft','4 4'],[seq,1,'ema',''],[seq,0,'blue','']]) {
      const d=points.map((r,i)=>(i?'L':'M')+x(i).toFixed(1)+' '+y(r[j]).toFixed(1)).join('');
      parts.push(`<path d="${d}" fill="none" stroke="var(--${color})" stroke-width="${color==='blue'?2.3:1.5}" stroke-linejoin="round" stroke-dasharray="${dash}"/>`);
    }
    parts.push(`<g id="marker" data-base="${base}" data-scale="${scale}"><path d="M0 6V${h-22}" stroke="var(--soft)" stroke-dasharray="2 3"/><circle id="dot" r="5" fill="var(--blue)" stroke="var(--card)" stroke-width="2"/></g>`);
    svg.innerHTML=parts.join('');
    pick(at);
  }
  function select(k) {
    ticker=k;
    press('tickers',k);
    label('label',k);
    const t=levels[k];
    label('headline',k+' 收盘 '+usd(t.close));
    byId('matrix').replaceChildren(...[['近 5 日低点与高点',band(t.last5)],['12 月低点与高点',band(t.month)],['10 / 21 / 50 日 EMA',t.ema.map(usd).join(' / ')]].map(([a,b])=>{
      const box=document.createElement('div'), name=document.createElement('small'), value=document.createElement('b');
      name.textContent=a;value.textContent=b;box.append(name,value);return box;
    }));
    const [low,high]=t.month, floor=t.sold[1][5];
    label('context','最近收盘在 21 日线（'+usd(t.ema[1])+'）'+(t.close<t.ema[1]?'下方':'上方')+'。收盘站上 '+usd(high)+'（12 月最高）才算转强。跌破 '+usd(low)+'（12 月最低）就当这轮反弹结束，再往下是 '+usd(floor)+'（'+(t.sold[1][4]==='11-25'?'11 月 25 日':'11 月')+'低点）。');
    label('band','按最近 20 天的波动幅度，三个交易日后大约六成机会落在 '+band(t.three)+'，到 1 月底落在 '+band(t.twentyTwo)+'。这只说明会晃多大，不说明往哪边走。');
    const shortDay=x=>x.split('-').map(Number).join('/');
    byId('sold').replaceChildren(...t.sold.map(([a,top,b,out,c,bottom],i)=>{
      const row=document.createElement('tr'), name=document.createElement('td');
      name.textContent=i?'反弹高点':'年中高点';
      row.append(name);
      for (const [price,note] of [[top,shortDay(a)],[out,shortDay(b)+' · '+pct(100*(out/top-1),0)],[bottom,shortDay(c)+' · '+pct(100*(bottom/top-1),0)]]) {
        const cell=document.createElement('td'), small=document.createElement('small');
        cell.textContent=usd(price);
        small.textContent=note;
        cell.append(small);
        row.append(cell);
      }
      return row;
    }));
    draw();
  }
  for (const k of Object.keys(series)) button('tickers',k,k,()=>select(k));
  for (const [day,[name]] of Object.entries(events)) button('dates',day.replace('-','/')+' '+name,day,()=>pick(days.indexOf('2026-'+day)));
  range.addEventListener('input',()=>pick(+range.value));
  function locate(e) { pick(Math.round((e.clientX-svg.getBoundingClientRect().left-left)*end/span)); }
  svg.addEventListener('pointerdown',locate);
  svg.addEventListener('pointermove',e=>{if(e.buttons) locate(e);});
  byId('content').hidden=false;
  byId('loading').hidden=true;
  select(ticker);
  new ResizeObserver(draw).observe(svg);
}
fetch('storage-cycle.json').then(r=>{if(!r.ok) throw Error();return r.json();}).then(init).catch(()=>{
  byId('content').hidden=true;
  byId('loading').hidden=false;
  label('loading','无法读取快照，请从看板重新打开此页。');
});
