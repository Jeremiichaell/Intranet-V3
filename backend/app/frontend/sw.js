/* Service worker de los avisos de guardia (Inovitz). Solo muestra las notificaciones que manda el servidor y abre /guardia al tocarlas.
   No guarda datos de nadie ni intercepta peticiones. El aviso es genérico: nunca trae nombre, foto ni ubicación. */
self.addEventListener('install', function () { self.skipWaiting(); });
self.addEventListener('activate', function (e) { e.waitUntil(self.clients.claim()); });

self.addEventListener('push', function (e) {
  var d = {};
  try { d = e.data ? e.data.json() : {}; } catch (x) { d = { t: 'Aviso de guardia', b: e.data ? e.data.text() : '' }; }
  var opts = {
    body: d.b || '',
    icon: '/guardia-icono-192.png',
    badge: '/guardia-badge-96.png',
    tag: d.tag || 'guardia',                 // un aviso nuevo del mismo tipo reemplaza al anterior
    renotify: true,
    requireInteraction: !!d.req,             // la verificación se queda hasta que la toquen (donde el sistema lo permite)
    data: { u: d.u || '/guardia' }
  };
  e.waitUntil(self.registration.showNotification(d.t || 'Aviso de guardia', opts));      // siempre se muestra algo (iOS lo exige)
});

self.addEventListener('notificationclick', function (e) {
  e.notification.close();
  var url = (e.notification.data && e.notification.data.u) || '/guardia';
  e.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(function (list) {
    for (var i = 0; i < list.length; i++) {
      var c = list[i];
      if ((c.url.indexOf('/guardia') >= 0 || c.url.indexOf('/auxiliares') >= 0) && 'focus' in c) { c.postMessage({ t: 'aviso' }); return c.focus(); }      // ya está abierta: se enfoca y se refresca
    }
    return self.clients.openWindow ? self.clients.openWindow(url) : null;
  }));
});
