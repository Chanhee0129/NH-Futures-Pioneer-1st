'use strict';
let datePickerMonth='',datePickerOpen=false;
const dateSelect=document.getElementById('date');
dateSelect.hidden=true;dateSelect.setAttribute('aria-hidden','true');dateSelect.tabIndex=-1;
const dateHost=document.createElement('div');dateHost.className='date-picker';
dateHost.innerHTML='<div class="date-input-group"><input id="date-input" type="search" placeholder="YYYY-MM-DD" autocomplete="off" aria-label="거래 날짜 입력 또는 검색" role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="date-results"><button id="date-calendar" type="button" aria-label="캘린더에서 날짜 선택" aria-expanded="false">▦</button></div><div id="date-popover" class="date-popover" hidden><div id="date-results" role="listbox" aria-label="기록 날짜 검색 결과"></div><div class="date-month-bar"><button id="date-month-prev" type="button" aria-label="캘린더 이전 달">‹</button><b id="date-month-title"></b><button id="date-month-next" type="button" aria-label="캘린더 다음 달">›</button></div><div class="date-weekdays" aria-hidden="true">'+['월','화','수','목','금','토','일'].map(d=>'<span>'+d+'</span>').join('')+'</div><div id="date-month-grid" class="date-month-grid"></div><div class="date-picker-note">● 판단·체결 기록이 있는 날짜</div></div>';
dateSelect.parentElement.setAttribute('for','date-input');dateSelect.parentElement.append(dateHost);
function datePickerDates(){return typeof data==='undefined'||!data?[]:data.dates}
function closeDatePicker(){datePickerOpen=false;document.getElementById('date-popover').hidden=true;document.getElementById('date-input').setAttribute('aria-expanded','false');document.getElementById('date-calendar').setAttribute('aria-expanded','false')}
function updateDatePicker(){const input=document.getElementById('date-input');if(!datePickerOpen)input.value=day||'';input.disabled=!datePickerDates().length;document.getElementById('date-calendar').disabled=input.disabled;if(!datePickerMonth&&day)datePickerMonth=day.slice(0,7)}
function selectRecordDate(value){if(!datePickerDates().includes(value))return;dateSelect.value=value;datePickerMonth=value.slice(0,7);closeDatePicker();dateSelect.dispatchEvent(new Event('change',{bubbles:true}));document.getElementById('date-input').value=value;document.getElementById('date-input').focus();closeDatePicker()}
function datePickerRender(query=''){
 const dates=datePickerDates(),input=document.getElementById('date-input'),results=document.getElementById('date-results');
 const q=query.trim().replace(/[./]/g,'-'),matches=dates.filter(d=>d.includes(q)).slice().reverse().slice(0,10);
 results.innerHTML=q?matches.map(d=>`<button type="button" role="option" aria-selected="${d===day}" data-record-date="${d}">${d}${d===day?' · 선택됨':''}</button>`).join('')||'<p>일치하는 기록이 없습니다.</p>':'';
 results.hidden=!q;
 const [y,m]=(datePickerMonth||dates.at(-1)?.slice(0,7)||new Date().toISOString().slice(0,7)).split('-').map(Number),offset=(new Date(Date.UTC(y,m-1,1)).getUTCDay()+6)%7,days=new Date(Date.UTC(y,m,0)).getUTCDate();
 document.getElementById('date-month-title').textContent=y+'년 '+m+'월';
 document.getElementById('date-month-grid').innerHTML='<span></span>'.repeat(offset)+Array.from({length:days},(_,i)=>{const d=y+'-'+String(m).padStart(2,'0')+'-'+String(i+1).padStart(2,'0'),has=dates.includes(d);return `<button type="button" class="${has?'recorded':''} ${d===day?'selected':''}" ${has?`data-record-date="${d}"`:'disabled'} aria-label="${d}${has?' · 기록 있음':' · 기록 없음'}" ${d===day?'aria-current="date"':''}>${i+1}${has?'<i aria-hidden="true"></i>':''}</button>`}).join('');
 dateHost.querySelectorAll('[data-record-date]').forEach(b=>b.onclick=e=>{e.preventDefault();selectRecordDate(b.dataset.recordDate)});
}
function openDatePicker(search=false){if(!datePickerDates().length)return;datePickerOpen=true;document.getElementById('date-popover').hidden=false;document.getElementById('date-input').setAttribute('aria-expanded','true');document.getElementById('date-calendar').setAttribute('aria-expanded','true');datePickerMonth=(day||datePickerDates().at(-1)).slice(0,7);datePickerRender(search?document.getElementById('date-input').value:'')}
document.getElementById('date-calendar').onclick=e=>{e.preventDefault();if(datePickerOpen)closeDatePicker();else openDatePicker()};
document.getElementById('date-input').onfocus=()=>openDatePicker(true);
document.getElementById('date-input').oninput=e=>{let value=e.target.value.trim();if(/^\d{8}$/.test(value))value=value.slice(0,4)+'-'+value.slice(4,6)+'-'+value.slice(6);if(datePickerDates().includes(value)){selectRecordDate(value);return}if(!datePickerOpen)openDatePicker();datePickerRender(value)};
document.getElementById('date-input').onkeydown=e=>{if(e.key==='Escape'){closeDatePicker();e.target.value=day||''}if(e.key==='Enter'){e.preventDefault();const value=e.target.value.trim().replace(/[./]/g,'-');if(datePickerDates().includes(value))selectRecordDate(value);else{const matches=datePickerDates().filter(d=>d.includes(value));if(matches.length===1)selectRecordDate(matches[0])}}if(e.key==='ArrowDown'){e.preventDefault();openDatePicker(true);dateHost.querySelector('#date-results button')?.focus()}};
for(const [id,delta] of [['date-month-prev',-1],['date-month-next',1]])document.getElementById(id).onclick=e=>{e.preventDefault();const [y,m]=datePickerMonth.split('-').map(Number);datePickerMonth=new Date(Date.UTC(y,m-1+delta,1)).toISOString().slice(0,7);datePickerRender('')};
document.addEventListener('click',e=>{if(!dateHost.contains(e.target)){closeDatePicker();if(typeof day!=='undefined')document.getElementById('date-input').value=day||''}});
document.addEventListener('keydown',e=>{if(e.key==='Escape')closeDatePicker()});
