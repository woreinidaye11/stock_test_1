'use strict';

(() => {
  const status = $('feedStatus');
  const channels = ['board','korea','screen','journal','plan','progress'];
  let source, retry, watchdog, retune, subscription, failures = 0;
  const selection = () => new URLSearchParams({
    symbol:selected, korea:$('korea').open?'1':'0'
  }).toString();
  function report(state, label) {
    if (status.dataset.state === state) return;
    status.dataset.state = state;
    status.textContent = label;
  }

  function notify(topics, detail) {
    for (const name of topics) {
      if (channels.includes(name))
        document.dispatchEvent(new CustomEvent('kantu:'+name, {detail}));
    }
  }

  function close() {
    clearTimeout(retry);
    clearTimeout(watchdog);
    clearTimeout(retune);
    source?.close();
    source = null;
    streaming = false;
  }

  function lost() {
    const wasLive = streaming;
    close();
    if (wasLive) notify(['board','korea','screen','journal','plan']);
    if (!navigator.onLine) {
      report('offline','网络中断 · 等待重连');
      return;
    }
    report('retry','自动轮询 · 推送重连中');
    retry = setTimeout(connect, Math.min(30000, 3000 * 2**Math.min(failures++,4)));
  }

  function connect() {
    close();
    if (!navigator.onLine) return lost();
    if (!window.EventSource) return report('poll','自动轮询');
    if (!failures) report('connecting','正在连接推送');
    try {
      subscription = selection();
      const conn = source = new EventSource('api/events?'+subscription);
      watchdog = setTimeout(lost, 15000);
      conn.onerror = () => { if (conn === source) lost(); };
      conn.onmessage = event => {
        if (conn !== source) return;
        let data;
        try { data = JSON.parse(event.data); } catch { return lost(); }
        if (!Array.isArray(data?.topics)) return lost();
        clearTimeout(watchdog);
        watchdog = setTimeout(lost, 30000);
        streaming = true;
        failures = 0;
        report('live','推送已连接');
        // Heartbeats keep the connection alive without advancing quote timestamps.
        notify(data.topics, data);
      };
    } catch { lost(); }
  }

  function follow() {
    clearTimeout(retune);
    if (source && selection() !== subscription) retune = setTimeout(connect, 250);
  }
  document.addEventListener('watchchange', follow);
  document.addEventListener('boardrender', follow);
  $('korea').addEventListener('toggle', follow);
  window.addEventListener('offline', lost);
  window.addEventListener('online', connect);
  window.addEventListener('pagehide', close);
  window.addEventListener('pageshow', e => { if (e.persisted) connect(); });
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && !streaming) connect();
  });
  connect();
})();
