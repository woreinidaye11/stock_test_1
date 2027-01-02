'use strict';

(() => {
  const panel = $('marketNews');
  const topics = {
    policy: ['芯片政策', '核对限制适用的产品、客户和生效日。观察半导体与纳指的差距是否扩大。'],
    legal: ['监管与诉讼', '先区分被调查的公司和供应商，核对指控、裁决与实际订单影响。'],
    earnings: ['芯片业绩', '对照公司指引和市场预期，观察同行是否同向变化。'],
    chips: ['半导体', '比较龙头股和板块的表现，区分个股消息和行业变化。'],
    conflict: ['地缘风险', '留意事态升级或缓和，以及大盘和半导体是否同步波动。'],
    rates: ['利率与经济', '区分政策表态和正式决议，留意纳指与芯片股是否同向。'],
    market: ['大盘与能源', '结合 QQQ 观察市场整体变化，关注油价和风险偏好。']
  };
  const date = new Intl.DateTimeFormat('zh-CN',{timeZone:ny,month:'2-digit',day:'2-digit',
    hour:'2-digit', minute:'2-digit',hourCycle:'h23'});
  const stamp = t => date.format(t*1000);
  const clock = t => etSeconds.format(t*1000);
  const el = (tag, content, cls='') => {
    const item = document.createElement(tag);
    item.textContent = content;
    item.className = cls;
    return item;
  };

  function marketView({phase, prices, items, working, last, now}) {
    const key = prices.SOXX ? 'SOXX' : 'SMH', sector = prices[key], q = prices.QQQ;
    const readings = Object.entries(prices).map(([k,v])=>k+' '+pct(v.change)+'（'+clock(v.asOf)+'）');
    if (phase==='closed') return '看板股票行情处于休市时段。周末永续合约仅供观察，不参与交易信号。';
    let comparison = '';
    if (sector && q && Math.abs(sector.asOf-q.asOf)<=60) {
      const gap = sector.change-q.change;
      comparison = Math.abs(gap)<0.005 ? key+' 与 QQQ 涨跌相近。' :
        key+' 比 QQQ '+(gap>0?'强 ':'弱 ')+fmt(Math.abs(gap))+' 个百分点。';
      if (working && now-last<=420) {
        const sectorNews = items.some(i=>['policy','legal','earnings','chips'].includes(i.topic));
        const broadNews = items.some(i=>['conflict','market','rates'].includes(i.topic));
        if (sectorNews && gap<0 && sector.change<0)
          comparison += '半导体跌得更重，可优先核实芯片相关报道。';
        if (broadNews && sector.change<0 && q.change<0)
          comparison += '纳指也下跌，需同时考虑大盘风险。';
      }
    } else comparison = '板块与 QQQ 缺少同步报价，暂不比较。';
    if (phase==='night' && (!prices.SOXL || !prices.SOXS))
      comparison += '未列出的杠杆 ETF 暂无近期实价。';
    return (readings.length ? sessions[phase]+' · '+readings.join(' / ')+'。' : '')+comparison;
  }

  function strategy(info) {
    const out = [], {chips} = info;
    const names = chips.signals.map(s=>s.symbol+(s.side==='long'?' 偏多':' 偏空'));
    if (names.length)
      out.push(info.closeDay.slice(5)+' 日线 · '+names.join('、')+(chips.focus?'，对应观察 '+chips.focus:'，方向冲突')+'。');
    const open = info.phase==='regular' ? '今天开盘' : '下一个开盘';
    const actions = {wait:'等', buy:open+'买', hold:'拿着', sell:open+'卖'};
    for (const r of info.bounce || []) {
      const level = r.action==='wait' && valid(r.buyAt) ? '，'+r.index+' 收盘到 '+fmt(r.buyAt)+' 才买' : '';
      out.push(r.day.slice(5)+' 收盘 · 急跌反弹 '+r.fund+' '+actions[r.action]+level+'。');
    }
    if (!out.length) out.push('暂未取得已确认的半导体方向或反弹信号。');
    return out.join(' ')+' 新闻和盘中价格不改写收盘信号。';
  }

  function reaction(item, info) {
    const readings = [];
    for (const [k, start] of Object.entries(item.atFirst)) {
      const current = info.prices[k];
      const comparable = item.day===info.day && item.phase===info.phase && current?.asOf>item.seen;
      readings.push(k+' '+fmt(start.price)+'（'+clock(start.asOf)+'）'+
        (comparable ? '至今 '+pct(100*(current.price/start.price-1)) : ''));
    }
    return readings.length ? '首次记录时 · '+readings.join(' / ') : '首次记录时缺少近期报价，未回填。';
  }

  function render(info) {
    window.KantuLab?.news(info);
    const {items, checked, working, total, now, last} = info;
    const stale = !last || now-last>420 || !working;
    const status = !checked ? '首次抓取中' : stale ? '更新失败 · 仅供回看' :
      (working<total ? '部分来源延迟 · ' : '美东 ')+clock(last);
    text('newsStatus',status);
    $('newsStatus').className='pill'+(stale || working<total?' warn':'');
    const labels = [...new Set(items.map(i=>topics[i.topic][0]))];
    text('newsTopics',labels.length ? labels.slice(0,3).join(' · ')+(labels.length>3?' 等 '+labels.length+' 类':'') :
      !checked ? '' : stale ? '暂无可用报道' : '近 48 小时未匹配到相关报道');
    text('newsPrices', marketView(info));
    text('newsRule', strategy(info));
    const articles = items.map(item=>{
      const [label, note] = topics[item.topic];
      const article = el('article',''), meta = el('div','','hint');
      meta.append(el('strong',label+(item.region?' · '+item.region:'')),item.source+' · 报道 '+stamp(item.published)+' · 首见 '+stamp(item.seen));
      const link = el('a',item.title);
      link.href = item.link;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      article.append(meta,link,el('p',note),el('p',reaction(item,info),'hint'));
      return article;
    });
    const focused = $('newsItems').contains(document.activeElement) && document.activeElement.href;
    $('newsItems').replaceChildren(...articles);
    if (focused) articles.find(a=>a.querySelector('a').href===focused)?.querySelector('a').focus({preventScroll:true});
  }

  let timer, request;
  async function refresh() {
    clearTimeout(timer);
    request?.abort();
    if (document.hidden) return;
    const current = request = new AbortController();
    const timeout = setTimeout(()=>current.abort(),6000);
    let delay = panel.open ? 20000 : 60000;
    try {
      const response = await fetch('api/news',{cache:'no-store',signal:current.signal});
      if (!response.ok) throw Error();
      const info = await response.json();
      if (request!==current) return;
      render(info);
      if (!info.checked) delay = 4000;
    } catch {
      if (request!==current) return;
      window.KantuLab?.news(null);
      text('newsStatus','暂时无法更新');
      $('newsStatus').className='pill warn';
      text('newsTopics','');
      text('newsPrices','本机连接中断，稍后自动重试。');
      text('newsRule','');
      $('newsItems').replaceChildren();
      delay = 12000;
    } finally {
      clearTimeout(timeout);
      if (current===request && !document.hidden) timer=setTimeout(refresh,delay);
    }
  }
  panel.addEventListener('toggle',refresh);
  document.addEventListener('visibilitychange',refresh);
  refresh();
})();
