// Immutable per-page revisions. No access to account tables or trading credentials.
import {verifier} from '../../lib/research-verifier.js';
const reply=(status,body)=>Response.json(body,{status,headers:{'Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff','Vary':'Authorization'}});
const idPattern=/^[a-z0-9-]{1,64}$/;
const token=/^[A-Za-z0-9_.-]{0,48}$/;
const str=(v,n)=>typeof v==='string'&&v.length<=n;
function valid(p){
  if(!p||!idPattern.test(p.id)||typeof p.id!=='string'||!str(p.name,120)||!p.name.trim()||
     !str(p.parent,64)||(p.parent&&(!idPattern.test(p.parent)||p.parent===p.id))||
     !['draft','published','archived','deleted'].includes(p.state)||
     !str(p.strategy,48)||!token.test(p.strategy)||!str(p.version,48)||!token.test(p.version)||
     !str(p.tags,250)||!str(p.description,3000)||!Array.isArray(p.blocks)||p.blocks.length>250)return false;
  return p.blocks.every(b=>{
    if(!b||!['heading','text','list','formula','code','table','image','chart','link','result'].includes(b.type))return false;
    if(['table','chart'].includes(b.type))return Array.isArray(b.rows)&&b.rows.length>0&&b.rows.length<=500&&b.rows.every(r=>Array.isArray(r)&&r.length===b.rows[0].length&&r.length>0&&r.length<=50&&r.every(x=>str(x,5000)));
    if(b.type==='image')return str(b.text,600000)&&/^data:image\/(png|jpeg|webp);base64,[A-Za-z0-9+/]+=*$/.test(b.text);
    return str(b.text,50000);
  });
}
export async function onRequest({request,env}){
  try{
    const url=new URL(request.url), q=url.searchParams, db=env.DB;
    const auth=request.headers.get('Authorization')||'';
    let admin=false;
    if(auth){
      if(url.hostname!=='semantic-alpha.pages.dev'||!/^Bearer [a-f0-9]{64}$/.test(auth))return reply(403,{});
      const digest=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(auth.slice(7)));
      admin=Array.from(new Uint8Array(digest),x=>x.toString(16).padStart(2,'0')).join('')===verifier;
      if(!admin)return reply(403,{});
    }
    if(request.method!=='GET'&&(!admin||request.headers.get('Origin')!==url.origin))return reply(403,{});
    if(request.method==='POST'){
      if(!request.headers.get('Content-Type')?.startsWith('application/json')||Number(request.headers.get('Content-Length'))>850000)return reply(413,{});
      const raw=await request.text();
      if(new TextEncoder().encode(raw).length>850000)return reply(413,{});
      const {page,revision}=JSON.parse(raw);
      if(!valid(page)||!Number.isSafeInteger(revision)||revision<0)return reply(400,{});
      await db.prepare('CREATE TABLE IF NOT EXISTS research_versions(id TEXT, rev INTEGER, updated INTEGER, state TEXT, title TEXT, parent TEXT, doc TEXT, PRIMARY KEY(id,rev))').run();
      const res=await db.prepare('INSERT OR IGNORE INTO research_versions SELECT ?,?,?,?,?,?,? WHERE COALESCE((SELECT MAX(rev) FROM research_versions WHERE id=?),0)=?')
        .bind(page.id,revision+1,Date.now(),page.state,page.name,page.parent,JSON.stringify(page),page.id,revision).run();
      return res.meta.changes?reply(200,{revision:revision+1}):reply(409,{});
    }
    if(request.method!=='GET')return reply(405,{});
    const id=q.get('id');
    if(!id){
      if(!await db.prepare("SELECT name FROM sqlite_master WHERE type='table' AND name='research_versions'").first())return reply(200,{admin,pages:[]});
      const {results}=await db.prepare("SELECT id,rev,updated,title,parent,state FROM research_versions v WHERE rev=(SELECT MAX(rev) FROM research_versions WHERE id=v.id) AND state!='deleted' AND (? OR state='published') ORDER BY updated DESC LIMIT 1000").bind(+admin).all();
      return reply(200,{admin,pages:results});
    }
    if(!idPattern.test(id))return reply(400,{});
    if((q.has('history')||q.has('rev'))&&!admin)return reply(403,{});
    if(q.has('history'))return reply(200,(await db.prepare('SELECT rev,updated FROM research_versions WHERE id=? ORDER BY rev DESC LIMIT 100').bind(id).all()).results);
    const row=await db.prepare('SELECT rev,state,doc FROM research_versions WHERE id=? AND (? IS NULL OR rev=?) ORDER BY rev DESC LIMIT 1').bind(id,q.get('rev'),q.get('rev')).first();
    if(!row||(!admin&&row.state!=='published'))return reply(404,{});
    return reply(200,{revision:row.rev,page:JSON.parse(row.doc)});
  }catch{return reply(503,{error:'unavailable'})}
}
