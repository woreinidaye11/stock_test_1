/* 看图五步，在 Claude 外面用的时候，这个文件顶替 Claude 做三件事：

   1. 记录：你做的题、画的线、写的理由，存在这台设备的浏览器里（IndexedDB）。
   2. 点评：没有 key，就把问题复制到 ChatGPT，再把回答贴回来；有 key，就直接问 GPT（或者 Claude）。
   3. 设置：页面里“接上 GPT”那一段。

   key 只存在浏览器里。不要把 key 写进这个文件，也不要传到 GitHub。 */
(() => {
  const $ = q => document.querySelector(q);
  const esc = s => String(s).replace(/[&<>"']/g, c => '&#' + c.charCodeAt(0) + ';');
  const store = {
    get(k) { try { return JSON.parse(localStorage.getItem(k)); } catch { return null; } },
    set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); return true; } catch { return false; } },
  };

  /* ---------- 用谁来点评 ---------- */
  const SET = 'kantu-ai';
  let C = store.get(SET) || {};                       // { kind: 'gpt' | 'claude', key, model, list }
  const name = () => (C.key && C.kind === 'claude' ? 'Claude' : 'GPT');
  // 拿不到型号清单时用这几个。清单能拿到，就用拿到的
  const KNOWN = {
    gpt: ['gpt-6.2-sol', 'gpt-6.3-astra', 'gpt-6.1-terra', 'gpt-6-luna'],
    claude: ['claude-sonnet-5-6', 'claude-opus-5-6', 'claude-haiku-5-5', 'claude-fable-5-2'],
  };

  let last = '';                                      // 对方最后一次报错说了什么
  const saved = '理由已经存好了。', panel = '下面“接上 GPT”那一段';
  const ERR = {
    get hand() { return '对错上面已经写了。想让 GPT 一句一句看你写的理由，点下面的按钮。'; },
    get none() { return '点评没接上，刷新页面再试一次。' + saved; },
    get cancel() { return '这次没问。想问的时候再点一次。' + saved; },
    get bad_key() { return `这个 key 不对，或者已经删了。到${panel}重新贴一次。` + saved; },
    get no_money() { return 'key 里没有余额了，或者到了你设的上限。充值以后再点一次。' + saved; },
    get no_model() { return `你的 key 用不了 ${esc(C.model || '这个模型')}，到${panel}换一个。` + saved; },
    get no_access() { return `这个 key 没有权限问 ${name()}，到建 key 的地方把权限打开。` + saved; },
    get rate_limited() { return `${name()} 现在太忙，过一会儿再点一次。` + saved; },
    get offline() { return '现在没有网，连上以后再点一次。' + saved; },
    get blocked() { return `连不上 ${name()}，可能是网络或者浏览器插件拦住了。一直不行，就到${panel}把 key 删掉，改成复制去 ChatGPT。` + saved; },
    get x() { return '这次没看成，再点一次。' + (last ? `对方说：${esc(last.slice(0, 160))} ` : '') + saved; },
  };
  const bad = (code, more = '') => { last = more; return Object.assign(new Error(code), { code }); };

  /* 对方报的错，换成上面的说法 */
  async function why(r) {
    let e = {};
    try { e = (await r.json()).error || {}; } catch {}
    const m = [e.code, e.type, e.message].filter(Boolean).join(' '), s = r.status;
    return bad(s === 401 ? 'bad_key'
      : /insufficient_quota|billing|credit balance/i.test(m) ? 'no_money'
      : s === 404 || /model_not_found/.test(m) ? 'no_model'
      : s === 403 ? 'no_access'
      : s === 429 || s >= 500 ? 'rate_limited'
      : s === 400 && /image/i.test(m) ? 'image_rejected' : 'x', e.message || '');
  }

  /* 发一次请求，把边写边传回来的内容一条一条交给 each */
  async function stream(url, headers, body, each) {
    const stop = new AbortController();
    let clock, slow = false;
    const alive = () => { clearTimeout(clock); clock = setTimeout(() => { slow = true; stop.abort(); }, 120000); };
    alive();
    try {
      let r;
      try { r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json', ...headers }, body: JSON.stringify(body), signal: stop.signal }); }
      catch { throw bad(navigator.onLine === false ? 'offline' : slow ? 'rate_limited' : 'blocked'); }
      if (!r.ok) throw await why(r);
      const read = r.body.getReader(), text = new TextDecoder();
      let buf = '';
      const take = part => {
        const d = part.split(/\r?\n/).filter(x => x.startsWith('data:')).map(x => x.slice(5).trim()).join('\n');
        if (!d || d === '[DONE]') return;
        let j;
        try { j = JSON.parse(d); } catch { return; }
        each(j);
      };
      for (;;) {
        let got;
        try { got = await read.read(); } catch { throw bad(slow ? 'rate_limited' : navigator.onLine === false ? 'offline' : 'blocked'); }
        alive();
        buf += text.decode(got.value || new Uint8Array(), { stream: !got.done });
        const parts = buf.split(/\r?\n\r?\n/);
        buf = got.done ? '' : parts.pop();
        parts.forEach(take);
        if (got.done) return;
      }
    } finally { clearTimeout(clock); }
  }

  const dataUrl = blob => new Promise((ok, no) => { const f = new FileReader(); f.onload = () => ok(f.result); f.onerror = () => no(bad('image_rejected')); f.readAsDataURL(blob); });
  // 这一句是给 Claude 的：Claude 是 Anthropic 做的，所以不评价 Anthropic 自己的股票
  const ANT = '图要是 ANT，它是 Anthropic 的股票，你是 Anthropic 做的，只说画得准不准，别的都不评价，并说明原因。';

  async function askGPT(T, images, onText) {
    const pics = await Promise.all(images.map(dataUrl)), head = { Authorization: 'Bearer ' + C.key };
    let text = '';
    const add = x => { if (x) { text += x; onText?.({ text }); } };
    T = T.replace(ANT, '');
    try {
      await stream('https://api.openai.com/v1/responses', head, {
        model: C.model, stream: true, store: false,
        input: [{ role: 'user', content: [{ type: 'input_text', text: T }, ...pics.map(u => ({ type: 'input_image', image_url: u }))] }],
      }, j => {
        if (j.type === 'response.output_text.delta' || j.type === 'response.refusal.delta') add(j.delta);
        else if ((j.type === 'response.completed' || j.type === 'response.incomplete') && !text) add((j.response?.output || []).flatMap(o => o.content || []).map(c => c.text || '').join(''));
        else if (j.type === 'response.failed') throw bad(/rate|overload|server/.test(j.response?.error?.code || '') ? 'rate_limited' : 'x', j.response?.error?.message || '');
        else if (j.type === 'error') throw bad('x', j.message || j.error?.message || '');
      });
    } catch (e) {
      if (e.code !== 'blocked' || text) throw Object.assign(e, { text });
      // 有的网络只放行旧一点的地址，再试一次
      await stream('https://api.openai.com/v1/chat/completions', head, {
        model: C.model, stream: true,
        messages: [{ role: 'user', content: [{ type: 'text', text: T }, ...pics.map(u => ({ type: 'image_url', image_url: { url: u } }))] }],
      }, j => { if (j.error) throw bad('x', j.error.message || ''); add(j.choices?.[0]?.delta?.content); });
    }
    if (!text.trim()) throw bad('x');
    return { text };
  }

  const claudeHead = () => ({ 'x-api-key': C.key, 'anthropic-version': '2023-06-01', 'anthropic-dangerous-direct-browser-access': 'true' });
  async function askClaude(T, images, onText) {
    const pics = await Promise.all(images.map(dataUrl));
    let text = '';
    try {
      await stream('https://api.anthropic.com/v1/messages', claudeHead(), {
        model: C.model, max_tokens: 16000, stream: true,
        messages: [{ role: 'user', content: [...pics.map(u => ({ type: 'image', source: { type: 'base64', media_type: u.slice(5, u.indexOf(';')), data: u.slice(u.indexOf(',') + 1) } })), { type: 'text', text: T }] }],
      }, j => {
        if (j.type === 'content_block_delta' && j.delta?.type === 'text_delta') { text += j.delta.text; onText?.({ text }); }
        else if (j.type === 'error') throw bad(/overloaded|rate/.test(j.error?.type || '') ? 'rate_limited' : 'x', j.error?.message || '');
      });
    } catch (e) { throw Object.assign(e, { text }); }
    if (!text.trim()) throw bad('x');
    return { text };
  }

  /* ---------- 没有 key：复制过去，再贴回来 ---------- */
  async function copy(t) {
    try { await navigator.clipboard.writeText(t); return true; } catch {}
    const a = document.createElement('textarea');
    a.value = t; a.style.cssText = 'position:fixed;top:0;opacity:0'; ($('#hand[open]') || document.body).append(a); a.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch {}
    a.remove();
    return ok;
  }
  async function toPng(blob) {
    const i = await createImageBitmap(blob), c = document.createElement('canvas');
    c.width = i.width; c.height = i.height; c.getContext('2d').drawImage(i, 0, 0);
    return new Promise(r => c.toBlob(r, 'image/png'));
  }

  function byHand(T, images) {
    const box = $('#hand'), pic = images[0];
    if (box.open) return Promise.reject(bad('cancel'));
    T = T.replace(ANT, '');
    const back = $('#reply'), ok = box.querySelector('[data-h=ok]'), say = (k, t) => { box.querySelector(`[data-s=${k}]`).textContent = t; };
    const file = pic && new File([pic], '我画的图.' + (pic.type === 'image/png' ? 'png' : 'jpg'), { type: pic.type }), url = pic ? URL.createObjectURL(pic) : '';
    box.querySelector('.pic').hidden = !pic;
    if (pic) {
      box.querySelector('img').src = url;
      Object.assign(box.querySelector('[data-h=save]'), { href: url, download: file.name });
      let can = false;
      try { can = !!navigator.canShare?.({ files: [file] }); } catch {}
      box.querySelector('[data-h=share]').hidden = !can;
      box.querySelector('[data-h=pic]').hidden = !window.ClipboardItem;
    }
    const then = pic ? '在 ChatGPT 里贴上，先别发送。' : '在 ChatGPT 里贴上，发送。';
    back.value = ''; ok.disabled = true; say('copy', then); say('pic', '再回来复制图片，也贴过去，一起发送。');
    box.showModal();
    return new Promise((yes, no) => {
      const on = new AbortController(), end = f => { on.abort(); box.close(); if (url) URL.revokeObjectURL(url); f(); }, o = { signal: on.signal };
      back.addEventListener('input', () => { ok.disabled = !back.value.trim(); }, o);
      box.addEventListener('cancel', e => { e.preventDefault(); end(() => no(bad('cancel'))); }, o);
      box.addEventListener('click', async e => {
        const what = e.target.closest('[data-h]')?.dataset.h;
        if (what === 'copy') { if (await copy(T)) say('copy', '复制好了。' + then); else { say('copy', '浏览器不让复制，在下面的框里全选，自己复制，再删掉'); back.value = T; back.select(); } }
        else if (what === 'pic') { try { await navigator.clipboard.write([new ClipboardItem({ 'image/png': toPng(pic) })]); say('pic', '图复制好了，贴到同一个框里，一起发送。'); } catch { say('pic', '这个浏览器复制不了图片。长按图片，或者点“存图片”再传上去。'); } }
        else if (what === 'share') { try { await navigator.share({ files: [file] }); } catch {} }
        else if (what === 'ok') { const text = back.value.trim(); if (text) end(() => yes({ text })); }
        else if (what === 'no') end(() => no(bad('cancel')));
      }, o);
    });
  }

  /* 页面只认得这一个问法，和在 Claude 里一样 */
  const ask = (T, { images = [], onText } = {}) => (!C.key ? byHand(T, images) : C.kind === 'claude' ? askClaude(T, images, onText) : askGPT(T, images, onText));
  ask.limits = async () => ({ images: true });
  Object.defineProperty(ask, 'manual', { get: () => !C.key });

  /* ---------- 记录 ---------- */
  let base = null;
  const open = () => base ||= new Promise((ok, no) => {
    const r = indexedDB.open('kantu', 1);
    r.onupgradeneeded = () => r.result.createObjectStore('docs');
    r.onsuccess = () => ok(r.result);
    r.onerror = () => no(r.error);
  });
  const run = async (mode, f) => {
    const b = await open();
    return new Promise((ok, no) => { const t = b.transaction('docs', mode), q = f(t.objectStore('docs')); t.oncomplete = () => ok(q.result); t.onabort = t.onerror = () => no(t.error); });
  };
  const db = {
    doc: p => ({
      get: async () => { const d = await run('readonly', s => s.get(p)); return { exists: d !== undefined, data: () => d }; },
      set: d => run('readwrite', s => s.put(JSON.parse(JSON.stringify(d)), p)),
      delete: () => run('readwrite', s => s.delete(p)),
    }),
    collection: c => ({
      get: async () => {
        const r = IDBKeyRange.bound(c + '/', c + '/\uffff'), keys = await run('readonly', s => s.getAllKeys(r)), all = await run('readonly', s => s.getAll(r));
        return { docs: keys.map((k, i) => ({ id: k.slice(c.length + 1), data: () => all[i] })) };
      },
    }),
  };

  async function exportAll() {
    const all = await db.collection('quiz').get(), docs = Object.fromEntries(all.docs.filter(d => d.id !== 'draft').map(d => ['quiz/' + d.id, d.data()]));
    const log = store.get('kantu5');
    if (log) docs['quiz/log'] = log;
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([JSON.stringify({ kantu: 1, at: new Date().toISOString(), docs })], { type: 'application/json' }));
    a.download = '看图记录.json'; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 60000);
    return Object.keys(docs).length;
  }
  /* 两边的题合在一起，同一张图留先做的那次 */
  function merge(a, b) {
    if (!a?.z || !b?.z) return a?.z ? a : b;
    const out = JSON.parse(JSON.stringify(a));
    for (const m in b.z) {
      const x = out.z[m] ||= { log: [], past: [], seen: [], g: [], txt: '', cur: null, open: null, pick: null }, y = b.z[m], have = new Set((x.log ||= []).map(q => q.i));
      x.log.push(...(y.log || []).filter(q => !have.has(q.i)));
      x.seen = [...new Set([...(x.seen || []), ...(y.seen || [])])];
      if ((y.past || []).length > (x.past || []).length) x.past = y.past;
    }
    return out;
  }
  async function importAll(file) {
    let j;
    try { j = JSON.parse(await file.text()); } catch {}
    if (j?.kantu !== 1 || typeof j.docs !== 'object') throw new Error('not ours');
    let n = 0;
    for (const [p, d] of Object.entries(j.docs)) {
      if (!/^quiz\/[\w-]+$/.test(p) || !d || typeof d !== 'object') continue;
      const old = (await db.doc(p).get()).data();
      if (p === 'quiz/log') { const both = merge(store.get('kantu5') || old, d); await db.doc(p).set(both); store.set('kantu5', both); n++; }
      else if (!old || (d.at || '') > (old.at || '') || (d.f && !old.f)) { await db.doc(p).set(d); n++; }
    }
    return n;
  }

  /* ---------- 最近一天的图：GitHub 上每个交易日自动换 ---------- */
  async function today() {
    const u = location.hostname.match(/^([\w-]+)\.github\.io$/i), repo = u && (location.pathname.split('/').filter(x => x && !/\.html$/.test(x))[0] || u[0]);
    const from = [...(u ? [`https://raw.githubusercontent.com/${u[1]}/${repo}/HEAD/today.json`] : []), ...(location.protocol === 'file:' ? [] : ['today.json'])];
    const got = await Promise.all(from.map(x => fetch(x, { cache: 'no-cache' }).then(r => (r.ok ? r.json() : null)).catch(() => null)));
    return [...got, window.KT.data['today.json']].filter(x => x?.day && x.k).sort((a, b) => (a.day < b.day ? 1 : -1))[0];
  }

  window.KT = Object.assign(window.KT || {}, {
    who: name, ERR, today,
    hint: () => (C.key ? '' : '交上去，画得对不对马上写出来。你写的理由，可以再让 GPT 看。'),
  });
  window.claude = { use: async n => (n === 'sample' ? ask : n === 'db' ? open().then(() => db, () => null) : null) };

  /* ---------- “接上 GPT”那一段 ---------- */
  async function list() {
    const gpt = C.kind !== 'claude';
    let r;
    try { r = await fetch(gpt ? 'https://api.openai.com/v1/models' : 'https://api.anthropic.com/v1/models?limit=100', { headers: gpt ? { Authorization: 'Bearer ' + C.key } : claudeHead() }); }
    catch { if (navigator.onLine === false) throw bad('offline'); return KNOWN[C.kind]; }
    if (r.status === 401) throw await why(r);
    if (!r.ok) return KNOWN[C.kind];                  // 有些 key 没有看清单的权限，但能提问
    const all = (await r.json()).data || [], when = m => m.created || Date.parse(m.created_at || 0) / 1000 || 0;
    const ids = all.filter(m => (gpt ? /^gpt-\d/.test(m.id) && !/audio|realtime|transcribe|tts|image|search|codex|instruct|cyber|chat|oss|pro\b|-\d{4}(-\d\d-\d\d)?$/.test(m.id) : /^claude-/.test(m.id))).sort((a, b) => when(b) - when(a)).map(m => m.id).slice(0, 12);
    return ids.length ? ids : KNOWN[C.kind];
  }
  const first = ids => ids.find(x => /sol|sonnet/.test(x)) || ids.find(x => !/astra|fable|nano|mini|luna|haiku/.test(x)) || ids[0];

  function show(note) {
    const on = !!C.key;
    $('#koff').hidden = on; $('#kon').hidden = !on;
    if (on) {
      $('#kwho').textContent = name();
      $('#model').innerHTML = [...new Set([C.model, ...(C.list || [])])].map(x => `<option${x === C.model ? ' selected' : ''}>${esc(x)}</option>`).join('');
    }
    if (note != null) $('#kn').textContent = note;
    window.KT.redraw?.();
  }
  /* 真的问一句，看通不通：key、余额、模型、网络，哪样不行马上知道 */
  async function test() {
    $('#kn').textContent = `正在试着问 ${name()} 一句……`;
    try { await ask('只回一个字：好'); $('#kn').textContent = `通了，${name()} 已经回话。以后交上去，点评会自己出来。`; }
    catch (e) { const d = document.createElement('i'); d.innerHTML = (ERR[e.code] || ERR.x).replace(saved, ''); $('#kn').textContent = d.textContent; }
  }

  function panelReady() {
    show();
    $('#kgo').addEventListener('click', async () => {
      const key = $('#key').value.trim();
      if (!/^sk-[\w-]{16,}$/.test(key)) { $('#kn').textContent = '这不像一个 key。OpenAI 的 key 是 sk- 开头的一长串，中间没有空格。'; return; }
      C = { key, kind: key.startsWith('sk-ant-') ? 'claude' : 'gpt' };
      $('#kgo').disabled = true; $('#kn').textContent = '正在看这个 key 能用哪些模型……';
      try { C.list = await list(); C.model = first(C.list); $('#key').value = ''; if (!store.set(SET, C)) $('#kn').textContent = '这个浏览器不让存东西，关掉页面就要重新贴。'; show(); await test(); }
      catch (e) { C = {}; const d = document.createElement('i'); d.innerHTML = (ERR[e.code] || ERR.x).replace(saved, ''); show(d.textContent); }
      $('#kgo').disabled = false;
    });
    $('#model').addEventListener('change', e => { C.model = e.target.value; store.set(SET, C); test(); });
    $('#ktry').addEventListener('click', test);
    $('#kdel').addEventListener('click', () => { C = {}; try { localStorage.removeItem(SET); } catch {} show('key 已经从这台设备删掉。以后改成复制去 ChatGPT。'); });

    const say = t => { $('#rn').textContent = t; };
    $('#rout').addEventListener('click', async () => { try { say(`导出了 ${await exportAll()} 条，文件叫“看图记录.json”。`); } catch { say('没导出来，刷新页面再试一次。'); } });
    $('#rin').addEventListener('click', () => $('#rfile').click());
    $('#rfile').addEventListener('change', async e => {
      const f = e.target.files[0]; e.target.value = '';
      if (!f) return;
      try { const n = await importAll(f); say(`导入了 ${n} 条，马上刷新。`); setTimeout(() => location.reload(), 900); } catch { say('这个文件不是从这里导出的记录。'); }
    });

    /* 装成 app */
    const app = matchMedia('(display-mode: standalone)').matches || navigator.standalone;
    if (app) $('#app').hidden = true;
    let later = null;
    addEventListener('beforeinstallprompt', e => { e.preventDefault(); later = e; $('#inst').hidden = false; });
    $('#inst').addEventListener('click', async () => { if (!later) return; later.prompt(); await later.userChoice; later = null; $('#inst').hidden = true; });
    if (/^https?:$/.test(location.protocol)) navigator.serviceWorker?.register('sw.js').catch(() => {});
    navigator.storage?.persist?.().catch(() => {});
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', panelReady); else panelReady();
})();
