// 首先显示浏览器已核验的完整版本，再在后台核对小型版本清单。
let waitingCode='';
const previewTimer=setTimeout(()=>{
 if(!current)$('initialList').hidden=false
},300);
$('initialList').onclick=e=>{
 const code=e.target.closest('[data-wait]')?.dataset.wait;
 if(!code)return;
 waitingCode=code;
 $('fetchHint').textContent='已选 '+code+'，列表载入后自动打开详情';
};
let cacheDB,current,busyCheck=false,queued,loads=new Map();
const manifestURL='version.json', savedURL='./local-manifest-v1';
const binURL=h=>h+'.bin';
const assets=m=>[...Object.values(m.parts),...Object.values(m.extra)];
function valid(m){
 return m?.schema===3&&m.meta?.rev&&m.count>10000&&assets(m).every(([h,n])=>/^[a-f0-9]{64}$/.test(h)&&n>0)
}
async function readPart([h,size],cachedOnly=false){
 const url=binURL(h);
 let response=await cacheDB?.match(url).catch(()=>null);
 const hit=!!response;
 if(!response){
  if(cachedOnly)throw Error('缓存不完整');
  response=await fetch(url,{signal:AbortSignal.timeout(100000)});
  if(!response.ok)throw Error('数据暂未同步')
 }
 const bytes=await response.arrayBuffer();
 if(bytes.byteLength!==size)throw Error('文件不完整');
 if(crypto.subtle){
  const id=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),b=>b.toString(16).padStart(2,'0')).join('');
  if(id!==h)throw Error('校验未通过')
 }
 const stream=new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'));
 const value=await new Response(stream).json();
 if(!hit&&cacheDB)await cacheDB.put(url,new Response(bytes)).catch(()=>{});
 return value
}
async function assemble(m,local=false){
 if(!valid(m))throw Error('清单不可用');
 let size=0;
 const values=await Promise.all(Object.entries(m.parts).map(async ([key,spec])=>{
  const v=await readPart(spec,local);
  if(!current){
    const count=Object.keys(m.parts).length;
    $('asof').textContent='主要净值日 '+m.meta.main+' · 正在加载基金列表　'+(++size)+' / '+count;
    document.querySelector('#loadTrack span').style.width=(size/count*100)+'%'
  }
  return [key,v]
 }));
 const rows=Array.from({length:m.count},()=>({}));
 let info={};
 for(const [k,part] of values){
  if(k==='info'){info=part;continue}
  const names=m.columns[k].split(' ');
  for(const [j,field] of names.entries()){
   let col=part[j];
   if(!col||col.length!==m.count)throw Error('列数异常');
   for(let i=0;i<m.count;i++)if(col[i]!==null)rows[i][field]=col[i]
  }
 }
 if(rows.some((r,i)=>!/^\d{6}$/.test(r.c)||i&&r.c<=rows[i-1].c||r.r?.length!==8||r.m?.length!==3))throw Error('列表异常');
 return {...m.meta,rows,details:info}
}
function showData(m,pack){
 if(current&&($('modal').open||pending.size)){queued=[m,pack];return}
 const first=!current,f=$('detailtype').value;
 current=m;db=pack;all=db.rows;detail=db.details;loads.clear();
 map=new Map();for(let r of all){initRow(r);map.set(r.c,r)}
 vs=vs.filter(c=>map.has(c)).slice(0,4);
 fav=new Set([...fav].filter(c=>map.has(c)));
 if(first)selectOptions('direction','全部方向（关键词）',Object.keys(directions));
 const types=[...new Set(all.map(r=>r.t))].sort((a,b)=>a.localeCompare(b,'zh-CN'));
 selectOptions('detailtype','全部细分类型',types);
 $('detailtype').value=types.includes(f)?f:'';
 status('');
 if(first){
  clearTimeout(previewTimer);$('initialList').remove();
  setTab('all');initSync();
  if(waitingCode&&map.has(waitingCode)){detailView(waitingCode);enrich(waitingCode)}
 }
 else{setAsOf();redraw();paintSync(offlineSummary());if(tab==='vs')vs.forEach(c=>enrich(c));toast('基金数据已更新')}
 $('syncTime').textContent='云端定时更新 · 北京时间 08:30 / 22:00';
}
function flushQueued(){
 if(queued&&!pending.size&&!$('modal').open){
  const args=queued;queued=null;showData(...args)
 }
}
async function rememberManifest(m){
 if(!cacheDB)return;
 try{
  const keys=await cacheDB.keys();
  const keep=new Set(assets(m).map(([h])=>new URL(binURL(h),location.href).href));
  if(Object.values(m.parts).some(([h])=>!keys.some(k=>k.url===new URL(binURL(h),location.href).href)))return;
  await cacheDB.put(savedURL,Response.json(m));
  await Promise.all(keys.filter(k=>k.url.endsWith('.bin')&&!keep.has(k.url)).map(k=>cacheDB.delete(k)))
 }catch{}
}
async function checkLatest(manual=false){
 if(busyCheck)return;
 if(!current&&manual){location.reload();return}
 busyCheck=true;
 const btn=$('update');btn.disabled=true;
 if(manual)btn.querySelector('span').textContent='正在检查…';
 try{
  const res=await fetch(manifestURL,{cache:'no-store',signal:AbortSignal.timeout(20000)});
  if(!res.ok)throw Error();
  const m=await res.json();
  if(m.schema>3){status('检测到新版页面，请重新打开基金罗盘。');return}
  if(!valid(m))throw Error();
  if(current&&(current.meta.rev===m.meta.rev||m.meta.main<db.main||m.meta.stamp<db.stamp)){
   if(manual)toast('已是最新发布版本');return
  }
  const pack=await assemble(m);
  showData(m,pack);await rememberManifest(m)
 }catch{
  if(current)$('syncTime').textContent='暂时无法检查更新 · 显示已保存数据';
  else status('基金列表暂时无法加载，请点击右上角“检查更新”重试。')
 }finally{
  busyCheck=false;btn.disabled=false;btn.querySelector('span').textContent='手动同步'
 }
}
async function enrich(c){
 if(!current||pending.has(c))return;
 const key=Number(c)%256,spec=current.extra[key];
 if(!spec||loads.get(key)===true&&loads.has('common'))return;
 pending.set(c,true);
 if(drawer===c)detailView(c);
 try{
  if(!loads.has(key))loads.set(key,readPart(spec).then(values=>{
   for(const [code,data] of Object.entries(values)){
    if(data.daily?.length&&data.daily.some(v=>v[1]!=null))data.hist=(data.hist||[]).concat(data.daily);
    Object.assign(detail[code]??={},data)
   }
   loads.set(key,true)
  }));
  if(!loads.has('common'))loads.set('common',readPart(current.extra.common).then(x=>{
   Object.assign(db,x);if(drawer&&!indexChoice)indexChoice=defaultIndex(map.get(drawer))
  }).catch(()=>{loads.delete('common')}));
  await Promise.all([loads.get('common'),loads.get(key)])
 }catch{loads.delete(key);toast('详情加载失败，请稍后重试')}
 finally{pending.delete(c);if(drawer===c)detailView(c);if(tab==='vs')renderCompare();flushQueued()}
}
async function boot(){
 $('update').onclick=()=>checkLatest(true);
 $('modal').addEventListener('close',flushQueued);
 let local;
 try{
  cacheDB=await caches.open('fund-compass-data-3');
  local=await (await cacheDB.match(savedURL))?.json();
  if(valid(local))showData(local,await assemble(local,true))
 }catch{}
 if(!current){
  try{showData(initial,await assemble(initial));await rememberManifest(initial)}
  catch{if(cacheDB)await Promise.all(Object.values(initial.parts).map(([h])=>cacheDB.delete(binURL(h)).catch(()=>{})))}
 }
 if('serviceWorker' in navigator)navigator.serviceWorker.register('./sw.js').catch(()=>{});
 if(local||!current||navigator.serviceWorker?.controller)checkLatest();
 setInterval(()=>{if(!document.hidden)checkLatest()},900000);
 window.addEventListener('online',()=>checkLatest());
}
boot().catch(()=>status('请刷新页面后重试。'));
