'use strict';
let snapshotExplicit=false,snapshotId=null,relationZoom=1,relationPan={x:0,y:0};
let graphAsset='ALL',graphFilter='all',graphGrouped=innerWidth<600,graphExpanded=new Set(),graphNode=null,graphEdgeIds=[];
let graphCandidates=true;
let graphPages=new Map();
let flowEnabled=true,flowViewportActive=true,graphFlowObserver=null;
const flowMotionPreference=matchMedia('(prefers-reduced-motion: reduce)');
function syncEdgeFlow(){const svg=document.getElementById('relationship-svg');if(svg){svg.classList.toggle('flow-paused',!flowEnabled||!flowViewportActive||document.hidden);svg.classList.toggle('flow-reduced',flowMotionPreference.matches)}}
document.addEventListener('visibilitychange',syncEdgeFlow);
flowMotionPreference.addEventListener?.('change',syncEdgeFlow);
const historyClock=t=>t?new Date(t).toLocaleString('ko-KR',{timeZone:'Asia/Seoul',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false}):'미확인';
const historyKinds={INITIAL:'최초 판단',RETRY:'재판단',ADMIN:'관리자 실행 전 판단'};
const signed=v=>v===null||v===undefined?'미확인':v>0?'+'+v:String(v);
function snapshots(){return data.history.filter(h=>h.date===day)}
function currentSnapshot(){const rows=snapshots();let h=snapshotExplicit?rows.find(x=>x.id===snapshotId):null;if(!h){const entry=data.trades.find(t=>t.asset===asset&&t.entry_at.slice(0,10)===day);const before=entry?rows.filter(x=>x.recorded_at<=entry.entry_at):rows;h=before.at(-1)||rows.at(-1)}snapshotId=h?.id||null;return h}
function snapshotDecision(a=asset,strategy='per_product'){const rows=currentSnapshot()?.decisions.filter(d=>d.asset===a)||[];return rows.find(d=>d.strategy===strategy)||(rows.length===1?rows[0]:undefined)}
function historicalRelations(){const h=currentSnapshot(),d=snapshotDecision();const basis=d?.preserved?snapshots().find(x=>x.cutoff===d.basis_cutoff):h;return basis?.relations.filter(r=>r.asset===asset)||[]}
function historyPanel(){const h=currentSnapshot(),rows=snapshots(),i=data.dates.indexOf(day);return `<section class="history-bar panel compact-history"><div class="date-navigation"><button id="day-prev" ${i===0?'disabled':''} aria-label="이전 거래일">←</button><b>${day}</b><button id="day-next" ${i===data.dates.length-1?'disabled':''} aria-label="다음 거래일">→</button><button id="share-history">공유</button></div><details class="judgment-history"><summary>${h?.strategy_id?strategyNames[h.strategy_id]+' · ':''}판단 이력${h?' · '+historyClock(h.cutoff).split('. ').at(-1):' · 기록 없음'}</summary><label class="snapshot-label">기준 시각<select id="snapshot" ${rows.length?'':'disabled'}>${rows.length?rows.map(x=>`<option value="${x.id}" ${x.id===h?.id?'selected':''}>${historyClock(x.cutoff)} · ${historyKinds[x.kind]}</option>`).join(''):'<option>신규 판단 기록 없음</option>'}</select></label><p>${h?`입력 기준 ${historyClock(h.cutoff)} · 저장 ${historyClock(h.recorded_at)} KST. 기본 화면은 해당 상품의 실행 전 최종 기록입니다. 정책 버전 ${esc(h.policy_version)}.`:'이 날짜에는 신규 판단 스냅샷이 없습니다.'}</p></details><span id="share-status" role="status"></span></section>`}
function networkRecord(){const h=currentSnapshot();return data.networks?.find(n=>n.id===h?.network_id)||null}
function networkAssets(){return [...new Set((networkRecord()?.relations||[]).map(r=>r.asset))].sort()}
function networkHistory(r){const h=currentSnapshot(),d=snapshotDecision(r.asset);const basis=d?.preserved?snapshots().find(x=>x.cutoff===d.basis_cutoff):h;return basis?.relations.find(x=>x.id===r.id)}
function networkRows(filtered=true){const rows=(networkRecord()?.relations||[]).filter(r=>graphAsset==='ALL'||r.asset===graphAsset);return !filtered?rows:rows.filter(r=>graphFilter==='selected'?r.selection==='SELECTED':graphFilter==='valid'?r.valid:true)}
function storedThesis(a){const h=currentSnapshot();return data.explanations?.filter(x=>x.snapshot_id===h?.id&&x.asset===a&&x.strategy===snapshotDecision(a)?.strategy).sort((a,b)=>b.generated_at.localeCompare(a.generated_at))[0]}
function thesisFor(a){const h=currentSnapshot(),d=snapshotDecision(a),x=storedThesis(a);
 if(x)return x.text;
 if(!h||!d)return '해당 날짜·상품의 신규 투자 가설은 미확인입니다. 확인된 체결 기록은 Execution에서 볼 수 있습니다.';
 return `자동 설명이 없어 저장된 판단을 표시합니다. ${a} · ${labels[d.action]||d.action} · 순표 ${signed(d.votes)}. ${d.reason}.`}
function thesisHeadline(a){const x=storedThesis(a),h=currentSnapshot(),d=snapshotDecision(a);if(d?.action==='INACTIVE')return `${a}: ${d.reason}. 종료된 관계를 새로운 후보로 대체하지 않으며 신규 진입하지 않습니다. 사전 경제적 평가는 상세 기록에서 확인할 수 있습니다.`;if(!x||!d)return thesisFor(a);const basis=d.preserved?snapshots().find(h=>h.cutoff===d.basis_cutoff):h;const premises=(basis?.relations||[]).filter(r=>d.selected.includes(r.id)&&r.summary_verified).map(r=>r.summary.split('. ')[0].replace(/\.$/,''));const summary=premises.length?'사전 평가: '+premises.join('. ')+'. ':'경제적 관계 요약은 미확인입니다. ';return summary+`${a} ${labels[d.action]} · 순표 ${signed(d.votes)}. `+(d.preserved?`${historyClock(d.basis_cutoff)}의 최초 판단을 유지했습니다.`:d.action==='UNDETERMINED'?d.reason+'.':x.evidence.map(e=>e.relation+' '+(e.vote===null?'입력 미확인':e.vote>0?'매수 1표':e.vote<0?'매도 1표':'0표')).join(' · ')+'.')}
function thesisPanel(){const assets=graphAsset==='ALL'?(networkAssets().length?networkAssets():deskAssets()):[graphAsset];return `<section class="panel pad thesis" id="investment-thesis"><h2>Investment Thesis</h2><div class="thesis-grid">${assets.map(a=>`<article><h3>${a} ${action(snapshotDecision(a)?.action)}</h3><p class="thesis-text">${esc(thesisHeadline(a))}</p><details><summary>전체 근거·기록 시각</summary>${thesisProvenance(a)}</details></article>`).join('')}</div></section>`}
function thesisProvenance(a){const x=storedThesis(a),h=currentSnapshot(),d=snapshotDecision(a);if(!x)return '<p>저장된 자동 설명 없음 · 기존 판단 기록 표시</p>';return `<p class="full-thesis">${esc(x.text)}</p><p>확정된 기록의 규칙 기반 설명 · LLM 원문과 구분<br>판단 ${historyClock(d?.basis_cutoff||h?.cutoff)} KST<br>사전 평가 동결 ${historyClock(x.frozen_at)} KST<br>설명 저장 ${historyClock(x.generated_at)} KST</p>${x.evidence.map(r=>`<p>${esc(r.relation)} · 원평가 ${historyClock(r.evaluated_at)} KST · 관계 표 ${signed(r.vote)}${r.llm_sign&&r.statistical_sign!==(r.llm_sign==='positive'?1:-1)?'<br>LLM 설명 부호와 통계 부호가 다릅니다. 실제 방향은 저장된 통계 부호로 계산했습니다.':''}</p>`).join('')}<p>원본 LLM 입력·출력과 당일 관측값은 로컬에 보존합니다. 통계적 선행 관계는 검증된 인과관계가 아닙니다.</p>`}
function selectionLabel(r){return r.selection==='SELECTED'?'최종 선정':r.selection==='RANK_EXCLUDED'?'유효 후보 · 순위 제외':r.selection==='TEST_EXCLUDED'?'검증 제외':'기타 유효 후보'}
function networkFilters(){return `<div class="network-filters"><label>상품<select id="network-asset" aria-label="관계 그래프 상품"><option value="ALL" ${graphAsset==='ALL'?'selected':''}>전체 상품</option>${[...new Set([...deskAssets(),...networkAssets()])].map(a=>`<option value="${a}" ${graphAsset===a?'selected':''}>${a}</option>`).join('')}</select></label><label>관계<select id="network-filter" aria-label="관계 범위">${[['all','전체 후보'],['valid','유효 후보'],['selected','최종 선정']].map(([v,t])=>`<option value="${v}" ${graphFilter===v?'selected':''}>${t}</option>`).join('')}</select></label><button id="network-group" aria-pressed="${graphGrouped}">${graphCandidates&&graphFilter==='all'?'선행 묶음 접기':graphGrouped?'개별 계약 펼치기':'경제 주제별 묶기'}</button><button id="network-candidate-nodes" aria-pressed="${graphCandidates}">${graphCandidates?'경제 이벤트 보기':'후보 '+networkRows().length+'개를 노드로'}</button></div>`}
function relationPanel(){const n=networkRecord(),rows=networkRows(),unfiltered=networkRows(false),selected=unfiltered.filter(r=>r.selection==='SELECTED');
 if(!rows.some(r=>r.id===relation))relation=rows.find(r=>r.asset===asset&&r.selection==='SELECTED')?.id||rows.find(r=>r.selection==='SELECTED')?.id||rows[0]?.id||null;
 const r=rows.find(r=>r.id===relation),c=n?.counts;
 return `<section class="panel pad network-panel" id="relationship-panel"><div class="network-heading"><div><p class="eyebrow">02 · RELATIONSHIP NETWORK</p><h2>관계 우선순위</h2></div><span class="flow-record-label">기록 경로 · 방향 표시</span></div>${networkFilters()}${!n?`<div class="empty"><p>이 날짜의 신규 판단 기록이 없습니다.</p>${data.history.some(h=>h.date<day)?`<button id="last-record" data-day="${data.history.filter(h=>h.date<day).at(-1).date}">최근 판단 보기 · ${data.history.filter(h=>h.date<day).at(-1).date.slice(5)}</button>`:''}</div>`:`<div class="network-stats"><div><small>실제 탐색 관계</small><strong id="network-count-all">${unfiltered.length}</strong></div><div><small>유효 후보</small><strong id="network-count-valid">${unfiltered.filter(r=>r.valid).length}</strong></div><div><small>최종 선정</small><strong id="network-count-selected">${selected.length}</strong></div></div><div class="network-summary"><span id="network-visible-count">${graphCandidates&&graphFilter==='all'?'선행 탐색 '+n.nodes.filter(x=>x.kind==='EVENT').length+'개 · ':''}관계 ${rows.length}개 ${rows.length>18?'· 선정 관계 고정 · 후보 12개씩 표시 ':''}· 선물 ${new Set(rows.map(r=>r.asset)).size}개</span></div><details class="network-record-scope"><summary>탐색 범위와 동결 시점</summary><p class="network-scope">${n.scope==='LINKED_RESEARCH'?`사전 검사 ${c.stationarity_tested}개 → 정상성 통과 ${c.stationarity_pass}개 → 방향성 ${c.tested_pairs}쌍 · 시차별 검정 ${c.lag_tests}개 (${c.lag_tests-c.lag_success}개 계산 제외)`:esc(n.scope_note)}<br>연구 ${n.training_start||'미확인'}~${n.training_end||'미확인'} · 후보 동결 ${historyClock(n.frozen_at)} KST.</p></details><div class="network-decisions">${[...new Set(unfiltered.map(r=>r.asset))].sort().map(a=>{const d=snapshotDecision(a);return `<span><b>${a}</b> ${action(d?.action)} 순표 ${signed(d?.votes)}${d?.preserved?' · 최초 근거 유지':''}</span>`}).join('')}</div><div class="network-workspace"><div class="network-visual"><div class="network-legend"><span class="buy-direction">매수 기여</span><span class="sell-direction">매도 기여</span><span class="neutral-direction">중립 / 미확인</span><span class="excluded">제외 후보</span></div><div id="relation-canvas" class="relation-canvas"></div><div class="network-toolbar">${rows.length>18?`<select id="candidate-page" aria-label="후보 묶음">${rows.filter(r=>r.selection!=='SELECTED').filter((_,i)=>i%12===0).map((r,i)=>`<option value="${r.id}">후보 ${i*12+1}–${Math.min((i+1)*12,rows.length-selected.length)}</option>`).join('')}</select>`:''}<div class="network-view-controls" role="group" aria-label="관계 그래프 보기"><button id="relation-in" type="button" aria-label="관계 그래프 확대" title="확대">＋</button><button id="relation-out" type="button" aria-label="관계 그래프 축소" title="축소">−</button><button id="relation-reset" type="button" aria-label="관계 그래프 전체 보기" title="전체 보기"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M6 2H2v4M10 2h4v4M2 10v4h4M14 10v4h-4"/></svg><span>전체 보기</span></button></div></div><details class="network-method"><summary>중요도 표현 기준</summary><p class="priority-disclosure">중요도 / 우선순위 시각화 · 학습된 attention weight가 아닙니다. 선 굵기는 상품 내 순위, 밝기는 저장된 LLM 점수, 노드 크기는 실제 연결 수를 반영합니다. 제외 후보는 회색 점선이며 최종 판단에 기여하지 않습니다. 선의 ±는 통계·상품 연결 부호이며, 색은 당시 표의 방향입니다.</p></details><details class="network-candidates"><summary>선정·제외된 후보 ${unfiltered.length}개</summary><div class="relations">${unfiltered.map(x=>`<button data-relation="${x.id}" class="${x.id===relation?'selected':''}" aria-pressed="${x.id===relation}">${x.id} · ${selectionLabel(x)}</button>`).join('')}</div><p>유효한 관계도 최종 순위에서 제외될 수 있습니다. 선정되지 않은 표는 최종 판단에 합산하지 않습니다. 실제 기록에 없는 탈락 관계나 상품 연결은 만들지 않습니다.</p></details></div><div class="evidence-block" id="relation-evidence">${r?networkEvidence(r):'<p>이 필터에 해당하는 후보 기록이 없습니다.</p>'}</div></div>${networkScreening(n)}`}</section>`}
function networkEvidence(r){const n=networkRecord(),v=networkHistory(r),d=snapshotDecision(r.asset),node=n.nodes.find(x=>x.id===graphNode),related=node?networkRows().filter(x=>[x.leader_id,x.follower_id,x.future_id].includes(node.id)):[];
 if(node&&!related.length)return `<p class="eyebrow">03 · EVIDENCE</p><div class="network-node-detail"><b>${esc(node.label)}</b><small>${node.id}</small></div><h3>사전 탐색 후보 · 연결 기록 없음</h3><p class="network-state is-excluded">${node.screening==='INSUFFICIENT_HISTORY'?'연속 관측 부족':node.screening==='CONSTANT'?'상수 시계열':node.screening==='PASS'?'현재 필터에 연결 없음':'검사 제외'}</p><p class="contribution">최종 판단 기여 없음. 검정하지 않은 선행·후행 또는 선물 연결은 표시하지 않습니다.</p>`;

 return `<p class="eyebrow">03 · EVIDENCE</p>${node?`<div class="network-node-detail"><b>${esc(node.label)}</b><small>${node.id} · ${node.kind==='FUTURE'?'상품':'동일 계약'} 연결 ${related.length}개</small><div class="relations">${related.map(x=>`<button data-relation="${x.id}" class="${x.id===relation?'selected':''}">${x.id}</button>`).join('')}</div></div>`:''}<h3>${r.id} · ${esc(v?.leader||'선행 이벤트')} → ${esc(v?.follower||'후행 이벤트')} → ${r.asset}</h3><p class="network-state ${r.selection==='SELECTED'?'is-final':'is-excluded'}">${selectionLabel(r)}${r.selection==='SELECTED'?' · 최종 판단 대상':' · 실제 거래 근거에 미포함'}</p><details class="selection-basis"><summary>선정 기준·근거 시각</summary><p>${esc(r.selection_reason)}<br>${historyClock(d?.basis_cutoff||currentSnapshot().cutoff)} KST${d?.preserved?' · 최초 판단 유지':''}</p></details>${priorityEvidence(r)}<div class="vote-row"><div>통계 부호<strong>${signed(r.statistical_sign)}</strong></div><div>상품 연결<strong>${signed(r.mapping_sign)}</strong></div><div>당시 관계 표<strong>${signed(v?.vote)}</strong></div></div><div class="explain"><p class="eyebrow">LLM이 관계를 평가한 근거</p><p>${esc(v?.summary||'검수된 당시 경제적 설명 미확인')}</p></div><p class="explain-note">관계 강도 ${esc(v?.strength||'미확인')} · 통계 순위 ${r.statistical_rank} → LLM 전체 ${r.global_rank??'미확인'}위 · 상품 내 ${r.product_rank??'미확인'}위<br>LLM 설명 부호 ${v?.llm_sign==='negative'?'음(-)':v?.llm_sign==='positive'?'양(+)':'미확인'} · 방향 계산에는 저장된 통계 부호 사용</p><details><summary>통계적 판단과 시차 검정</summary><p>${esc(v?.statistical_evidence||'통계 순위와 부호만 공개합니다.')} 시차 ${r.lag}가 보존되었습니다. 정상성·회귀 계산 통과는 유의성이나 인과관계의 입증이 아닙니다.</p><div class="lag-tests">${r.tests.map(t=>`<div class="${t.retained?'retained':t.status!=='OK'?'failed':''}"><b>시차 ${t.lag}</b><span>${t.retained?'보존된 시차':t.status==='OK'?'계산 성공 · 미채택':t.status==='INSUFFICIENT_OBSERVATIONS'?'관측 부족 · 계산 제외':'계산 제외'}</span></div>`).join('')||'<p>시차별 원본 검정 기록 미확인</p>'}</div><p>LLM 경제적 강도를 먼저 정렬하고 동률은 통계 순위로 정렬했습니다. 관계별 표는 관측 변화 부호 × 통계 부호 × 상품 연결 부호입니다.</p><p>${esc(currentSnapshot().comparison)}</p></details><details><summary>관계 형성·붕괴 조건과 당시 충족 여부</summary><p>${esc(v?.formation||'미확인')}</p><p>${esc(v?.breakdown||'미확인')}</p><p>입력 조건: ${esc(v?.condition_met||'미확인')}<br>경제 조건: ${esc(v?.economic_condition_met||'미확인')}</p>${(v?.inputs||[]).map(x=>`<div class="condition-row"><span>${esc(x.label)}</span><b>${esc(x.status)}</b><small>${historyClock(x.at)} KST</small></div>`).join('')}</details><details><summary>독립 근거 검토와 해석의 한계</summary><div class="caveat">${esc(v?.caveat||'미확인')}</div>${reviewEvidence(r)}</details><details><summary>이벤트 식별 및 기록 범위</summary><p>선행 ${r.leader_id}<br>후행 ${r.follower_id}<br>${esc(n.identity_basis)}</p><p>${esc(n.scope_note)}</p></details>`}
function networkScreening(n){const excluded=n.nodes.filter(x=>x.kind==='EVENT'&&!x.roles.length),groups=[...new Set(excluded.map(x=>x.family))].sort();return `<details class="network-screening"><summary>연결 이전의 사전 검사 · 제외 이벤트 ${excluded.length}개</summary><p>전체 메타데이터 ${n.counts.metadata_screened??'미확인'}개 중 사전 필터 통과 ${n.counts.precheck_pass??'미확인'}개가 정상성 검사에 들어갔습니다. 아래는 검정 결과가 저장됐지만 방향성 관계 탐색에 들어가지 못한 개별 계약입니다. 검사하지 않은 연결은 표시하지 않습니다.</p>${groups.map(f=>{const nodes=excluded.filter(x=>x.family===f);return `<details class="screening-group"><summary>${esc(nodes[0].label)} · ${nodes.length}개 계약</summary><div class="screening-items">${nodes.map(x=>`<div><code>${x.id}</code><span>${x.screening==='INSUFFICIENT_HISTORY'?'연속 관측 부족':x.screening==='CONSTANT'?'상수 시계열':x.screening==='PASS'?'검사 통과 · 연결 기록 없음':'검사 제외'}</span></div>`).join('')}</div></details>`}).join('')}<p>계약 원문·시장 식별자·확률·시계열은 비공개입니다. 동일 경제 주제 안의 다른 계약은 각각 고유 ID로 보존합니다.</p></details>`}
function reviewEvidence(r){const rows=data.reviews.filter(v=>v.date===day&&v.asset===r.asset);return rows.map(v=>{const c=v.comparisons.find(c=>c.id===r.id);return `<p>판단과 별도인 사후 설명 검토 · 요청 기록 ${historyClock(v.requested_at)} KST · 완료 시각 미확인.<br>${esc(v.summary)}${c?`<br>선행→후행 부호 ${c.leader_sign==='MATCH'?'일치':'충돌/미확인'} · 후행→상품 부호 ${c.mapping_sign==='MATCH'?'일치':'충돌/미확인'}`:''}</p>`}).join('')||'<p>이 날짜·상품의 독립 검토 기록은 미확인입니다.</p>'}
function decisionPanel(){const h=currentSnapshot(),d=snapshotDecision(),rows=historicalRelations().filter(r=>d?.selected.includes(r.id));return `<section class="panel pad"><p class="eyebrow">04 · DECISION</p><h2>${asset} · 전략 판단과 실행 구분</h2><div class="decision-result">${action(d?.action)}<b>순표 ${signed(d?.votes)}</b><span>${esc(d?.reason||'신규 판단 기록 없음')}${d?.preserved?' · 최초 판단 유지':''}</span></div><p class="explain-note">${rows.map(r=>`${r.id}: ${signed(r.vote)} (${r.status})`).join(' · ')||'관계별 표 기록 없음'}</p>${d?.preserved?`<p class="explain-note">${historyClock(d.basis_cutoff)}의 판단을 유지한 기록입니다. 재수집 시각 ${historyClock(h.cutoff)}의 관측 표를 새로운 최종 신호로 채택하지 않았습니다.</p>`:''}<details><summary>판단·정책 변경 이력</summary>${snapshots().map(x=>{const q=x.decisions.find(d=>d.asset===asset&&d.strategy!=='global');return `<div class="decision-history"><time>${historyClock(x.cutoff)}</time><span>${historyKinds[x.kind]} · ${labels[q?.action]||'미확인'} · 순표 ${signed(q?.votes)}</span><small>저장 ${historyClock(x.recorded_at)} · 정책 ${esc(x.policy_version)}</small></div>`}).join('')||'<p>신규 판단 이력 없음</p>'}${data.policy_history.filter(p=>p.date<=day).map(p=>`<p><b>${p.date} · ${esc(p.version)}</b><br>${esc(p.summary)}</p>`).join('')}<p>정확한 과거 코드 배포 시각·전체 설정 스냅샷이 없는 항목은 미확인으로 남깁니다.</p></details></section>`}
function executionSummary(){const rows=data.trades.filter(t=>t.asset===asset&&t.entry_at.slice(0,10)<=day),closed=rows.filter(t=>t.exit_at&&t.exit_at.slice(0,10)<=day),today=closed.filter(t=>t.exit_at.slice(0,10)===day),held=rows.filter(t=>!t.exit_at||t.exit_at.slice(0,10)>day);return `<section class="panel pad"><p class="eyebrow">05 · EXECUTION</p><h2>${asset} · 실제 모의체결 결과</h2><div class="execution-metrics"><div><small>당일 실현 · 비용 전</small><b>${usd(today.reduce((s,t)=>s+t.gross_usd,0))}</b></div><div><small>누적 실현 · 비용 전</small><b>${usd(closed.reduce((s,t)=>s+t.gross_usd,0))}</b></div><div><small>선택일 종료 보유</small><b>${held.reduce((s,t)=>s+t.quantity,0)}계약</b></div><div><small>미실현 평가손익</small><b>${held.length?'미확인':'보유 없음'}</b></div></div><p class="explain-note">미실현 손익은 공개 가능한 당시 평가가격이 없어 계산하지 않습니다. 판단 시각 선택은 전략 근거를 바꾸며, 체결·손익은 선택일 종료까지의 기록입니다.</p></section>`}
function bindHistory(){const move=n=>{const i=data.dates.indexOf(day)+n;if(i>=0&&i<data.dates.length){day=data.dates[i];$('date').value=day;snapshotExplicit=false;snapshotId=null;relation=null;relationZoom=1;chartWindow=1;chartOffset=0;render()}};
 $('day-prev').onclick=()=>move(-1);$('day-next').onclick=()=>move(1);$('snapshot').onchange=e=>{snapshotExplicit=true;snapshotId=e.target.value;relation=null;relationZoom=1;relationPan={x:0,y:0};render()};
 $('share-history').onclick=async()=>{try{await navigator.clipboard.writeText(location.href);$('share-status').textContent='현재 날짜·상품·판단 시각의 주소를 복사했습니다.'}catch{$('share-status').textContent='주소창의 URL을 복사하면 같은 화면을 공유할 수 있습니다.'}};
 bindNetwork();}

function priorityStyle(r){
 const v=networkHistory(r)?.vote,selected=r.selection==='SELECTED';
 const color=selected?(v>0?'#65e0b0':v<0?'#ff8e83':v===0?'#d9c584':'#bca9ef'):'#8d969e';
 const rank=r.product_rank,ranked=Number.isInteger(rank)&&rank>0,thickness=ranked?(rank===1?4.8:rank===2?3.8:rank<=4?2.5:1.6):(selected?3.8:1.6);
 const alpha=Number.isInteger(r.llm_score)?[.30,.44,.62,.80][r.llm_score]:(ranked?Math.max(.30,.84-.08*(rank-1)):selected?.90:.40);
 return {color,width:thickness,opacity:selected?Math.min(1,alpha+.18):alpha,dash:!selected&&r.selection.includes('EXCLUDED')?'5 6':'',selected};
}
function contribution(r){const h=networkHistory(r),v=h?.vote,d=snapshotDecision(r.asset);
 if(r.selection!=='SELECTED')return '최종 순표 기여 없음 · 제외 후보의 관측 표를 거래 근거로 합산하지 않았습니다.';
 if(v===null||v===undefined)return '선정 관계이나 당시 입력이 미확인이라 유효한 방향 기여를 계산하지 못했습니다.';
 if(h?.status==='종료 관계 제외')return '계약 종료로 당일 방향 계산에서 제외했습니다. 사전 선정 순위와 당일 매매 기여는 구분합니다.';
 return `${v>0?'매수 +1':v<0?'매도 −1':'중립 0'}표로 ${r.asset} 순표 ${signed(d?.votes)} · ${labels[d?.action]||'미확인'} 판단에 반영${d?.preserved?' (최초 근거 유지)':''}.`;
}
function priorityEvidence(r){const members=graphEdgeIds.length>1?networkRows().filter(x=>graphEdgeIds.includes(x.id)):[];
 return `${members.length?`<div class="network-node-detail"><b>공유 연결 · ${members.length}개 관계</b><div class="relations">${members.map(x=>`<button data-relation="${x.id}" class="${x.id===relation?'selected':''}">${x.id}</button>`).join('')}</div></div>`:''}<div class="priority-grid"><div><small>통계 순위</small><b>${r.statistical_rank??'—'}위</b><span>${currentSnapshot()?.strategy_id==='MIDPOINT'?'Granger 검정':'원수치 비공개'}</span></div><div><small>LLM 경제적 강도</small><b>${r.llm_score===null?'미확인':r.llm_score+' / 3'}</b></div><div><small>최종 우선순위</small><b>상품 내 ${r.product_rank??'미확인'}위</b><span>전체 ${r.global_rank??'미확인'}위</span></div></div><p class="contribution" style="border-color:${priorityStyle(r).color}">${esc(contribution(r))}</p>`;
}
function resetNetworkView(){relationZoom=1;relationPan={x:0,y:0};graphNode=null;graphEdgeIds=[]}
function refreshNetwork(){const panel=$('relationship-panel');if(!panel)return;const top=panel.getBoundingClientRect().top;panel.outerHTML=relationPanel();bindNetwork();remember();const now=$('relationship-panel').getBoundingClientRect().top;if(Math.abs(top-now)>2)scrollBy(0,now-top)}
function bindNetwork(){
 const pages=$('candidate-page');
 if(pages){
  const ix=networkRows().filter(r=>r.selection!=='SELECTED').findIndex(r=>r.id===relation);
  pages.selectedIndex=Math.max(0,Math.floor(ix/12));
  pages.onchange=()=>{relation=pages.value;graphNode=null;graphEdgeIds=[];refreshNetwork()}
 }
 const product=$('network-asset');if(!product)return;if($('last-record'))$('last-record').onclick=e=>{day=e.currentTarget.dataset.day;$('date').value=day;snapshotExplicit=false;relation=null;resetNetworkView();render()};
 product.onchange=e=>{graphAsset=e.target.value;resetNetworkView();relation=null;if(graphAsset!=='ALL'&&networkAssets().includes(graphAsset))asset=graphAsset;render()};
 $('network-filter').onchange=e=>{graphFilter=e.target.value;resetNetworkView();relation=null;refreshNetwork()};
 $('network-candidate-nodes').onclick=()=>{graphCandidates=!graphCandidates;resetNetworkView();refreshNetwork()};
 $('network-group').onclick=()=>{if(graphCandidates&&graphFilter==='all'){graphExpanded.clear();graphPages.clear();resetNetworkView();refreshNetwork();return}graphGrouped=!graphGrouped;graphExpanded.clear();resetNetworkView();refreshNetwork()};
 $('relationship-panel').querySelectorAll('[data-relation]').forEach(b=>b.onclick=()=>{relation=b.dataset.relation;graphNode=null;if(!b.closest('.network-node-detail'))graphEdgeIds=[];if(!networkRows().some(r=>r.id===relation))graphFilter='all';refreshNetwork()});
 if(!$('relation-in'))return;
 const zoom=v=>{relationZoom=Math.min(4,Math.max(.7,v));drawRelationship()};
 $('relation-in').onclick=()=>zoom(relationZoom+.4);$('relation-out').onclick=()=>zoom(relationZoom-.4);
 $('relation-reset').onclick=()=>{resetNetworkView();drawRelationship()};drawRelationship();
}
function drawRelationship(){
 const el=$('relation-canvas'),n=networkRecord();if(!el||!n)return;
 const allRows=networkRows(),pinned=allRows.filter(r=>r.selection==='SELECTED'),rest=allRows.filter(r=>r.selection!=='SELECTED');
 const ix=Math.max(0,rest.findIndex(r=>r.id===relation)),pageStart=Math.floor(ix/12)*12;
 const rs=allRows.length>18?[...pinned,...rest.slice(pageStart,pageStart+12)]:allRows;if(!rs.length){el.innerHTML='<div class="empty">해당 범위의 관계 기록이 없습니다.</div>';return}
 const focusIds=graphNode?rs.filter(r=>[r.leader_id,r.follower_id,r.future_id].includes(graphNode)).map(r=>r.id):graphEdgeIds;
 const ids=new Set(rs.flatMap(r=>graphCandidates?[r.leader_id,r.future_id]:[r.leader_id,r.follower_id,r.future_id])),incoming=new Set(graphCandidates?[]:rs.map(r=>r.follower_id));
 const universe=graphCandidates&&graphFilter==='all',original=n.nodes.filter(x=>ids.has(x.id)||(universe&&x.kind==='EVENT')),degree=id=>rs.filter(r=>[r.leader_id,r.follower_id,r.future_id].includes(id)).length;
 const groups=new Map(),mapping=new Map();
 for(const node of original){const tier=node.kind==='FUTURE'?2:incoming.has(node.id)?1:0;const key=(graphGrouped||universe)&&tier===0?'G-'+node.family+'-'+tier:node.id;
  if(!groups.has(key))groups.set(key,{id:key,label:node.label,tier,members:[]});groups.get(key).members.push(node)}
 let nodes=[];
 for(const g of groups.values()){
  if(universe&&g.tier===0&&graphExpanded.has(g.id)&&g.members.length>12){
   const linked=g.members.filter(x=>rs.some(r=>r.leader_id===x.id)),rest=g.members.filter(x=>!linked.includes(x)),pages=Math.max(1,Math.ceil(rest.length/12)),page=(graphPages.get(g.id)||0)%pages,shown=[...linked,...rest.slice(page*12,page*12+12)];
   for(const child of shown){nodes.push({...child,tier:0,members:[child],group:false});mapping.set(child.id,child.id)}
   nodes.push({id:'P-'+g.id,kind:'PAGE',tier:0,label:'다음 후보 · '+(page+1)+' / '+pages,members:[],group:false,groupId:g.id,pages,remaining:rest.length});
  }else if(g.members.length===1||graphExpanded.has(g.id)){for(const child of g.members){nodes.push({...child,tier:g.tier,members:[child],group:false});mapping.set(child.id,child.id)}}
  else{nodes.push({...g,kind:'GROUP',group:true,universe});g.members.forEach(x=>mapping.set(x.id,g.id))}
 }

 if(graphCandidates)for(const r of rs){const follower=n.nodes.find(x=>x.id===r.follower_id),id='C-'+r.id;nodes.push({id,kind:'CANDIDATE',tier:1,label:r.id+' · '+follower.label,followerLabel:follower.label,members:[],group:false,relation:r});mapping.set(id,id)}
 const mobile=el.clientWidth<550,w=mobile?460:900,counts=[0,1,2].map(t=>nodes.filter(x=>x.tier===t).length),byId=new Map();
 const columns=[0,1,2].map(t=>nodes.filter(x=>x.tier===t).sort((a,b)=>a.label.localeCompare(b.label,'ko')||a.id.localeCompare(b.id)));
 if(mobile){
  // Layout-only crossing reduction. Selected paths take precedence; no investment score is created.
  const routes=new Map();
  for(const r of rs)for(const [a,b] of [[r.leader_id,graphCandidates?'C-'+r.id:r.follower_id],[graphCandidates?'C-'+r.id:r.follower_id,r.future_id]]){
   const from=mapping.get(a),to=mapping.get(b),key=from+'>'+to;
   if(!routes.has(key))routes.set(key,{from,to,selected:false});if(r.selection==='SELECTED')routes.get(key).selected=true;
  }
  const crossings=()=>{const pos=new Map(columns.flatMap((c,t)=>c.map((n,i)=>[n.id,{t,i}]))),links=[...routes.values()].filter(e=>pos.get(e.to).t===pos.get(e.from).t+1);let selected=0,total=0;
   for(let i=0;i<links.length;i++)for(let j=i+1;j<links.length;j++){const a=links[i],b=links[j],af=pos.get(a.from),at=pos.get(a.to),bf=pos.get(b.from),bt=pos.get(b.to);
    if(af.t===bf.t&&(af.i-bf.i)*(at.i-bt.i)<0){total++;if(a.selected&&b.selected)selected++}}
   return [selected,total]};
  let best=crossings();
  for(let pass=0;pass<6;pass++){let changed=false;for(const column of columns)for(let i=0;i<column.length-1;i++){
   [column[i],column[i+1]]=[column[i+1],column[i]];const next=crossings();
   if(next[0]<best[0]||(next[0]===best[0]&&next[1]<best[1])){best=next;changed=true}else [column[i],column[i+1]]=[column[i+1],column[i]];
  }if(!changed)break}
 }
 for(const x of nodes){x.degree=x.kind==='CANDIDATE'?1:rs.filter(r=>[r.leader_id,r.follower_id,r.future_id].some(k=>x.members.some(m=>m.id===k))).length;
  x.width=(mobile?[120,120,70]:[190,196,162])[x.tier];x.height=x.kind==='CANDIDATE'?64:(mobile||universe?64:57)+Math.min(x.degree,12)*1.6;}
 const columnHeights=columns.map(c=>c.reduce((s,x)=>s+x.height,0)+Math.max(0,c.length-1)*12),h=mobile?Math.max(...columnHeights)+58:Math.max(460,Math.max(...counts)*82+76);
 for(let tier=0;tier<3;tier++){
  const list=columns[tier];let top=46+(h-58-columnHeights[tier])/2;
  list.forEach((x,i)=>{
   if(mobile){x.x=[10,202,380][tier];x.y=top;top+=x.height+12}
   else{x.x=[20,351,707][tier];x.y=46+(h-95)*(i+.5)/list.length-x.height/2}byId.set(x.id,x)})
 }
 const links=new Map();
 function addLink(from,to,sign,r,stage){from=mapping.get(from);to=mapping.get(to);if(from===to)return;const key=from+'>'+to+':'+sign+':'+r.selection;
  if(!links.has(key))links.set(key,{id:'edge-'+links.size,from,to,sign,stage,relations:[]});links.get(key).relations.push(r)}
 rs.forEach(r=>{const follower=graphCandidates?'C-'+r.id:r.follower_id;addLink(r.leader_id,follower,r.statistical_sign,r,'先行');addLink(follower,r.future_id,r.mapping_sign,r,'상품')});
 const edges=[...links.values()].sort((a,b)=>Number(a.relations.some(r=>r.selection==='SELECTED'))-Number(b.relations.some(r=>r.selection==='SELECTED')));
 const defs=['<filter id="network-glow" x="-40%" y="-40%" width="180%" height="180%"><feGaussianBlur stdDeviation="2.5"/></filter>'];
 let edgeMarkup='';
 for(const e of edges){const a=byId.get(e.from),b=byId.get(e.to),picked=e.relations.filter(r=>r.selection==='SELECTED'),lead=(picked.length?picked:e.relations).slice().sort((x,y)=>x.product_rank-y.product_rank)[0],style=priorityStyle(lead);
  const contributing=picked.map(r=>networkHistory(r)?.vote);
  if(picked.length>1){const unknown=contributing.some(v=>v===undefined||v===null),sum=contributing.reduce((s,v)=>s+(v??0),0);style.color=unknown?'#bca9ef':sum>0?'#65e0b0':sum<0?'#ff8e83':'#d9c584'}
  const shared=e.relations.length>1,active=e.relations.some(r=>r.id===relation),related=(!graphNode&&!focusIds.length)||e.relations.some(r=>focusIds.includes(r.id));
  const siblings=edges.filter(x=>x.from===e.from&&x.to===e.to&&x.sign===e.sign),lane=(siblings.indexOf(e)-(siblings.length-1)/2)*(mobile?18:24);
  let path,lx,ly;
  if(a.tier===b.tier){const down=a.y<b.y,side=down?-1:1,x=a.x+(down?0:a.width),y=a.y+a.height/2,xx=b.x+(down?0:b.width),yy=b.y+b.height/2,bend=(mobile?36:65)*side;
   path=`M${x},${y} C${x+bend},${y} ${xx+bend},${yy} ${xx},${yy}`;lx=x+bend*.75;ly=(y+yy)/2;
  }else if(mobile){
   const port=(node,out)=>{const local=edges.filter(t=>out?t.from===node.id&&byId.get(t.to).tier!==node.tier:t.to===node.id&&byId.get(t.from).tier!==node.tier).sort((u,v)=>byId.get(out?u.to:u.from).y-byId.get(out?v.to:v.from).y||u.id.localeCompare(v.id));return node.y+node.height/2+(local.indexOf(e)-(local.length-1)/2)*Math.min(7,(node.height-24)/Math.max(1,local.length-1))};
   const x=a.x+a.width,y=port(a,true),xx=b.x,yy=port(b,false),mid=(x+xx)/2;
   path=`M${x},${y} C${mid},${y} ${mid},${yy} ${xx},${yy}`;lx=mid;ly=(y+yy)/2-5;
  }else{const x=a.x+a.width,y=a.y+a.height/2,xx=b.x,yy=b.y+b.height/2,mid=(x+xx)/2;
   path=`M${x},${y} C${mid},${y+lane} ${mid},${yy+lane} ${xx},${yy}`;lx=mid;ly=(y+yy)/2-5}
  e.path=path;
  defs.push(`<marker id="${e.id}-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerUnits="userSpaceOnUse" markerWidth="8" markerHeight="8" orient="auto"><path d="M0 0 L10 5 L0 10z" fill="${style.color}"/></marker>`);
  const opacity=!related?style.opacity*.22:style.opacity;
  const tooltip=e.relations.map(r=>`${r.id}: ${selectionLabel(r)} | 통계 ${r.statistical_rank}위 | LLM ${r.llm_score}/3 | 최종 상품 ${r.product_rank}위 | ${contribution(r)}`).join('\n');
  const detailId=e.relations.find(r=>r.id===relation)?.id||lead.id;
  const glow=Math.min(.30,style.opacity*.28),pulseOpacity=Math.min(1,style.opacity+.12);
  // Layered comet: one white core with a colored halo and two short trailing segments.
  // Phase is only visual spacing; it encodes neither confidence nor market activity.
  const flowDelay=-((edges.indexOf(e)*.53+(e.stage==='상품'?1.8:0))%3.6);
  const flowPath=(classes,width,color,alpha,lead,dash,blur=false)=>`<path class="edge-flow ${classes}" d="${path}" pathLength="100" stroke="${color}" stroke-width="${width}" opacity="${alpha}" stroke-dasharray="${dash}" style="--flow-delay:${flowDelay}s;--flow-lead:${lead}px" ${blur?'filter="url(#network-glow)"':''}/>`;
  const comet=style.selected&&related?flowPath('edge-flow-tail',style.width+2,style.color,style.opacity*.26,0,'18 82')+flowPath('edge-flow-trail',Math.max(2,style.width*.8),style.color,style.opacity*.78,9,'9 91')+flowPath('edge-flow-halo',style.width*2.3+5,style.color,pulseOpacity*.85,16.5,'1.5 98.5',true)+flowPath('edge-pulse',Math.max(3.2,style.width*.8+.8),'#f4fff9',pulseOpacity,17,'1 99'):'';
  edgeMarkup+=`<g class="network-edge ${style.selected?'final':''} ${active?'active':''} ${related?'path-focused':'path-muted'}" data-network-edge="${e.id}" data-graph-relation="${detailId}" data-relations="${e.relations.map(r=>r.id).join(',')}" data-width="${style.width}" data-llm-score="${lead.llm_score}" role="button" tabindex="0" aria-label="${esc(tooltip)}"><title>${esc(tooltip)}</title>${style.selected&&related?`<path class="edge-glow" d="${path}" stroke="${style.color}" stroke-width="${style.width+3}" opacity="${glow}" filter="url(#network-glow)"/>`:''}<path class="edge-line" d="${path}" stroke="${style.color}" stroke-width="${style.width}" opacity="${opacity}" stroke-dasharray="${style.dash}" marker-end="url(#${e.id}-arrow)"/>${comet}<path class="edge-hit" d="${path}"/><text x="${lx}" y="${ly}" text-anchor="middle" fill="${style.selected?style.color:'#b0b6bb'}">${signed(e.sign)}${shared?' ×'+e.relations.length:''}</text></g>`;
 }
 const nodeMarkup=nodes.map(x=>{const isFuture=x.kind==='FUTURE',related=x.kind==='CANDIDATE'?[x.relation]:rs.filter(r=>[r.leader_id,r.follower_id,r.future_id].some(k=>x.members.some(m=>m.id===k))),chosen=related.some(r=>r.id===relation),short=x.kind==='PAGE'?'다음 묶음':x.group&&universe?'후보 펼치기':x.kind==='CANDIDATE'?(x.relation.selection==='SELECTED'?'선정':'제외')+' · '+(x.relation.product_rank??'—')+'위':mobile?(x.group?'후보 펼치기':isFuture?'선물상품':x.id.slice(-6).toUpperCase()):(x.group?'후보 펼치기':isFuture?'선물상품':x.id.slice(-6).toUpperCase()+' · '+(x.tier===1?'후행 / 선행':'선행')),parts=x.kind==='CANDIDATE'?[x.relation.id,x.followerLabel]:mobile?x.label.split(/ · | (?=결정)/):x.label.split(' · ');
  if(graphCandidates&&x.kind!=='CANDIDATE'&&parts.length===1&&parts[0].length>6){const words=parts[0].split(' ');if(words.length>1){let cut=1;for(let i=2;i<words.length;i++)if(Math.abs(words.slice(0,i).join(' ').length-words.slice(i).join(' ').length)<Math.abs(words.slice(0,cut).join(' ').length-words.slice(cut).join(' ').length))cut=i;parts.splice(0,1,words.slice(0,cut).join(' '),words.slice(cut).join(' '))}}
  return `<g class="network-node ${isFuture?'future':''} ${x.group?'grouped':''} ${chosen?'active':''} ${x.kind==='PAGE'?'candidate-page':''} ${universe&&x.tier===0&&!x.members.some(m=>rs.some(r=>r.leader_id===m.id))?'screened-node':''} ${x.kind==='CANDIDATE'?'candidate '+(x.relation.selection==='SELECTED'?'candidate-selected':'candidate-excluded'):''}" ${x.kind==='CANDIDATE'?`style="--candidate-color:${priorityStyle(x.relation).color}"`:''} data-network-node="${x.id}" data-tier="${x.tier}" data-degree="${x.degree}" data-members="${x.members.map(m=>m.id).join(',')}" role="button" tabindex="0" aria-label="${esc(x.label+' · '+short+' · 연결 '+x.degree+'개')}"><title>${esc(x.label+' | '+x.members.map(m=>m.id).join(', ')+' | 계약 '+x.members.length+'개 | 관계 연결 수 '+x.degree)}</title><rect x="${x.x}" y="${x.y}" width="${x.width}" height="${x.height}" rx="${isFuture?12:8}"/><text x="${x.x+x.width/2}" y="${x.y+21}" text-anchor="middle">${esc(parts[0])}${parts[1]?`<tspan class="node-family" x="${x.x+x.width/2}" dy="17">${esc(parts[1])}</tspan>`:''}</text><text class="node-sub" x="${x.x+x.width/2}" y="${x.y+x.height-10}" text-anchor="middle">${esc(short)}</text></g>`}).join('');
 el.innerHTML=`<svg id="relationship-svg" class="${mobile?'mobile-columns':'desktop-columns'}" viewBox="0 0 ${w} ${h}" style="aspect-ratio:${w}/${h}" role="group" aria-label="${day} ${graphAsset} 후보 관계 중요도 네트워크"><defs>${defs.join('')}</defs>${[0,1,2].map(t=>`<text class="network-column" x="${mobile?[70,262,415][t]:[115,449,788][t]}" y="${mobile?17:23}" text-anchor="middle">${mobile?['LEADER','FOLLOWER','FUTURES'][t]:['LEADER · 선행',graphCandidates?'FOLLOWER · 관계 후보':'FOLLOWER · 후행','FUTURES · 상품'][t]}${mobile?`<tspan x="${[70,262,415][t]}" dy="16">${['선행',graphCandidates?'후행 · 관계 후보':'후행','상품'][t]}</tspan>`:''}</text>`).join('')}${edgeMarkup}${nodeMarkup}</svg>`;
 const svg=$('relationship-svg');const apply=()=>{const vw=w/relationZoom,vh=h/relationZoom;svg.setAttribute('viewBox',`${(w-vw)/2+relationPan.x} ${(h-vh)/2+relationPan.y} ${vw} ${vh}`)};apply();
 // Place signs in free space along the actual edge; do not overlap node labels.
 const occupied=nodes.map(x=>({x:x.x-7,y:x.y-12,width:x.width+18,height:x.height+20}));
 if(mobile)occupied.push({x:0,y:0,width:w,height:40});
 const overlaps=(a,b)=>a.x<b.x+b.width&&a.x+a.width>b.x&&a.y<b.y+b.height&&a.y+a.height>b.y;
 [...el.querySelectorAll('.network-edge')].sort((a,b)=>Number(b.classList.contains('final'))-Number(a.classList.contains('final'))).forEach(g=>{
  const path=g.querySelector('.edge-line'),label=g.querySelector('text'),box=label.getBBox(),length=path.getTotalLength();let placed=false;
  for(const t of [.4,.6,.25,.75,.5,.15,.85]){if(placed)break;const p=path.getPointAtLength(length*t);
   for(const [dx,dy] of [[8,-9],[-8,-9],[12,13],[-12,13],[0,-17],[0,20]]){
    const bounds={x:p.x+dx-box.width/2-3,y:p.y+dy-12,width:box.width+6,height:16};
    if(bounds.x<2||bounds.x+bounds.width>w-2||bounds.y<10||bounds.y+bounds.height>h-5||occupied.some(b=>overlaps(bounds,b)))continue;
    label.setAttribute('x',p.x+dx);label.setAttribute('y',p.y+dy);occupied.push(bounds);placed=true;break;
   }
  }
  if(!placed)label.classList.add('sign-in-tooltip');
 });
 const activate=(element,fn)=>{element.onclick=fn;element.onkeydown=e=>{if(['Enter',' '].includes(e.key)){e.preventDefault();fn()}}};
 el.querySelectorAll('[data-network-node]').forEach(element=>activate(element,()=>{const x=byId.get(element.dataset.networkNode);if(x.kind==='PAGE'){graphPages.set(x.groupId,((graphPages.get(x.groupId)||0)+1)%x.pages);drawRelationship();return}if(x.kind==='CANDIDATE'){relation=x.relation.id;graphNode=null;graphEdgeIds=[relation];refreshNetwork();return}if(x.group){graphExpanded.add(x.id);resetNetworkView();drawRelationship();return}graphNode=x.id;graphEdgeIds=[];const rs=networkRows().filter(r=>[r.leader_id,r.follower_id,r.future_id].includes(x.id));if(!rs.some(r=>r.id===relation))relation=rs.find(r=>r.selection==='SELECTED')?.id||rs[0]?.id;refreshNetwork()}));
 el.querySelectorAll('[data-network-edge]').forEach(element=>activate(element,()=>{const e=edges.find(x=>x.id===element.dataset.networkEdge);graphNode=null;graphEdgeIds=e.relations.map(r=>r.id);relation=element.dataset.graphRelation;refreshNetwork()}));
 let points=new Map(),start=null,moved=false,pinch=null;
 svg.onpointerdown=e=>{points.set(e.pointerId,{x:e.clientX,y:e.clientY});if(points.size===1){start={x:e.clientX,y:e.clientY,pan:{...relationPan}};moved=false}if(points.size===2){const p=[...points.values()];pinch={distance:Math.hypot(p[0].x-p[1].x,p[0].y-p[1].y),zoom:relationZoom};moved=true}};
 svg.onpointermove=e=>{if(!points.has(e.pointerId))return;points.set(e.pointerId,{x:e.clientX,y:e.clientY});
  if(points.size===2&&pinch){const p=[...points.values()],d=Math.hypot(p[0].x-p[1].x,p[0].y-p[1].y);relationZoom=Math.min(4,Math.max(.7,pinch.zoom*d/Math.max(1,pinch.distance)));apply();return}
  if(points.size===1&&start){const dx=e.clientX-start.x,dy=e.clientY-start.y;if(Math.abs(dx)+Math.abs(dy)>5){moved=true;svg.setPointerCapture(e.pointerId);relationPan.x=Math.max(-w*.7,Math.min(w*.7,start.pan.x-dx*w/el.clientWidth/relationZoom));relationPan.y=Math.max(-h*.7,Math.min(h*.7,start.pan.y-dy*w/el.clientWidth/relationZoom));apply()}}};
 const end=e=>{points.delete(e.pointerId);if(!points.size){start=null;pinch=null}else{const p=[...points.values()][0];start={...p,pan:{...relationPan}};pinch=null}};svg.onpointerup=end;svg.onpointercancel=end;
 svg.addEventListener('click',e=>{if(moved){e.stopImmediatePropagation();e.preventDefault()}},true);
 svg.addEventListener('wheel',e=>{if(!e.ctrlKey)return;e.preventDefault();relationZoom=Math.min(4,Math.max(.7,relationZoom*(e.deltaY<0?1.15:1/1.15)));apply()},{passive:false});
 graphFlowObserver?.disconnect();flowViewportActive=true;
 if('IntersectionObserver' in window){graphFlowObserver=new IntersectionObserver(entries=>{flowViewportActive=entries[0].isIntersecting;syncEdgeFlow()},{threshold:.03});graphFlowObserver.observe(svg)}
 syncEdgeFlow();
}
