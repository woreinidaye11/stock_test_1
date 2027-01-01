/* 没有网也能打开：先去网上拿新的，拿不到就用上次存下来的。只管自己的文件和字体，不碰 GPT 那边的请求 */
const NAME = 'kantu-5';
const FILES = ['./', 'index.html', 'outside.js', 'pools.js', 'quarter.js', 'quarter-data.js', 'night.js', 'night-data.js', 'watching.js', 'watching-data.js', 'today.json', 'app.webmanifest', 'icon-180.png', 'icon-192.png', 'icon-512.png'];
const FONTS = ['https://fonts.googleapis.com', 'https://fonts.gstatic.com'];
FILES.push('language.js','english.js','language.css');

self.addEventListener('install', e => e.waitUntil(caches.open(NAME).then(c => c.addAll(FILES)).then(() => self.skipWaiting())));
self.addEventListener('activate', e => e.waitUntil(caches.keys().then(k => Promise.all(k.filter(x => x.startsWith('kantu-') && x !== NAME).map(x => caches.delete(x)))).then(() => self.clients.claim())));

self.addEventListener('fetch', e => {
  const q = e.request, u = new URL(q.url);
  if (q.method !== 'GET') return;
  if (FONTS.includes(u.origin)) {
    e.respondWith(caches.open(NAME).then(async c => (await c.match(q)) || fetch(q).then(r => { if (r.ok || r.type === 'opaque') c.put(q, r.clone()); return r; })));
  } else if (u.origin === location.origin) {
    e.respondWith((async () => {
      const c = await caches.open(NAME), old = await c.match(q, { ignoreSearch: true });
      const net = fetch(q).then(r => { if (r.ok) c.put(q, r.clone()); return r; });
      if (!old) return net;
      net.catch(() => {});
      const late = new Promise(r => setTimeout(r, 4000, old));
      return Promise.race([net.catch(() => old), late]);
    })());
  }
});
