'use strict';
const research=(()=>{
 let key='',pages=[],doc=null,revision=0,admin=false,timer,dirty=false,saving=null,epoch=0;
 const types={heading:'제목',text:'본문',list:'글머리',formula:'수식',code:'코드',table:'표',chart:'그래프',image:'이미지',link:'링크',result:'실험 결과'};
 const states={draft:'초안',published:'공개',archived:'보관'};
 const button=(a,t)=>`<button type="button" data-do="${a}">${t}</button>`;
 const warn=t=>{if($('rs-status'))$('rs-status').textContent=t};
 async function api(query='',body){
   const r=await fetch('/api/research'+query,{method:body?'POST':'GET',cache:'no-store',credentials:'omit',headers:{...(key?{Authorization:'Bearer '+key}:{}),...(body?{'Content-Type':'application/json'}:{})},body:body?JSON.stringify(body):undefined});
   if(!r.ok)throw Error(({403:'편집 키를 확인하세요.',409:'다른 기기에서 변경됨 · 내용을 복사하고 다시 여세요.',413:'페이지 용량 초과 · 이미지를 줄여 주세요.',400:'입력 형식과 크기를 확인하세요.'})[r.status]||'연구 저장소에 연결할 수 없습니다.');
   return r.json()
 }
 async function save(){
   clearTimeout(timer);
   if(saving)await saving;
   if(!dirty||!doc)return;
   const page=structuredClone(doc);
   dirty=false;warn('저장 중');
   saving=api('',{page,revision}).then(r=>{
     revision=r.revision;
     const item={id:page.id,title:page.name,rev:revision,state:page.state,parent:page.parent};
     pages=[item,...pages.filter(p=>p.id!==page.id)].filter(p=>p.state!=='deleted');
     library();if($('rs-links'))$('rs-links').innerHTML=links();warn(dirty?'편집 중':'저장됨 · v'+revision)
   }).catch(e=>{dirty=true;warn(e.message);throw e}).finally(()=>saving=null);
   return saving
 }
 function change(){dirty=true;clearTimeout(timer);warn('편집 중');timer=setTimeout(()=>save().catch(()=>{}),850)}
 window.addEventListener('beforeunload',e=>{if(dirty||saving){e.preventDefault();e.returnValue=''}});
 function library(){
   if(!$('rs-pages'))return;
   const seen=new Set();
   function item(p,depth=0){
     if(seen.has(p.id))return '';seen.add(p.id);
     return `<button data-open="${p.id}" class="${doc?.id===p.id?'selected':''}" style="padding-left:${12+Math.min(4,depth)*12}px">${depth?'↳ ':''}${esc(p.title)}${p.state==='published'?'':' · '+states[p.state]}</button>`+pages.filter(c=>c.parent===p.id).map(c=>item(c,depth+1)).join('')
   }
   $('rs-pages').innerHTML=pages.filter(p=>!pages.some(a=>a.id===p.parent)).map(p=>item(p)).join('')+pages.map(p=>item(p)).join('')
 }
 function grid(b){
   const rows=b.rows;
   const table=`<div class="rs-scroll"><table>${rows.map((r,i)=>'<tr>'+r.map((v,j)=>`<td>${admin?`<input aria-label="${i+1}행 ${j+1}열" data-cell="${i},${j}" value="${esc(v)}">${!i&&r.length>1?button('col-'+j,'열 삭제'):''}`:esc(v)}</td>`).join('')+(admin&&rows.length>1?'<td>'+button('row-'+i,'행 삭제')+'</td>':'')+'</tr>').join('')}</table></div>`;
   if(b.type==='table')return table;
   const values=rows.filter(r=>r[1]?.trim()&&Number.isFinite(+r[1])),max=Math.max(...values.map(r=>Math.abs(+r[1])),1e-10);
   return values.map(r=>`<div class="rs-bar"><span>${esc(r[0])}</span><i style="width:${100*Math.abs(+r[1])/max}%;background:var(--${+r[1]<0?'red':'green'})"></i><b>${esc(r[1])}</b></div>`).join('')+(admin?table:'')
 }
 function block(b,i){
   let inner;
   if(b.rows)inner=grid(b);
   else if(b.type==='image')inner=`<img src="${esc(b.text)}" alt="연구 이미지">`;
   else if(admin)inner=`<textarea data-text rows="${Math.min(14,Math.max(2,b.text.split('\n').length+1))}" aria-label="${types[b.type]}">${esc(b.text)}</textarea>`;
   else if(b.type==='link'&&/^https?:\/\/[^\s]+$/i.test(b.text))inner=`<a href="${esc(b.text)}" target="_blank" rel="noopener noreferrer">${esc(b.text)}</a>`;
   else if(b.type==='list')inner='<ul>'+b.text.split('\n').map(v=>'<li>'+esc(v)+'</li>').join('')+'</ul>';
   else {const tag=({heading:'h2',code:'pre',formula:'pre',result:'blockquote'})[b.type]||'p';inner=`<${tag}>${esc(b.text)}</${tag}>`}
   return `<section data-index="${i}" class="rs-block">${admin?`<div class="rs-tools"><b>${types[b.type]}</b>${b.rows?button('row','+ 행')+button('col','+ 열'):''}${button('up','↑')+button('down','↓')+button('remove','삭제')}</div>`:''}${inner}</section>`
 }
 function links(){
   if(!doc.strategy||!portfolio)return '';
   if(!/^[A-Za-z0-9_.-]{1,48}$/.test(doc.strategy)||!/^[A-Za-z0-9_.-]{0,48}$/.test(doc.version))return '';const match=h=>h.strategy_id===doc.strategy&&(!doc.version||(h.strategy_version||h.policy_version)===doc.version);
   const references=new Set(doc.blocks.filter(b=>b.type==='link').flatMap(b=>{
     try{const u=new URL(b.text);return u.origin===location.origin?[u.searchParams.get('snapshot')].filter(Boolean):[]}catch{return []}
   }));
   const hs=portfolio.history.filter(h=>match(h)&&(!references.size||references.has(h.id))),ts=portfolio.trades.filter(match);
   return `<div class="rs-tools"><b>${esc(doc.strategy)} ${esc(doc.version)}</b>${hs.length?`<a href="?view=desk&date=${hs.at(-1).date}&snapshot=${hs.at(-1).id}">판단 ${hs.length}건 ↗</a>`:''}${ts.length?`<a href="?view=performance&strategy=${doc.strategy}&version=${doc.version}">전략 전체 체결 ${ts.length}건 ↗</a>`:''}</div>`
 }
 function draw(){
   if(!$('rs-doc'))return;
   library();
   const u=new URL(location.href);
   if(doc)u.searchParams.set('page',doc.id);else u.searchParams.delete('page');
   history.replaceState(null,'',u);
   if(!doc){$('rs-doc').textContent='조회할 페이지가 없습니다.';return}
   const options=[...(portfolio?.history||[]),...(portfolio?.trades||[])];
   const suggest=(id,values)=>`<datalist id="rs-${id}">${[...new Set(values.filter(Boolean))].map(v=>`<option value="${esc(v)}"></option>`).join('')}</datalist>`;
   const field=(id,label)=>`<label>${label}<input list="rs-${id}" data-field="${id}" maxlength="${id==='name'?120:id==='tags'?250:48}" value="${esc(doc[id])}"></label>`;
   $('rs-doc').innerHTML=(admin?`<div class="rs-tools">${button('child','+ 하위 페이지')+button('clone','복제')+button('history','수정 이력')+button('save','저장')+button('delete','페이지 삭제')}</div><div id="rs-history"></div>${suggest('strategy',options.map(o=>o.strategy_id))+suggest('version',options.map(o=>o.strategy_version||o.policy_version).filter(v=>v!=='미확인'))}<div class="rs-fields">${field('name','전략 이름')}<label>상태<select data-field="state">${Object.entries(states).map(([k,v])=>`<option value="${k}" ${doc.state===k?'selected':''}>${v}</option>`).join('')}</select></label>${field('strategy','전략 ID')+field('version','버전')+field('tags','태그')}</div><textarea aria-label="설명" data-field="description" maxlength="3000">${esc(doc.description)}</textarea>`:`<small>${esc(doc.tags)}</small><h1>${esc(doc.name)}</h1><p>${esc(doc.description)}</p>`)+'<div id="rs-links">'+links()+'</div>'+doc.blocks.map(block).join('')+(admin?`<div class="rs-tools rs-add">${Object.entries(types).map(([k,v])=>button('add-'+k,'+ '+v)).join('')}${button('import','Markdown / CSV')}</div><div id="rs-import"></div>`:'')
 }
 async function open(id){
   await save();const n=++epoch;
   const panel=$('rs-doc');if(!panel)return;
   panel.replaceChildren();warn('불러오는 중');
   let row;
   try{row=id?await api('?id='+id):null}
   catch(e){if(n===epoch&&$('rs-doc')===panel)draw();throw e}
   if(n!==epoch||dirty||saving||!$('research'))return;
   doc=row?.page||null;revision=row?.revision||0;draw();warn(admin?'편집 모드':'')
 }
 async function list(){
   const target=$('rs-tools'),r=await api();if(!target||target!==$('rs-tools'))return;pages=r.pages;admin=r.admin;
   $('rs-tools').innerHTML=admin?button('new','+ 페이지')+button('logout','편집 종료'):button('login','관리자 편집');
   const id=new URL(location.href).searchParams.get('page');
   await open(pages.find(p=>p.id===id)?.id||pages[0]?.id)
 }
 function csv(s){
   const rows=[['']],sep=s.includes('\t')?'\t':',';let quoted=false;
   for(let i=0;i<s.length;i++){
     const r=rows.at(-1),c=s[i];
     if(c==='"'){if(quoted&&s[i+1]==='"'){r[r.length-1]+='"';i++}else quoted=!quoted}
     else if(!quoted&&c===sep)r.push('');
     else if(!quoted&&c==='\n')rows.push(['']);
     else r[r.length-1]+=c
   }
   if(quoted)throw Error('CSV 따옴표를 확인하세요.');
   const width=Math.max(...rows.map(r=>r.length));rows.forEach(r=>{while(r.length<width)r.push('')});return rows
 }
 function markdown(s){
   const blocks=[];let code=false;
   for(const line of s.split('\n')){
     if(/^~~~|^\x60{3}/.test(line)){code=!code;if(code)blocks.push({type:'code',text:''});continue}
     if(code){blocks.at(-1).text+=line+'\n';continue}
     if(!line.trim())continue;
     const type=/^#+ /.test(line)?'heading':/^[-*] /.test(line)?'list':/^\$\$/.test(line)?'formula':/^https?:\/\//.test(line)?'link':'text';
     blocks.push({type,text:line.replace(/^(#+|[-*]) /,'')})
   }
   return blocks
 }
 async function action(e){
   const el=e.target.closest('button');if(!el)return;
   if(el.dataset.open)return open(el.dataset.open);
   const a=el.dataset.do;
   if(a==='login'){
     $('rs-tools').innerHTML='<input id="rs-key" type="password" autocomplete="off" aria-label="연구 편집 키" placeholder="연구 편집 키">'+button('signin','확인')+button('keyfile','키 파일 선택');$('rs-key').focus();return
   }
   if(a==='keyfile'){
     const file=document.createElement('input');file.type='file';file.accept='.key';
     file.onchange=async()=>{const f=file.files[0];if(f?.size>80||!f)return;
       const token=(await f.text()).trim();if(!/^[0-9a-f]{64}$/.test(token)||!$('rs-key'))return warn('편집 키 파일을 확인하세요.');
       $('rs-key').value=token;rootSignIn()
     };file.click();return
   }
   function rootSignIn(){$('rs-tools').querySelector('[data-do=signin]').click()}
   if(a==='signin'){if(location.hostname!=='semantic-alpha.pages.dev')throw Error('공식 사이트에서만 편집할 수 있습니다.');key=$('rs-key').value.trim();$('rs-key').value='';try{await list()}catch(e){key='';throw e}return}
   if(!admin||!a)return;
   if(a==='logout'){await save();key='';admin=false;doc=null;draw();return list()}
   if(a==='save')return save();
   if(['new','clone','child'].includes(a)){
     await save();epoch++;
     doc=a==='clone'?{...structuredClone(doc),name:doc.name.slice(0,114)+' 복제'}:{parent:a==='child'?doc.id:'',name:'새 연구',tags:'',description:'',strategy:'',version:'',blocks:[]};
     Object.assign(doc,{id:crypto.randomUUID(),state:'draft'});revision=0;draw();change();return save()
   }
   if(a==='delete'){if(confirm('페이지를 삭제할까요? 하위 페이지는 유지됩니다.')){doc.state='deleted';change();await save();await list()}return}
   if(a==='history'){
     await save();const rows=await api('?history=1&id='+doc.id);
     $('rs-history').innerHTML=rows.map(r=>button('rev-'+r.rev,'v'+r.rev+' · '+new Date(r.updated).toLocaleString('ko-KR'))).join('');return
   }
   if(a.startsWith('rev-')){
     if(!confirm('선택한 버전을 새 초안으로 복원할까요?'))return;
     await save();const id=doc.id,previous=await api('?id='+id+'&rev='+a.slice(4));if(doc.id!==id||dirty)return;
     doc=previous.page;doc.state='draft'
   }else if(a==='import'){
     $('rs-import').innerHTML='<textarea id="rs-paste" rows="6" placeholder="붙여넣기"></textarea>'+button('md','Markdown 추가')+button('csv','CSV 표 추가');return
   }else if(a==='md'||a==='csv'){
     const s=$('rs-paste').value.trim().replace(/\r/g,'');
     doc.blocks.push(...(a==='md'?markdown(s):[{type:'table',rows:csv(s)}]))
   }else if(a.startsWith('add-')){
     const type=a.slice(4);
     if(type==='image'){
       const file=document.createElement('input');file.type='file';file.accept='image/png,image/jpeg,image/webp';const id=doc.id;
       file.onchange=async()=>{try{
         const img=await createImageBitmap(file.files[0]),c=document.createElement('canvas'),ratio=Math.min(1,1200/Math.max(img.width,img.height));
         c.width=img.width*ratio;c.height=img.height*ratio;c.getContext('2d').drawImage(img,0,0,c.width,c.height);img.close();
         const text=c.toDataURL('image/webp',.8);if(text.length>600000)throw Error();
         if(!admin||doc?.id!==id)return;doc.blocks.push({type,text});draw();change()
       }catch{warn('더 작은 PNG, JPEG 또는 WebP를 선택하세요.')}};file.click();return
     }
     doc.blocks.push(['table','chart'].includes(type)?{type,rows:[['항목','값'],['','']]}:{type,text:''})
   }else{
     const i=+el.closest('[data-index]').dataset.index,b=doc.blocks[i];
     if(a==='remove')doc.blocks.splice(i,1);
     if(a==='up'&&i>0)doc.blocks.splice(i-1,0,...doc.blocks.splice(i,1));
     if(a==='down'&&i<doc.blocks.length-1)doc.blocks.splice(i+1,0,...doc.blocks.splice(i,1));
     if(a==='row')b.rows.push(b.rows[0].map(()=>''));
     if(a==='col')b.rows.forEach(r=>r.push(''));
     if(a.startsWith('row-'))b.rows.splice(+a.slice(4),1);
     if(a.startsWith('col-'))b.rows.forEach(r=>r.splice(+a.slice(4),1))
   }
   draw();change()
 }
 function mount(){
   const root=$('research');
   root.onclick=e=>action(e).catch(e=>warn(e.message));
   root.oninput=e=>{
     const el=e.target,d=el.dataset;if(!admin||!doc||!el.closest('#rs-doc')||el.id==='rs-paste')return;
     if(d.field)doc[d.field]=el.value;
     else {const b=doc.blocks[el.closest('[data-index]').dataset.index];if(d.cell){const [i,j]=d.cell.split(',');b.rows[i][j]=el.value}else b.text=el.value}
     change()
   };
   list().catch(e=>warn(e.message))
 }
 return {mount,lock(){epoch++;admin=false;key='';doc=null;pages=[]},busy:()=>dirty||!!saving,html:()=>`<div class="rs panel" id="research"><aside><div id="rs-tools" class="rs-tools"></div><div id="rs-pages"></div></aside><article><div role="status" id="rs-status">불러오는 중</div><div id="rs-doc"></div></article></div>`}
})();
