// A visible notification is required even if a window happens to have focus.
function target(value) {
    const url = new URL(value || '/', self.location.origin);
    return url.origin === self.location.origin && ['/','/chat','/gallery'].includes(url.pathname)
        ? url.href : self.location.origin + '/';
}

self.addEventListener('push', event => {
    let data;
    try { data = event.data?.json(); } catch { data = null; }
    event.waitUntil(self.registration.showNotification(data?.title || 'Luxna', {
        body: data?.body || 'Es gibt Neuigkeiten.',
        icon: '/static/favicon/android-chrome-192x192.png',
        badge: '/static/favicon/android-chrome-192x192.png',
        tag: data?.tag,
        data: {url: target(data?.url)}
    }));
});

self.addEventListener('notificationclick', event => {
    event.notification.close();
    event.waitUntil((async () => {
        const url = target(event.notification.data?.url);
        const windows = await clients.matchAll({type:'window',includeUncontrolled:true});
        const exact = windows.find(client => client.url === url);
        if (exact) {
            await exact.focus();
            exact.postMessage({type:'REFRESH'});
            return;
        }
        // Never navigate away from an unfinished draft in another window.
        return clients.openWindow(url);
    })());
});
