/* younggo-voice-api — Web Push 테스트 서비스워커 (scope: /)
 * /api/push 로 온 알림을 폰/PC 상단에 띄우고, 누르면 url 을 연다.
 */
self.addEventListener('push', (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch (e) {
    data = { body: event.data ? event.data.text() : '' };
  }
  const title = data.title || '알림';
  const extra = (data.data && typeof data.data === 'object') ? data.data : {};
  const options = {
    body: data.body || '',
    icon: data.icon || undefined,
    badge: data.badge || undefined,
    tag: data.tag || undefined,
    requireInteraction: !!data.requireInteraction,
    renotify: !!data.renotify,
    silent: !!data.silent,
    data: Object.assign({}, extra, { url: data.url || extra.url || '/' }),
  };
  if (data.timestamp) options.timestamp = data.timestamp;
  if (Array.isArray(data.actions) && data.actions.length) options.actions = data.actions.slice(0, 2);
  event.waitUntil(self.registration.showNotification(title, options));
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const rawUrl = (event.notification.data && event.notification.data.url) || '/';
  let target;
  try {
    target = new URL(rawUrl, self.location.origin).href;
  } catch (e) {
    target = self.location.origin + '/';
  }
  event.waitUntil((async () => {
    const all = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    for (const client of all) {
      if (client.url === target && 'focus' in client) return client.focus();
    }
    if (self.clients.openWindow) return self.clients.openWindow(target);
  })());
});
