// The server runs the schedule. Viewing a report must never start a model call.
(() => {
  const el = name => document.getElementById('claude' + name);
  const select = el('History'), detail = el('Detail'), body = el('Text');
  const zone = new Intl.DateTimeFormat('zh-CN', {
    timeZone:'Australia/Adelaide', month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit', hourCycle:'h23'
  });
  const at = t => zone.format(t * 1000);
  const title = r => r.day + ' · ' + r.title + ' · ' + at(r.slot);
  const saved = new URL(location.href).searchParams.get('report');
  let chosen = /^\d{10}$/.test(saved) ? saved : '0';
  let request = 0, shown = '', historyKey = '';

  // Never render HTML, embedded images or other active content from a model.
  let current;
  function showBody() {
    const en = KantuLang.en;
    const translated = en && current?.textEn;
    body.lang = translated ? 'en' : 'zh-CN';
    renderText(current?.status === 'ok' ? translated || current.text : '');
    const noteText = en ? current?.reviewNoteEn : current?.reviewNote;
    if (noteText) {
      const note = document.createElement('p');
      note.className = 'cashCall';
      note.textContent = noteText;
      body.prepend(note);
    }
    if (en && current?.status === 'ok' && !translated) {
      const note = document.createElement('p');
      note.lang = 'en';
      note.className = 'hint';
      note.textContent = 'English unavailable for this report. Showing the original Chinese.';
      body.prepend(note);
    }
  }
  document.addEventListener('kantulanguage', showBody);

  function renderText(text) {
    body.replaceChildren();
    const parts = text.split(/(https:\/\/[a-z0-9][a-z0-9.\-]+\/[^\s<>\[\]()"'，。、；：！？”）】]*|^(?:#{1,3} |[一二三四五六七八九十]、).{1,60}$|\*\*[^*\n]+\*\*)/igm);
    for (const [index, part] of parts.entries()) {
      if (index % 2 === 0) {
        body.append(part);
      } else if (/^https:\/\//i.test(part)) {
        const link = document.createElement('a');
        link.href = part;
        link.textContent = part;
        link.rel = 'noopener noreferrer';
        link.target = '_blank';
        body.append(link);
      } else {
        const label = document.createElement('strong');
        label.textContent = part.replace(/^#{1,3} |\*\*/g, '');
        body.append(label);
      }
    }
  }

  async function load() {
    const serial = ++request, slot = chosen;
    try {
      const res = await fetch('/api/claude-reports?slot=' + slot, {cache:'no-store'});
      if (!res.ok) throw Error();
      const {enabled, history, report, upcoming, missed, hourly} = await res.json();
      if (request !== serial) return;
      const key = JSON.stringify(history);
      if (key !== historyKey) {
        select.replaceChildren(new Option('最新报告', '0'),
          ...history.map(r => new Option(title(r) + (r.status === 'failed' ? ' · 失败' : ''), r.slot)));
        select.value = slot;
        if (!select.value) select.value = chosen = '0';
        historyKey = key;
      }
      select.disabled = history.length === 0;
      const next = upcoming[0];
      el('Next').textContent = !enabled ? '本机未启用 Claude 定时分析' :
        (next ? '下次 ' + at(next.slot) + ' · ' + next.title : '等待下一场') +
        '　时间按阿德莱德显示 · 日期按美东交易日归档';
      const notes = [];
      const status = {muted:'静音',pending:'等待手机推送',failed:'通知失败',suppressed:'Claude 已抑制通知',
        requested:'Claude 已提交手机推送',unverified:'手机推送未确认'};
      const label = hourly?.enabled ? hourly.overnight ? '开盘及每小时手机提醒已开 · 包括凌晨' : '开盘及每小时手机提醒已开 · 凌晨静音' : '每小时手机提醒未开';
      el('Hourly').textContent = label + (hourly?.last?.label ? ' · '+hourly.last.label+' · '+(status[hourly.last.state]||status.unverified) : '');
      if (slot !== '0' && !report) notes.push('该记录不在最近 80 份报告中。');
      if (missed.length) notes.push('未运行 ' + missed.map(r => at(r.slot)).join('、'));
      if (report?.status === 'failed') notes.push(title(report) + '　' + report.text);
      if (report?.missingInputs?.length) notes.push(report.missingInputs.join(' · '));
      if (report?.status === 'running') notes.push(title(report) + '　' + report.text);
      el('Warning').hidden = !notes.length;
      el('Warning').textContent = notes.join('　');
      detail.hidden = report?.status !== 'ok';
      const stamp = report?.finished || 0;
      if (shown !== stamp) {
        shown = stamp;
        el('Summary').textContent = detail.hidden ? '' : title(report) + (report.catchUp ? ' 计划 · ' + at(report.started) + ' 补做 · ' : ' 采集 · ') + at(stamp) + ' 生成';
        current = report;
        showBody();
      }
    } catch {
      if (serial === request) el('Next').textContent = '无法读取 Claude 简报，当前显示的报告可能已过期。';
    }
  }

  select.onchange = () => {
    chosen = select.value;
    const url = new URL(location.href);
    if (chosen === '0') url.searchParams.delete('report');
    else url.searchParams.set('report', chosen);
    url.hash = 'claude';
    history.replaceState(null, '', url);
    detail.open = true;
    load();
  };
  const open = () => { if (location.hash === '#claude') detail.open = true; };
  open();
  addEventListener('hashchange', open);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) load(); });
  setInterval(() => { if (!document.hidden) load(); }, 30000);
  load();
})();
