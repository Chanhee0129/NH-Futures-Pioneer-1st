'use strict';
(()=>{
 let mode='dark';try{mode=localStorage.getItem('semantic-alpha-theme')==='light'?'light':'dark'}catch{}
 document.documentElement.dataset.theme=mode;
 document.addEventListener('DOMContentLoaded',()=>{
  const button=document.createElement('button');button.type='button';button.id='theme-toggle';button.className='theme-toggle';button.setAttribute('role','switch');button.setAttribute('aria-label','다크 모드');button.innerHTML='<span class="theme-track" aria-hidden="true"><span class="theme-thumb"></span><svg class="theme-sun" viewBox="0 0 24 24"><circle cx="12" cy="12" r="3.5"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg><svg class="theme-moon" viewBox="0 0 24 24"><path d="M20.9 13.1A9 9 0 0 1 10.9 3.1 9 9 0 1 0 20.9 13.1Z"/></svg></span>';
  function paint(){const light=document.documentElement.dataset.theme==='light';button.dataset.mode=light?'light':'dark';button.setAttribute('aria-checked',String(!light));button.title=light?'다크 모드로 전환':'라이트 모드로 전환';}
  button.onclick=()=>{const next=document.documentElement.dataset.theme==='light'?'dark':'light';document.documentElement.dataset.theme=next;try{localStorage.setItem('semantic-alpha-theme',next)}catch{}paint()};
  document.querySelector('header').append(button);paint();
 });
})();
