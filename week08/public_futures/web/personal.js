'use strict';
let accountScope=new URLSearchParams(location.search).get('account')==='personal'?'personal':'team';
let personalSyncedAt=null;
const fragment=new URLSearchParams(location.hash.slice(1));
let incomingReadKey=fragment.get('connect');
if(incomingReadKey){accountScope='personal';history.replaceState(null,'',location.pathname+location.search);}
async function privateRequest(path,options={}){
 return fetch('/api/personal/'+path,{...options,credentials:'same-origin',cache:'no-store',signal:AbortSignal.timeout(20000)});
}
async function connectPersonal(key){
 if(!/^sa_r_[a-f0-9]{64}$/.test(key))throw Error('INVALID_READ_KEY');
 const r=await privateRequest('session',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({read_key:key})});
 if(!r.ok)throw Error('PERSONAL_AUTH');
}
function scopeUI(){
 personalNavigation();
 document.body.dataset.account=accountScope;
 document.getElementById('scope-team').classList.toggle('selected',accountScope==='team');
 document.getElementById('scope-personal').classList.toggle('selected',accountScope==='personal');
 for(const id of ['scope-team','scope-personal'])document.getElementById(id).setAttribute('aria-pressed',String((id==='scope-personal')===(accountScope==='personal')));
 document.getElementById('personal-logout').hidden=accountScope!=='personal';
 document.querySelector('.header-meta').textContent=accountScope==='team'?'TEAM 10 · PUBLIC':'PERSONAL · PRIVATE';
 document.querySelectorAll('a[href="/data/trades.csv"]').forEach(x=>x.hidden=accountScope==='personal');
}
function clearAccountData(){data=null;day=null;chartPoints=[];graphFlowObserver?.disconnect();graphFlowObserver=null;graphExpanded.clear();graphPages.clear();graphNode=null;graphEdgeIds=[];}
function accountEmpty(message,login=false){
 clearAccountData();document.getElementById('date').innerHTML='';updateDatePicker();document.getElementById('updated').textContent=accountScope==='personal'?'개인 계좌 · 비공개':'Team 10 포트폴리오';
 document.getElementById('content').innerHTML=`<section class="panel pad personal-connect"><h2>개인 포트폴리오</h2><p>${esc(message)}</p>${login?'<form id="personal-login"><label for="personal-key">계좌 연동 키</label><input id="personal-key" type="password" autocomplete="off" spellcheck="false" required placeholder="계좌 연동 키 입력"><button type="submit">계좌 연결</button></form><p id="personal-login-status" role="status"></p>':''}</section>`;
 const form=document.getElementById('personal-login');if(form)form.onsubmit=async e=>{e.preventDefault();const input=document.getElementById('personal-key'),key=input.value.trim();input.value='';try{await connectPersonal(key);await refresh()}catch{document.getElementById('personal-login-status').textContent='계좌 연동 키 또는 연결 상태를 확인해 주세요.'}};
 mountNHConnection();
 document.getElementById('app').dataset.ready='true';
}
async function readIncoming(seq){
 scopeUI();
 if(accountScope==='team'){
  try{const remote=await fetch('/api/personal/team?sync='+Date.now()+'-'+seq,{cache:'no-store',credentials:'omit',signal:AbortSignal.timeout(8000)});if(remote.ok){const value=await remote.json();return {payload:value.payload,mark:value.mark,syncAt:value.synced_at}}}catch{}
  const r=await fetch('/data/public.json?sync='+Date.now()+'-'+seq,{cache:'no-store',credentials:'omit',signal:AbortSignal.timeout(20000)});if(!r.ok)throw Error('PUBLIC_FETCH');return {payload:await r.json(),syncAt:null};
 }
 if(incomingReadKey){const key=incomingReadKey;incomingReadKey=null;await connectPersonal(key);}
 const r=await privateRequest('data?sync='+Date.now()+'-'+seq);
 if(r.status===401)throw Error('PERSONAL_AUTH');
 if(!r.ok)throw Error('PERSONAL_FETCH');
 const value=await r.json();if(value.empty)return {payload:null,syncAt:null};
 return {payload:value.payload,syncAt:value.synced_at};
}
function switchAccount(scope){
 if(accountScope===scope)return;
 if(typeof research!=='undefined'){
   if(research.busy()){notice('저장 완료 후 이동하세요.');return}
   research.lock()
 }
 clearNH();portfolio=null;nhView=null;strategyId="ALL";accountScope=scope;view=scope==='personal'?'performance':'desk';requestId++;clearAccountData();day=null;snapshotExplicit=false;snapshotId=null;relation=null;graphNode=null;graphEdgeIds=[];
 document.getElementById('content').innerHTML='<div class="loading">기록을 불러오는 중입니다.</div>';
 const url=new URL(location.href);if(scope==='personal')url.searchParams.set('account','personal');else url.searchParams.delete('account');url.searchParams.delete('snapshot');history.replaceState(null,'',url.pathname+url.search);
 refresh();
}
document.getElementById('scope-team').onclick=()=>switchAccount('team');
document.getElementById('scope-personal').onclick=()=>switchAccount('personal');
document.getElementById('personal-logout').onclick=async()=>{clearNH();requestId++;clearAccountData();try{const r=await privateRequest('session',{method:'DELETE'});if(!r.ok)throw Error();switchAccount('team')}catch{data=null;accountEmpty('로그아웃 요청에 실패했습니다. 연결을 확인한 후 다시 시도해 주세요.')}};
