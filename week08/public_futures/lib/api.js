import shapes from './shapes.json';

const MAX_BYTES=1900000,MAX_ACCOUNTS=100;
const COOKIE='__Host-sa_view';
const headers={'Cache-Control':'private, no-store','CDN-Cache-Control':'no-store','Cloudflare-CDN-Cache-Control':'no-store',
  'Content-Type':'application/json; charset=utf-8','X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer',
  'Content-Security-Policy':"default-src 'none'; frame-ancestors 'none'",'Vary':'Cookie, Authorization'};
const reply=(status,value,extra={})=>new Response(JSON.stringify(value),{status,headers:{...headers,...extra}});
const sha=async text=>Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(text))),x=>x.toString(16).padStart(2,'0')).join('');
const key=prefix=>prefix+Array.from(crypto.getRandomValues(new Uint8Array(32)),x=>x.toString(16).padStart(2,'0')).join('');
const exact=(o,keys)=>o&&typeof o==='object'&&!Array.isArray(o)&&Object.keys(o).sort().join('|')===[...keys].sort().join('|');
function shape(o,name){
  if(['history','incidents','events','trades'].includes(name)&&o){
    o={...o};
    for(const field of ['strategy_id','strategy_version'])if(Object.hasOwn(o,field)){
      if(typeof o[field]!=='string'||!/^[A-Za-z0-9_.-]{1,48}$/.test(o[field]))throw Error('strategy');
      delete o[field];
    }
    if(name==='trades'&&Object.hasOwn(o,'estimated_fees_usd')){
      if(o.status!=='CLOSED'||o.fee_status!=='NH_TARIFF_ESTIMATE'||!Number.isFinite(o.estimated_fees_usd)||o.estimated_fees_usd<=0||o.estimated_fees_usd>=1e9||o.fees_usd!==null||o.net_usd!==null)throw Error('fee');
      delete o.estimated_fees_usd;
    }
  }
  if(!exact(o,shapes[name].split(' ')))throw Error('schema');}
function strings(o){
  if(typeof o==='string'){
    if(o.length>8000||/[<>]/.test(o)||/-----BEGIN .*PRIVATE KEY|\b(?:sk|sk-proj)-[A-Za-z0-9_-]{12,}|Bearer\s+\S+|\beyJ[A-Za-z0-9_-]{16,}\.|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|[A-Za-z]:[\\/](?:Users|PycharmProjects)|\bsa_[wr]_[a-f0-9]{64}\b|<\s*(?:script|iframe)|javascript:/i.test(o))throw Error('sensitive');
  }else if(Array.isArray(o)){if(o.length>10000)throw Error('size');o.forEach(strings);}
  else if(o&&typeof o==='object')for(const [k,v] of Object.entries(o)){
    if(['id','snapshot_id','basis_snapshot_id','network_id','leader_id','follower_id','future_id','relation'].includes(k)&&v!==null&&!(typeof v==='string'&&/^[A-Za-z0-9_-]{1,80}$/.test(v)))throw Error('id');
    if(k==='asset'&&v!=null&&(typeof v!=='string'||!/^[A-Z0-9]{1,12}$/.test(v)))throw Error('asset');
    if(['asset','contract','action','strategy','status','kind','selection','scope','system','category','mode','generator','trend'].includes(k)&&typeof v==='string'&&/[<>"'`\\]/.test(v))throw Error('identifier');
    if(k==='date'&&!(typeof v==='string'&&/^20\d\d-\d{2}-\d{2}$/.test(v)))throw Error('date');
    strings(v);
  }
}
const array=(xs,fn)=>{if(!Array.isArray(xs))throw Error('array');xs.forEach(fn);};
export function validate(p){
  shape(p,'root');strings(p);
  if(p.schema_version!==3||p.mode!=='NH_DEMO'||p.reference_usd!==100000)throw Error('version');
  for(const name of ['days','relations','trades','events','positions','theory','performance','history','reviews','policy_history','networks','incidents','explanations'])array(p[name],x=>shape(x,name));
  array(p.dates,d=>{if(!/^20\d\d-\d{2}-\d{2}$/.test(d))throw Error('date');});
  for(const d of p.days){array(d.decisions,x=>shape(x,'decisions'));array(d.votes,x=>shape(x,'votes'));if(!exact(d.review_available,Object.keys(d.review_available).filter(k=>/^[A-Z0-9]{1,12}$/.test(k))))throw Error('review');}
  for(const h of p.history){array(h.decisions,x=>{shape(x,'historical_decisions');if(!/^[A-Z0-9]{1,12}$/.test(x.asset)||!/^[A-Za-z0-9_.-]{1,48}$/.test(x.strategy)||!['BUY','SELL','WAIT','UNDETERMINED','INACTIVE','PENDING'].includes(x.action))throw Error('decision');});array(h.relations,r=>{shape(r,'historical_relations');array(r.inputs,x=>shape(x,'inputs'));});}
  for(const r of p.reviews)array(r.comparisons,x=>shape(x,'comparisons'));
  for(const n of p.networks){shape(n.counts,'network_counts');array(n.nodes,x=>{shape(x,'network_nodes');if(!['EVENT','FUTURE'].includes(x.kind))throw Error('node');});array(n.relations,r=>{shape(r,'network_relations');array(r.tests,x=>shape(x,'network_tests'));});array(n.evidence,x=>shape(x,'network_evidence'));}
  for(const x of p.explanations)array(x.evidence,e=>shape(e,'explanation_evidence'));
  for(const t of p.trades){if(!/^[A-Z0-9]{1,12}$/.test(t.asset)||!['BUY','SELL'].includes(t.direction)||!['OPEN','CLOSED'].includes(t.status))throw Error('trade');for(const k of ['quantity','entry_price','exit_price','gross_usd','fees_usd','net_usd'])if(t[k]!==null&&typeof t[k]!=='number')throw Error('number');}
  return p;
}
export function preserves(old,p){
  for(const name of ['history','explanations','networks']){
    const map=new Map(p[name].map(x=>[x.id,x]));
    for(const row of old[name])if(JSON.stringify(map.get(row.id))!==JSON.stringify(row))return false;
  }
  const trades=new Map(p.trades.map(x=>[x.id,x]));
  for(const t of old.trades){const n=trades.get(t.id);if(!n||(t.strategy_id&&t.strategy_id!==n.strategy_id))return false;for(const k of ['asset','contract','direction','quantity','entry_at','entry_price','exit_at','exit_price','gross_usd','fees_usd','net_usd'])if(t[k]!==null&&t[k]!==n[k])return false;}
  return old.dates.every(d=>p.dates.includes(d));
}
async function body(request){
  if(!request.headers.get('Content-Type')?.startsWith('application/json'))throw Error('content_type');
  if(Number(request.headers.get('Content-Length'))>MAX_BYTES)throw Error('size');
  const reader=request.body?.getReader();if(!reader)throw Error('body');
  const chunks=[];let size=0;
  while(true){const {done,value}=await reader.read();if(done)break;size+=value.length;if(size>MAX_BYTES){await reader.cancel();throw Error('size');}chunks.push(value);}
  const bytes=new Uint8Array(size);let offset=0;for(const c of chunks){bytes.set(c,offset);offset+=c.length;}
  return JSON.parse(new TextDecoder().decode(bytes));
}
async function account(request,db,role){
  const token=role==='write'?request.headers.get('Authorization')?.replace(/^Bearer /,''):
    request.headers.get('Cookie')?.split(';').map(x=>x.trim()).find(x=>x.startsWith(COOKIE+'='))?.slice(COOKIE.length+1);
  if(!token||!new RegExp('^sa_'+(role==='write'?'w':'r')+'_[a-f0-9]{64}$').test(token))return null;
  return db.prepare(`SELECT * FROM accounts WHERE ${role==='write'?'write_hash':'read_hash'}=?`).bind(await sha(token)).first();
}
export async function handle(request,env){
  const url=new URL(request.url),route=url.pathname.replace(/^\/api\/personal\//,'');
  if(!env.DB)return reply(503,{error:'unavailable'});
  if(request.headers.has('Origin')&&request.headers.get('Origin')!==url.origin)return reply(403,{error:'origin'});
  if(url.searchParams.has('account')||url.searchParams.has('user')||url.searchParams.has('tenant'))return reply(400,{error:'unsupported_parameter'});
  try{
    if(route==='team-mark'&&request.method==='PUT'){
      const a=await account(request,env.DB,'write');
      if(!a||a.id!==env.TEAM_ACCOUNT_ID)return reply(403,{error:'forbidden'});
      const b=await body(request),m=b.mark,now=Date.now();
      if(!exact(b,['mark','revision'])||!exact(m,['observed','unrealized','exits']))throw Error('schema');
      if(b.revision!==a.revision)return reply(409,{error:'revision_conflict'});
      const held=JSON.parse(a.payload).trades.filter(t=>t.status==='OPEN');
      const valid=t=>typeof t==='string'&&/^20\d\d-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?\+(00|09):00$/.test(t)&&Number.isFinite(Date.parse(t));
      if(!held.length||!valid(m.observed)||Date.parse(m.observed)>now+15000||!exact(m.exits,held.map(t=>t.id))
        ||held.some(t=>!valid(m.exits[t.id])||Date.parse(m.exits[t.id])<=Date.parse(t.entry_at)||Date.parse(m.observed)<Date.parse(t.entry_at))
        ||(held.length===1?m.unrealized!==null:!Number.isFinite(m.unrealized)))throw Error('schema');
      await env.DB.prepare('CREATE TABLE IF NOT EXISTS team_marks(team TEXT PRIMARY KEY,revision INTEGER,observed INTEGER,updated INTEGER,mark TEXT)').run();
      const result=await env.DB.prepare('INSERT INTO team_marks VALUES(?,?,?,?,?) ON CONFLICT(team) DO UPDATE SET revision=excluded.revision,observed=excluded.observed,updated=excluded.updated,mark=excluded.mark WHERE excluded.revision>team_marks.revision OR (excluded.revision=team_marks.revision AND excluded.observed>team_marks.observed AND excluded.updated-team_marks.updated>=30000)').bind(a.id,b.revision,Date.parse(m.observed),now,JSON.stringify(m)).run();
      return reply(result.meta.changes?200:409,{ok:!!result.meta.changes});
    }
    if(route==='team'&&request.method==='GET'){
      if(!env.TEAM_ACCOUNT_ID)return reply(503,{error:'public_snapshot_unavailable'});
      const a=await env.DB.prepare('SELECT payload,revision,updated_at FROM accounts WHERE id=?').bind(env.TEAM_ACCOUNT_ID).first();
      if(!a?.payload)return reply(503,{error:'public_snapshot_unavailable'});
      let live=null;
      try{live=await env.DB.prepare('SELECT mark,updated FROM team_marks WHERE team=? AND revision=?').bind(env.TEAM_ACCOUNT_ID,a.revision).first()}
      catch(e){if(!String(e).includes('no such table'))throw e}
      return reply(200,{payload:JSON.parse(a.payload),mark:live?JSON.parse(live.mark):null,revision:a.revision,synced_at:new Date(live?.updated||a.updated_at).toISOString()});
    }
    if(route==='enroll'&&request.method==='POST'){
      if(!exact(await body(request),[]))return reply(400,{error:'schema'});
      const now=Date.now(),bucket=new Date(now).toISOString().slice(0,10)+':'+await sha(request.headers.get('CF-Connecting-IP')||'local');
      const count=await env.DB.prepare('SELECT count(*) AS n FROM accounts').first();if(count.n>=MAX_ACCOUNTS)return reply(429,{error:'capacity'});
      const limit=await env.DB.prepare('INSERT INTO enroll_limits(bucket,count) VALUES(?,1) ON CONFLICT(bucket) DO UPDATE SET count=count+1 RETURNING count').bind(bucket).first();
      if(limit.count>5)return reply(429,{error:'rate_limit'});
      const write_key=key('sa_w_'),read_key=key('sa_r_'),id=crypto.randomUUID();
      // INSERT ... SELECT closes the account-cap race between concurrent enrolls.
      const r=await env.DB.prepare('INSERT INTO accounts(id,write_hash,read_hash,created_at) SELECT ?,?,?,? WHERE (SELECT count(*) FROM accounts) < ?').bind(id,await sha(write_key),await sha(read_key),now,MAX_ACCOUNTS).run();
      if(!r.meta.changes)return reply(429,{error:'capacity'});
      return reply(201,{write_key,read_key,revision:0});
    }
    if(route==='session'&&request.method==='DELETE')return reply(200,{ok:true},{'Set-Cookie':COOKIE+'=; Secure; HttpOnly; SameSite=Strict; Path=/; Max-Age=0'});
    if(route==='session'&&request.method==='POST'){
      const b=await body(request);if(!exact(b,['read_key'])||!/^sa_r_[a-f0-9]{64}$/.test(b.read_key))return reply(401,{error:'unauthorized'});
      const a=await env.DB.prepare('SELECT id FROM accounts WHERE read_hash=?').bind(await sha(b.read_key)).first();
      if(!a)return reply(401,{error:'unauthorized'});
      return reply(200,{ok:true},{'Set-Cookie':COOKIE+'='+b.read_key+'; Secure; HttpOnly; SameSite=Strict; Path=/; Max-Age=28800'});
    }
    if(route==='data'&&request.method==='GET'){
      const a=await account(request,env.DB,'read');if(!a)return reply(401,{error:'unauthorized'});
      if(!a.payload)return reply(200,{empty:true,revision:a.revision});
      return reply(200,{payload:JSON.parse(a.payload),revision:a.revision,synced_at:new Date(a.updated_at).toISOString()});
    }
    if(route==='sync-status'&&request.method==='GET'){
      const a=await account(request,env.DB,'write');return a?reply(200,{revision:a.revision,digest:a.digest}):reply(401,{error:'unauthorized'});
    }
    if(route==='data'&&request.method==='PUT'){
      const a=await account(request,env.DB,'write');if(!a)return reply(401,{error:'unauthorized'});
      const b=await body(request);if(!exact(b,['payload','revision'])||!Number.isSafeInteger(b.revision)||b.revision<0)return reply(400,{error:'schema'});
      const p=validate(b.payload),text=JSON.stringify(p),digest=await sha(text);
      if(digest===a.digest)return reply(200,{revision:a.revision,unchanged:true});
      if(b.revision!==a.revision)return reply(409,{error:'revision_conflict',revision:a.revision});
      if(a.payload&&!preserves(JSON.parse(a.payload),p))return reply(409,{error:'history_conflict'});
      const now=Date.now();if(a.updated_at&&now-a.updated_at<30000)return reply(429,{error:'rate_limit'});
      const r=await env.DB.prepare('UPDATE accounts SET payload=?,digest=?,revision=revision+1,updated_at=? WHERE id=? AND revision=?').bind(text,digest,now,a.id,a.revision).run();
      if(!r.meta.changes)return reply(409,{error:'revision_conflict'});
      return reply(200,{revision:a.revision+1});
    }
    return reply(404,{error:'not_found'});
  }catch(e){return reply(['schema','version','sensitive','size','content_type','body','id','date','array','review','identifier','decision','node','trade','number'].includes(e.message)||e instanceof SyntaxError?400:503,{error:'request_rejected'});}
}
