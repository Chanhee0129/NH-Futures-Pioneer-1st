// Stateless NH overseas DEMO reads. Credentials never enter storage or logs.
const HOST='https://apidemo.futures.co.kr';
const READS=new Set(['deposit','open-interest','order-history','cumulative-pl']);
const HEADERS={'Content-Type':'application/json; charset=utf-8','Cache-Control':'private, no-store, max-age=0','CDN-Cache-Control':'no-store','Cloudflare-CDN-Cache-Control':'no-store','Pragma':'no-cache','Referrer-Policy':'no-referrer','X-Content-Type-Options':'nosniff','Content-Security-Policy':"default-src 'none'; frame-ancestors 'none'"};
const reply=(status,body)=>new Response(JSON.stringify(body),{status,headers:HEADERS});
class Failure extends Error{constructor(code){super(code);this.code=code}}
export function number(value){
 if(value===null||value===undefined||value==='')return null;
 const s=String(value).trim();if(!/^[+-]?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?$/.test(s))return null;
 const n=Number(s.replaceAll(',',''));return Number.isFinite(n)&&Math.abs(n)<=1e15?n:null;
}
const word=(v,max=80)=>typeof v==='string'&&/^[\p{L}\p{N} ._\-/()+]*$/u.test(v.trim())?v.trim().slice(0,max):null;
const day=v=>/^\d{8}$/.test(String(v))?String(v).replace(/^(\d{4})(\d{2})(\d{2})$/,'$1-$2-$3'):null;
const stamp=v=>/^\d{14}$/.test(String(v))?String(v).replace(/^(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})$/,'$1-$2-$3 $4:$5:$6'):null;
const sha=async s=>Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(s))),n=>n.toString(16).padStart(2,'0')).join('');
async function limitedJSON(response,limit){
 if(Number(response.headers.get('Content-Length'))>limit)throw new Failure('response_size');
 const reader=response.body?.getReader();if(!reader)throw new Failure('response_format');
 const chunks=[];let size=0;
 while(true){const {done,value}=await reader.read();if(done)break;size+=value.length;if(size>limit){await reader.cancel();throw new Failure('response_size')}chunks.push(value)}
 const bytes=new Uint8Array(size);let off=0;for(const c of chunks){bytes.set(c,off);off+=c.length}
 try{return JSON.parse(new TextDecoder().decode(bytes))}catch{throw new Failure('response_format')}
}
async function rateLimit(request,env){
 const day=new Date().toISOString().slice(0,10),ip=await sha(request.headers.get('CF-Connecting-IP')||'local');
 const bucket='nh:'+day+':'+ip;
 const row=await env.DB.prepare('INSERT INTO enroll_limits(bucket,count) VALUES(?,1) ON CONFLICT(bucket) DO UPDATE SET count=count+1 RETURNING count').bind(bucket).first();
 if(!row||row.count>60)throw new Failure('rate_limit');
 await env.DB.prepare("DELETE FROM enroll_limits WHERE bucket LIKE 'nh:%' AND bucket NOT LIKE ?").bind('nh:'+day+':%').run();
}
function rows(raw){
 if(Array.isArray(raw.Occurs1)){
  if(raw.Occurs1.some(r=>!r||typeof r!=='object'||Array.isArray(r)))throw new Failure('response_format');
  if(raw.nrec!==undefined&&number(raw.nrec)!==raw.Occurs1.length)throw new Failure('row_count');
  return raw.Occurs1;
 }
 if(number(raw.nrec)===0&&!String(raw.nxt_key||'').trim())return [];
 throw new Failure('response_format');
}
function pnl(r){return {product:word(r.occurs1_prd_cd),name:word(r.occurs1_prd_nm),currency:word(r.occurs1_cur_cd,3),realized:number(r.occurs1_cls_pl_amt),unrealized:number(r.occurs1_pl_amt),fees:number(r.occurs1_fee),net:number(r.occurs1_net_pl_amt)}}
export function transform(parts,asOf,start,end){
 const out={schema_version:1,mode:'NH_DEMO_READ_ONLY',as_of:asOf,currency:'USD',period:{start:day(start),end:day(end)},balance:null,positions:null,fills:null,cumulative:null,issues:[]};
 for(const [name,value] of Object.entries(parts))if(value.error)out.issues.push({section:name,code:value.error});
 if(parts.deposit?.raw){const d=parts.deposit.raw;if(d.cur_cd&&String(d.cur_cd).trim()!=='USD')throw new Failure('currency_mismatch');out.balance={business_date:day(d.biz_dt),equity:number(d.tot_acc_aset_wth_amt),deposits:number(d.dps_tot_amt),unrealized:number(d.pl_amt),reported_realized:number(d.cls_pl_amt),fees:number(d.fee)}}
 if(parts.positions?.rows)out.positions={complete:parts.positions.complete,items:parts.positions.rows.map(r=>({symbol:word(r.occurs1_sym,40),direction:r.occurs1_trd_tp==='1'?'BUY':r.occurs1_trd_tp==='2'?'SELL':null,quantity:number(r.occurs1_opint_qty),average_price:number(r.occurs1_avg_pric),last_price:number(r.occurs1_last_pric),unrealized:number(r.occurs1_pl_amt),currency:word(r.occurs1_cur_cd,3),expiry:day(r.occurs1_exp_dt)}))};
 if(parts.fills?.rows)out.fills={complete:parts.fills.complete,scope:'NH_ORDER_HISTORY_AVAILABLE',items:parts.fills.rows.filter(r=>number(r.occurs1_exec_qty)>0).map(r=>({symbol:word(r.occurs1_sym,40),direction:r.occurs1_trd_tp==='1'?'BUY':r.occurs1_trd_tp==='2'?'SELL':null,filled_quantity:number(r.occurs1_exec_qty),fill_price:number(r.occurs1_exec_pric),average_fill_price:number(r.occurs1_ord_avg_pric),filled_at:stamp(r.occurs1_exec_tm),order_date:day(r.occurs1_ord_dt),currency:word(r.occurs1_cur_cd,3),status:r.occurs1_ord_sts==='6'?'FILLED':r.occurs1_ord_sts==='4'?'PARTIAL':null}))};
 if(parts.cumulative?.rows){const totals=parts.cumulative.rows.filter(r=>/^-+$/.test(String(r.occurs1_prd_cd||'').trim()));out.cumulative={complete:parts.cumulative.complete,total:parts.cumulative.complete&&totals.length===1?pnl(totals[0]):null,items:parts.cumulative.rows.filter(r=>!totals.includes(r)).map(pnl)};if(!out.cumulative.total)out.issues.push({section:'cumulative',code:'total_unconfirmed'})}
 return out;
}
export async function query(credentials,fetcher=fetch,signal,delay=ms=>new Promise(r=>setTimeout(r,ms))){
 let token=null,key=credentials.appKey,secret=credentials.appSecret;credentials.appKey=null;credentials.appSecret=null;
 let last=0;
 async function post(path,body,auth=false){
  if(path!=='/auth-service/v1/token'&&!READS.has(path.replace('/trade/v1/overseas/','')))throw new Failure('endpoint_blocked');
  await delay(Math.max(0,350-(Date.now()-last)));last=Date.now();
  let response;
  try{response=await fetcher(HOST+path,{method:'POST',headers:auth?{'Content-Type':'application/x-www-form-urlencoded','Accept':'application/json','User-Agent':'SemanticAlpha-NHReadOnly/1.0','Cache-Control':'no-store'}:{'Content-Type':'application/json','Accept':'application/json','User-Agent':'SemanticAlpha-NHReadOnly/1.0','Authorization':'Bearer '+token,'Cache-Control':'no-store'},body:auth?new URLSearchParams(body).toString():JSON.stringify(body),redirect:'manual',cache:'no-store',signal})}catch(e){throw new Failure(String(e?.message||'').toLowerCase().includes('cache')?'upstream_fetch_configuration':e?.name==='AbortError'?'upstream_timeout':'upstream_unavailable')}
  if(!response.ok)throw new Failure(auth?'authentication_http_'+response.status:'upstream_http_'+response.status);
  const raw=await limitedJSON(response,2000000);
  if(!raw||typeof raw!=='object'||Array.isArray(raw)||raw.errorCode)throw new Failure(auth?'authentication_business_rejected':'upstream_rejected');
  return raw;
 }
 async function pages(endpoint,body){
  let cursor='';const seen=new Set(),all=[];
  for(let i=0;i<10;i++){
   const raw=await post('/trade/v1/overseas/'+endpoint,{...body,nxt_key:cursor});const chunk=rows(raw);all.push(...chunk);
   if(all.length>5000)throw new Failure('record_limit');
   const next=String(raw.nxt_key||'').trim();if(!next)return {rows:all,complete:true};
   if(!chunk.length||seen.has(next))return {rows:all,complete:false};seen.add(next);cursor=next;
  }
  return {rows:all,complete:false};
 }
 try{
  const auth=await post('/auth-service/v1/token',{grant_type:'client_credentials',appkey:key,appsecret:secret},true);
  if(!(auth.scopes==='S'||Array.isArray(auth.scopes)&&auth.scopes.length===1&&auth.scopes[0]==='S')||typeof auth.access_token!=='string'||!auth.access_token)throw new Failure('demo_scope_required');
  token=auth.access_token;auth.access_token=null;
  const now=new Date(),end=new Date(now.getTime()+9*3600000).toISOString().slice(0,10).replaceAll('-',''),start='19700101',parts={};
  const work=[['deposit',()=>post('/trade/v1/overseas/deposit',{cur_cd:'USD',cvs_div:'2'}).then(raw=>({raw}))],['positions',()=>pages('open-interest',{})],['fills',()=>pages('order-history',{inq_div:'2',trd_div_cd:'0'})],['cumulative',()=>pages('cumulative-pl',{inq_strt_dt:start,inq_ed_dt:end,cvs_cur_cd:'USD'})]];
  for(const [name,fn] of work){try{parts[name]=await fn()}catch(e){parts[name]={error:e instanceof Failure?e.code:'upstream_unavailable'}}}
  const data=transform(parts,now.toISOString(),start,end),encoded=JSON.stringify(data);
  if([key,secret,token].some(s=>s&&encoded.includes(s)))throw new Failure('response_rejected');
  return data;
 }finally{token=null;key=null;secret=null}
 // Do not revoke: NH may share an issued token with the user's existing engine.
}
export async function handle(request,env,fetcher=fetch){
 if(request.method!=='POST')return reply(405,{error:'method_not_allowed'});
 const url=new URL(request.url);
 if(url.protocol!=='https:'||url.search||request.headers.get('Origin')!==url.origin||request.headers.get('Sec-Fetch-Site')==='cross-site')return reply(403,{error:'origin_required'});
 if(!request.headers.get('Content-Type')?.toLowerCase().startsWith('application/json'))return reply(415,{error:'json_required'});
 try{
  if(Number(request.headers.get('Content-Length'))>8192)return reply(413,{error:'request_too_large'});
  const body=await limitedJSON(request,8192);
  if(!body||Object.keys(body).sort().join('|')!=='appKey|appSecret'||!['appKey','appSecret'].every(k=>typeof body[k]==='string'&&body[k].length>=1&&body[k].length<=2048&&!/[\s<>]/.test(body[k])))return reply(400,{error:'invalid_credentials'});
  await rateLimit(request,env);
  const signal=AbortSignal.any([request.signal,AbortSignal.timeout(45000)]);
  const data=await query(body,fetcher,signal);
  return reply(200,{data});
 }catch(e){const code=e instanceof Failure?e.code:'request_failed';return reply(code==='rate_limit'?429:['authentication_failed','demo_scope_required'].includes(code)?401:code==='response_size'?413:502,{error:code})}
}
