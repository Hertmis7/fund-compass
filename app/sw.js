// 仅缓存本站入口，其他请求由应用按内容指纹管理。
const key='fund-compass-home-1', home=new URL('./',self.registration.scope).href;
async function refreshHome(){
 const r=await fetch(home,{cache:'no-cache'});
 if(r.ok&&r.headers.get('content-type')?.includes('text/html')){
  const cache=await caches.open(key);
  await cache.put(home,r.clone());
 }
 return r
}
self.addEventListener('install',e=>e.waitUntil(refreshHome().then(()=>self.skipWaiting())));
self.addEventListener('activate',e=>e.waitUntil(self.clients.claim()));
self.addEventListener('fetch',e=>{
 const u=new URL(e.request.url);
 if(e.request.mode!=='navigate'||![home,home+'index.html'].includes(u.origin+u.pathname)||u.search)return;
 const hit=caches.open(key).then(c=>c.match(home)).catch(()=>null);
 const net=refreshHome();
 e.waitUntil(net.then(()=>{},()=>{}));
 e.respondWith(hit.then(r=>r||net))
});
