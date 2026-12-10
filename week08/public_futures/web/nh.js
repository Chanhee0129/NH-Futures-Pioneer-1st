'use strict';
// Account values live only in this page's memory. NH secrets are never retained for refresh.
let nhSnapshot=null,nhMode=false,nhAbort=null;
function clearNH(){nhAbort?.abort();nhAbort=null;nhSnapshot=null;nhMode=false;}
function personalNavigation(){
 const personal=accountScope==='personal';
 for(const id of ['desk','compare'])document.getElementById(id).hidden=personal;
 document.querySelector('.view-tabs>a').hidden=personal;
 document.getElementById('disclosure').hidden=personal;
 if(personal){
  view='performance';document.body.classList.add('performance-view');
  document.getElementById('app').dataset.view='performance';
  document.getElementById('view-title').textContent='거래 성과';
  document.getElementById('view-kicker').textContent='PERSONAL PORTFOLIO';
  document.title='Semantic Alpha · 개인 포트폴리오';
  for(const id of ['desk','compare','performance']){document.getElementById(id).classList.toggle('selected',id==='performance');document.getElementById(id).setAttribute('aria-pressed',String(id==='performance'))}
  const u=new URL(location.href);u.searchParams.set('view','performance');history.replaceState(null,'',u.pathname+u.search);
 }
}
function mountNHConnection(){
 const card=document.querySelector('.personal-connect');if(!card||!document.getElementById('personal-login'))return;
 card.insertAdjacentHTML('beforeend',`<div class="connection-methods" role="group" aria-label="계좌 연결 방식"><button id="connect-nh" type="button" class="selected" aria-pressed="true">NH 모의계좌</button><button id="connect-key" type="button" aria-pressed="false">계좌 연동 키</button></div><form id="nh-login" autocomplete="off"><label for="nh-app-key">NH App Key</label><input id="nh-app-key" name="nh-app-key" type="password" autocomplete="off" autocapitalize="none" spellcheck="false" maxlength="2048" required><label for="nh-app-secret">NH App Secret</label><input id="nh-app-secret" name="nh-app-secret" type="password" autocomplete="off" autocapitalize="none" spellcheck="false" maxlength="2048" required><button type="submit">계좌 연결</button></form><p class="nh-security">모의계좌 조회 전용 · 인증정보 저장 안 함</p><p id="nh-status" role="status"></p>`);
 card.insertBefore(document.querySelector('.connection-methods'),document.getElementById('personal-login'));
 function method(nh){document.getElementById('personal-login').hidden=nh;document.getElementById('personal-login-status').hidden=nh;document.getElementById('nh-login').hidden=!nh;document.querySelector('.nh-security').hidden=!nh;document.getElementById('nh-status').textContent='';for(const id of ['connect-nh','connect-key']){const active=(id==='connect-nh')===nh;document.getElementById(id).classList.toggle('selected',active);document.getElementById(id).setAttribute('aria-pressed',String(active))}card.querySelectorAll('input').forEach(x=>x.value='')}
 document.getElementById('connect-nh').onclick=()=>method(true);document.getElementById('connect-key').onclick=()=>{clearNH();method(false)};method(true);
 document.getElementById('nh-login').onsubmit=async e=>{
  e.preventDefault();nhAbort?.abort();const controller=new AbortController();nhAbort=controller;
  const seq=++requestId,form=e.target,status=document.getElementById('nh-status'),button=form.querySelector('button');
  let credentials={appKey:document.getElementById('nh-app-key').value.trim(),appSecret:document.getElementById('nh-app-secret').value.trim()};
  form.reset();button.disabled=true;status.textContent='모의계좌를 조회하고 있습니다.';
  try{
   const pending=fetch('/api/nh/query',{method:'POST',credentials:'omit',cache:'no-store',headers:{'Content-Type':'application/json'},body:JSON.stringify(credentials),signal:AbortSignal.any([controller.signal,AbortSignal.timeout(55000)])});credentials=null;
   const r=await pending,result=await r.json();if(seq!==requestId||accountScope!=='personal')return;
   if(!r.ok||result.data?.mode!=='NH_DEMO_READ_ONLY')throw Error(r.status===429?'LIMIT':'NH_QUERY');
   clearAccountData();nhSnapshot=result.data;nhMode=true;notice('');renderNH();
  }catch(error){if(seq===requestId&&accountScope==='personal'&&status.isConnected)status.textContent=error.message==='LIMIT'?'일일 조회 한도를 초과했습니다. 다음 날 다시 시도해 주세요.':'모의계좌 인증정보 또는 NH 연결 상태를 확인해 주세요.'}
  finally{credentials=null;if(button.isConnected)button.disabled=false;if(nhAbort===controller)nhAbort=null;document.getElementById('refresh').disabled=false}
 };
}
function nhMoney(value,currency='USD'){
 if(value===null||value===undefined)return '미확인';
 return `${value<0?'−':value>0?'+':''}${currency==='USD'?'$':''}${Number(Math.abs(value)).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2})}${currency!=='USD'?' '+esc(currency):''}`;
}
function renderNH(){
 if(!nhSnapshot||accountScope!=='personal')return;
 personalNavigation();const d=nhSnapshot,total=d.cumulative?.total,b=d.balance,positions=d.positions,fills=d.fills;
 const kpi=(label,value,note='',cls='')=>`<article class="perf-kpi ${cls}"><span>${label}</span><strong>${value}</strong>${note?`<small>${note}</small>`:''}</article>`;
 const numeric=(value,currency='USD')=>`<span class="${signClass(value)}">${nhMoney(value,currency)}</span>`;
 const empty=(text)=>`<p class="nh-empty">${text}</p>`;
 const positionsHTML=!positions?empty('보유 포지션 미확인'):positions.items.length?`<div class="nh-records">${positions.items.map(x=>`<article><div><b>${esc(x.symbol||'종목 미확인')}</b> ${['BUY','SELL'].includes(x.direction)?action(x.direction):'<span>방향 미확인</span>'}<small>${esc(x.quantity??'미확인')} 계약</small></div><dl><div><dt>평균 진입가</dt><dd>${x.average_price===null?'미확인':fmt(x.average_price,6)}</dd></div><div><dt>현재가</dt><dd>${x.last_price===null?'미확인':fmt(x.last_price,6)}</dd></div><div><dt>미실현 손익</dt><dd>${numeric(x.unrealized,x.currency||'USD')}</dd></div></dl></article>`).join('')}</div>`:empty(positions.complete?'보유 포지션 없음':'보유 포지션 미확인');
 const fillHTML=!fills?empty('체결 내역 미확인'):fills.items.length?`<div class="nh-records">${fills.items.map(x=>`<article><div><b>${esc(x.symbol||'종목 미확인')}</b> ${['BUY','SELL'].includes(x.direction)?action(x.direction):'<span>방향 미확인</span>'}<small>${esc(x.filled_at||x.order_date||'시각 미확인')}</small></div><dl><div><dt>체결 수량</dt><dd>${esc(x.filled_quantity??'미확인')} 계약</dd></div><div><dt>체결 가격</dt><dd>${x.fill_price===null?'미확인':Number(x.fill_price).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:6})}</dd></div><div><dt>상태</dt><dd>${x.status==='FILLED'?'체결 완료':x.status==='PARTIAL'?'부분 체결':'미확인'}</dd></div></dl></article>`).join('')}</div>`:empty(fills.complete?'조회 가능한 체결 내역 없음':'체결 내역 미확인');
 document.getElementById('updated').textContent=`조회 ${clock(d.as_of)} KST`;document.getElementById('updated').title='NH 모의계좌 조회 시각';
 document.getElementById('content').innerHTML=`<div class="nh-performance"><div class="perf-kpis nh-kpis">${kpi('누적 실현 손익',numeric(total?.realized),'NH 누적 손익 · 비용 전','perf-hero')}${kpi('현재 미실현 손익',numeric(b?.unrealized),'NH 잔고 조회','perf-hero')}${kpi('누적 순손익',numeric(total?.net),'NH 보고 순손익')}${kpi('계좌 평가액',nhMoney(b?.equity).replace(/^\+/,''),'USD 환산')}${kpi('보유 포지션',positions?.complete?`${positions.items.length}<small>종목</small>`:'미확인')}${kpi('누적 거래비용',nhMoney(total?.fees).replace(/^\+/,''),'NH 누적 비용')}</div><section class="panel pad"><h2>보유 포지션</h2>${positionsHTML}${positions&&!positions.complete?empty('일부 기록만 확인되었습니다.'):''}</section><section class="panel pad"><h2>체결 내역</h2>${fillHTML}${fills&&!fills.complete?empty('일부 기록만 확인되었습니다.'):''}</section><details class="panel pad nh-basis"><summary>조회 기준 및 상품별 손익</summary><p>누적 손익은 NH 모의계좌의 누적 손익 조회 응답입니다. 조회 요청 기간: ${esc(d.period.start)} ~ ${esc(d.period.end)}. 체결 내역은 NH가 해당 조회에서 제공한 범위이며 전체 과거 이력을 의미하지 않습니다.</p><p>수익률·승률·MDD는 계산에 필요한 자본 및 전체 거래 이력을 확인할 수 없어 표시하지 않습니다. 새로고침 시 인증정보를 다시 입력합니다.</p>${d.cumulative?.items?.length?`<div class="nh-product-pnl">${d.cumulative.items.map(x=>`<div><b>${esc(x.product||x.name||'상품')}</b><span>실현 ${numeric(x.realized,x.currency||'USD')}</span><span>순손익 ${numeric(x.net,x.currency||'USD')}</span></div>`).join('')}</div>`:''}${d.issues.length?'<p class="warn">일부 조회 항목을 확인하지 못했습니다. 해당 수치는 미확인으로 표시합니다.</p>':''}</details></div>`;
 document.getElementById('app').dataset.ready='true';document.getElementById('refresh').disabled=false;
}
function refreshNH(){
 nhAbort?.abort();nhSnapshot=null;
 accountEmpty('개인 모의계좌를 연결하여 투자 성과를 확인하세요.',true);
 document.getElementById('nh-status').textContent='최신 조회를 위해 인증정보를 다시 입력해 주세요.';
}
window.addEventListener('pagehide',()=>{clearNH();document.querySelectorAll('#nh-login input').forEach(x=>x.value='');if(accountScope==='personal'){clearAccountData();document.getElementById('content').replaceChildren()}});
window.addEventListener('pageshow',event=>{if(event.persisted&&accountScope==='personal')refresh()});
