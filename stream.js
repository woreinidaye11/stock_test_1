'use strict';

(() => {
  const status = $('feedStatus');
  const channels = ['board','korea','screen','journal','progress'];
  let source, retry, watchdog, failures = 0;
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
    source?.close();
    source = null;
    streaming = false;
  }

  function lost() {
    const wasLive = streaming;
    close();
    if (wasLive) notify(['board','korea','screen','journal']);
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
      const conn = source = new EventSource('api/events');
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

  window.addEventListener('offline', lost);
  window.addEventListener('online', connect);
  window.addEventListener('pagehide', close);
  window.addEventListener('pageshow', e => { if (e.persisted) connect(); });
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && !streaming) connect();
  });
  connect();
})();
