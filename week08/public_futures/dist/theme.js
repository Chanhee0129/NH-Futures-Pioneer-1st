'use strict';
(()=>{
 let mode='dark';try{mode=localStorage.getItem('semantic-alpha-theme')==='light'?'light':'dark'}catch{}
 document.documentElement.dataset.theme=mode;
 document.addEventListener('DOMContentLoaded',()=>{
  const button=document.createElement('button');button.type='button';button.id='theme-toggle';button.className='theme-toggle';button.setAttribute('role','switch');button.setAttribute('aria-label','다크 모드');button.innerHTML='<span class="theme-sun" aria-hidden="true">☀</span><span class="theme-track" aria-hidden="true"><span class="theme-thumb"></span></span><span class="theme-moon" aria-hidden="true">☾</span>';
  function paint(){const light=document.documentElement.dataset.theme==='light';button.dataset.mode=light?'light':'dark';button.setAttribute('aria-checked',String(!light));button.title=light?'다크 모드로 전환':'라이트 모드로 전환';}
  button.onclick=()=>{const next=document.documentElement.dataset.theme==='light'?'dark':'light';document.documentElement.dataset.theme=next;try{localStorage.setItem('semantic-alpha-theme',next)}catch{}paint()};
  document.querySelector('header').append(button);paint();
 });
})();
