'use strict';

(() => {
  const select = $('auditDay');
  let report, loading=false;
  const states = {waiting:'触发待核查',hit:'已触价',done:'模型已结算',missed:'限价未成交',expired:'未成交或到期',
    stopped:'模型止损',target:'模型止盈',time:'模型到期',closed:'收盘退出',invalid:'提前失效',missing:'行情不全',
    filled:'模型触价',buy:'开盘计划',sell:'退出计划',observe:'仅观察',hold:'持有日',unknown:'缺行情',
    next:'候选',both:'触及两侧',review:'历史重建',skipped:'跳过'};
  const time = t=>valid(t)?et.format(t*1000):'—';
  const percent = r=>valid(r)?pct(100*r):'—';
  const el = (tag, value='',cls='')=>{
    const node=document.createElement(tag);
    node.textContent=value;
    node.className=cls;
    return node;
  };
  function stat(label, value, cls='') {
    const box=el('div');
    box.append(el('small',label),el('b',value,cls));
    return box;
  }
  function checkpoint(name, f) {
    if (!f) return '';
    const prefix=name+' '+time(f.end)+'  ';
    if (f.missing) return prefix+'5 分钟数据有缺口，无法判断';
    return prefix+'收 '+fmt(f.price)+'  /  VWAP '+fmt(f.vwap)+(valid(f.ratio)?'  /  量比 '+fmt(f.ratio)+'×':'')+
      ' · '+(f.why.join('、') || '量价与 15 分钟结构同向');
  }
  function card(r) {
    const p=r.path||{}, d=r.daily, node=el('article','','auditRow');
    const name=el('div','','auditName'), values=el('div','','auditValues');
    const attempted=r.hit || r.decision || p.cross;
    const status=r.late?'补录 · 仅复盘':states[r.state] || '未结算';
    name.append(el('b',r.symbol),el('span',r.label+' · '+(r.side==='long'?'多':'空')),
      el('span',status,'pill'+(r.late||r.state==='stopped'?' warn':'')));
    const pending=r.sale && r.hit && !valid(r.net);
    const ref=r.ref ?? p.openingRef;
    values.append(stat(r.decision?'信号 · '+time(r.decision):r.hit?'触价 · '+time(r.hit):'参考价',fmt(ref)),
      stat('收盘',fmt(p.close)),stat('持至收盘',percent(p.toClose),direction(p.toClose)),
      stat('最大浮亏',percent(p.mae),direction(p.mae)),stat('最大浮盈',percent(p.mfe),direction(p.mfe)),
      stat(r.late?'补录结果':'模型净收益',pending?'待下次开盘':percent(r.net),direction(r.net)));
    node.append(name,values);
    const lines=el('div','','auditLines');
    const line=(str,cls='')=>{if(str) lines.append(el('p',str,cls));};
    if (d?.prior) {
      const caution=(r.warnings||[]).filter(s=>!s.includes('延迟') && !s.includes('多周期') && !s.includes('VWAP'));
      const detail=d.hot?'21 日 '+percent(d.gain)+' · 距 EMA21 '+percent(d.stretch):
        '距 20 日高点 '+percent(d.draw)+' · RSI14 '+d.rsi;
      line((r.riskTiming==='prior'?'事前日线  ':'前一日日线（事后补算）  ')+
        (caution.join(' · ')||'日线未触发警示')+'  /  '+detail,caution.length?'auditWarn':'');
    } else line('信号前  前一场日线不足，不能排除风险','auditWarn');
    if (r.late) line('原始时间 '+time(r.hit)+'，记录时间 '+time(r.detected || r.seen)+'，延迟、补录或静音时段不计入胜负。','auditWarn');
    if (r.window) line('信号 '+time(r.decision)+' · 回踩窗口 '+time(r.window)+'–'+time(r.until)+' · 止损 '+fmt(r.stop)+' · 目标 '+fmt(r.target));
    if (r.at && r.sold) line('模型退出  '+time(r.at)+'  /  '+fmt(r.sold)+' · '+status);
    if (r.sale && r.hit) line('次日开盘  '+r.sale+' · '+(valid(r.sold)?'模型退出 '+fmt(r.sold):'等待开盘成交参考价'));
    const ex=p.exitStudy, cmp=r.exitComparison||{};
    if (ex?.error) line('v46 暂不比较 · '+ex.error,'auditWarn');
    else if (ex) {
      const actions=ex.events.map(e=>time(e.at)+' '+e.reason+' '+fmt(e.price)+(e.part<1?'（一半）':''));
      if (ex.left) actions.push(ex.fail?'已失效，待下一场开盘':r.sale?'余量按原次日开盘价':'余量待跟踪');
      line('v46 '+ex.label+' · 初始保护 '+fmt(ex.initial)+'（'+ex.reason+'） · '+actions.join(' · '),'auditExit');
      if (valid(cmp.gross) || valid(cmp.baseGross)) line('相同入场 · 未扣费用　原退出 '+percent(cmp.baseGross)+
        '　v46 '+percent(cmp.gross)+(valid(cmp.gross)&&valid(cmp.baseGross)?
          '　差 '+signed(100*(cmp.gross-cmp.baseGross))+' 个百分点':'　尚未全部结算'));
      if (r.source==='breakout'||r.source==='hot') line('只对照入场日，触价所在的 5 分钟线跳过，未计算之后几天的移动止损。');
    }
    const trial=p.hybrid;
    if (trial) {
      if (trial.error||trial.gaps) line('v47 · '+(trial.error||'5 分钟行情不完整，不计结果'),'auditWarn');
      else {
        const events=trial.events.map(t=>time(t.at)+' '+t.reason+' '+fmt(t.price));
        if (trial.left) events.push(trial.pending||'余量按原退出');
        line('v47 混合 · ATR '+fmt(trial.atr)+' · '+events.join(' · ')+
          (valid(r.hybridGross)?' · 毛收益 '+percent(r.hybridGross):' · 等待下一场开盘'),'auditExit');
      }
    }
    if (r.decision && p.before) line(checkpoint('信号收线',p.before));
    if (p.first) line(checkpoint('首次复查',p.first));
    if (r.late && valid(p.nextPrice)) line('补录后 '+time(p.nextMinute)+' 开盘 '+fmt(p.nextPrice)+'，至收盘 '+percent(p.afterNotice)+'。');
    if (p.failed) line('收盘后回看  '+time(p.failed.end)+' 首次同时'+(r.side==='long'?'跌破':'收回')+
      '参考位和 VWAP，收 '+fmt(p.failed.price)+'。'+(r.failure?'':'未核实当时是否已提示。'),'auditWarn');
    if (r.failure) line('盘中记录  '+time(r.failure.end)+' 收线失效，本机于 '+etSeconds.format(r.failure.observed*1000)+' 记录。','auditWarn');
    if (!attempted && r.level) line('原始触发位 '+fmt(r.level)+'，未核实触价，不计盈亏。');
    if (r.source==='screen' && p.cross) line('按分钟行情重建触价  '+time(p.cross)+'，未核实实际成交。');
    node.append(lines);
    const more=el('details');
    more.append(el('summary','时间、数据覆盖和原规则'));
    const note = str=>{if(str) more.append(el('p',str));};
    if (r.detected) note('信号记录于美东 '+etSeconds.format(r.detected*1000)+'。');
    if (d?.prior) note(d.prior+' 前收 '+fmt(d.prev)+' · EMA10 / 21  '+fmt(d.fast)+' / '+fmt(d.slow)+
      ' · RSI14 '+d.rsi+' · 21 日 '+percent(d.gain)+' · 距 20 日高点 '+percent(d.draw));
    if (!r.decision) note(checkpoint('触价前最后收线',p.before));
    if (valid(p.nextPrice)) note('按记录后的下一分钟 '+time(p.nextMinute)+' 开盘 '+fmt(p.nextPrice)+' 算，至收盘 '+percent(p.afterNotice)+'。');
    if (r.confirmation) {
      const c=r.confirmation;
      note('多周期对照 '+time(c.end)+' · '+[states[c.state],c.notice,...(c.why||[])].filter(Boolean).join(' · '));
    }
    note(p.total?'Yahoo 常规盘 1 分钟 '+p.coverage+' / '+p.total+' 根 · 5 分钟缺 '+p.gaps+' 根。缺口可能低估浮亏或浮盈。':'缺少收盘行情，稍后重试。');
    note('按记录的参考价重建走势。盘中止损、隔夜跳空和费用会令模型结果不同。');
    node.append(more);
    return node;
  }
  function draw() {
    const s=report.sessions.find(x=>x.day===select.value);
    if (!s) return;
    const rows=s.rows, late=rows.filter(r=>r.late).length;
    const complete=rows.filter(r=>valid(r.net) && !r.late && !r.experimental);
    const pending=rows.filter(r=>!r.late && r.sale && r.hit && !valid(r.net)).length;
    const scores=complete.length ? complete.filter(r=>r.net>0).length+' 胜 / '+complete.filter(r=>r.net<0).length+' 负'+
      (complete.some(r=>r.net===0)?' / '+complete.filter(r=>r.net===0).length+' 平':''):'尚无结算';
    $('auditSummary').replaceChildren(stat('记录范围',new Set(rows.map(r=>r.symbol)).size+' 只 · '+rows.length+' 条'),
      stat('已结算模型',scores),stat('隔夜待结算',String(pending)),stat('补录排除',String(late)));
    const note=[report.warning,report.settled!==report.sessions[0].day?'最新一场尚未完成':'',
      s.gap>180?'本机复盘服务未覆盖全场，已从保存的策略记录补查':'',
      s.missing?s.missing+' 条行情不全，波动仅供参考':'',
      rows.some(r=>r.experimental)?'反弹研究独立观察，不计入胜负':'',
      rows.length?'美东时间 · 各策略分开统计，含观察和研究记录 · 实际盈亏以券商为准':'未查到该日保存的信号'].filter(Boolean);
    text('auditStatus',note.join('。'));
    $('auditRows').replaceChildren(...rows.map(card));
  }
  async function sync() {
    if (offline) {if (report) report.offline=true;text('auditStatus','连接中断，等待更新');return;}
    if (loading || !valid(board?.auditAt)) return;
    if (report?.updated===board.auditAt && !report?.offline) return;
    loading=true;
    try {
      const res=await fetch('/api/daily-review',{cache:'no-store',signal:AbortSignal.timeout(10000)});
      if (!res.ok) throw Error();
      const latest=await res.json();
      const selected=select.value===report?.sessions?.[0]?.day?'':select.value;
      const before=report?.sessions?.find(s=>s.day===select.value);
      const warning=report?.warning;
      const wasOffline=report?.offline;
      report=latest;
      window.KantuLab?.audit(latest);
      const days=latest.sessions||[];
      select.hidden=!days.length;
      select.replaceChildren(...days.map(s=>new Option('美东 '+s.day,s.day)));
      if (days.some(s=>s.day===selected)) select.value=selected;
      if (days.length && !wasOffline && warning===latest.warning && before &&
          JSON.stringify(before)===JSON.stringify(days.find(s=>s.day===select.value))) return;
      if (days.length) draw();
      else text('auditStatus',latest.warning || '等待常规盘收盘');
    } catch {text('auditStatus','复盘更新失败，等待重试');}
    finally {loading=false;}
  }
  select.onchange=draw;
  for(const name of ['boardrender','watchchange']) document.addEventListener(name,sync);
  if(board) sync();
})();
