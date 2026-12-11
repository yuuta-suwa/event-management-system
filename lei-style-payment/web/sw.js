// Ver.3.5 UI demo: caches only public static assets. API, records and documents are never cached.
const STATIC_CACHE='lei-payment-demo-v3-5-0';
const STATIC_ASSETS=['/assets/styles.css','/assets/main.js','/assets/icon.svg'];
self.addEventListener('install',event=>{
 event.waitUntil(caches.open(STATIC_CACHE).then(cache=>cache.addAll(STATIC_ASSETS)));
 self.skipWaiting();
});
self.addEventListener('activate',event=>{
 event.waitUntil(caches.keys().then(keys=>Promise.all(keys.filter(key=>key.startsWith('lei-payment-demo-')&&key!==STATIC_CACHE).map(key=>caches.delete(key)))).then(()=>self.clients.claim()));
});
self.addEventListener('fetch',event=>{
 const url=new URL(event.request.url);
 if(url.origin!==self.location.origin||event.request.method!=='GET'||!STATIC_ASSETS.includes(url.pathname))return;
 event.respondWith(fetch(event.request).then(response=>{
  if(response.ok){const copy=response.clone();caches.open(STATIC_CACHE).then(cache=>cache.put(event.request,copy));}
  return response;
 }).catch(()=>caches.match(event.request)));
});
// Web Push delivery remains unconfigured. Notification links are restricted to this origin.
self.addEventListener('push',event=>{
 let data={title:'LEI STYLE',body:'報酬管理に新しい通知があります',url:'/'};
 try{data={...data,...event.data.json()};}catch{}
 let url='/';try{const candidate=new URL(data.url,self.location.origin);if(candidate.origin===self.location.origin)url=candidate.pathname+candidate.search+candidate.hash;}catch{}
 event.waitUntil(self.registration.showNotification(data.title,{body:data.body,icon:'/assets/icon.svg',data:{url}}));
});
self.addEventListener('notificationclick',event=>{event.notification.close();event.waitUntil(self.clients.openWindow(event.notification.data.url||'/'));});
