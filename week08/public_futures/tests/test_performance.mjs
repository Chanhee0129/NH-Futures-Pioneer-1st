import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const source=fs.readFileSync(new URL('../web/app.js',import.meta.url),'utf8');
const model=source.split('// BEGIN PERFORMANCE MODEL')[1].split('// END PERFORMANCE MODEL')[0];
const ctx=vm.createContext({});vm.runInContext(model,ctx);
const p=JSON.parse(fs.readFileSync(new URL('../dist/data/public.json',import.meta.url),'utf8'));
let count=0;const check=(name,fn)=>{fn();count++;};
check('actual net after NH reconciliation',()=>assert.equal(ctx.perfRange(p,'ALL','2026-12','all').net,402.5));
Object.assign(p.trades.find(t=>t.id==='T004'),{fees_usd:null,net_usd:null,fee_status:'UNCONFIRMED'});
check('KST rollover',()=>assert.equal(ctx.kstDay('2026-12-08T16:00:00Z'),'2026-12-09'));
check('all net remains unknown',()=>assert.equal(ctx.perfRange(p,'ALL','2026-12','all').net,null));
check('confirmed subtotal',()=>assert.equal(ctx.perfRange(p,'ALL','2026-12','all').confirmed,120.25));
check('exit day, never entry day',()=>{assert.equal(ctx.perfDay(p,'2026-12-07').net,0);assert.equal(ctx.perfDay(p,'2026-12-08').net,23.0625);assert.equal(ctx.perfDay(p,'2026-12-09').net,97.1875)});
check('unknown fee uses actual gross without inventing net',()=>{const d=ctx.perfDay(p,'2026-12-10');assert.equal(d.state,'profit');assert.equal(d.net,null);assert.equal(d.value,286.25)});
check('actual ZT net',()=>assert.equal(ctx.perfRange(p,'ZT','2026-12','all').net,124.25));
check('actual MES cost loss',()=>assert.equal(ctx.perfDay(p,'2026-12-09','MES').net,-4));
check('normal wait is separate',()=>assert.equal(ctx.perfDay(p,'2026-12-07','MES').state,'wait'));
check('weekend without evidence is unknown',()=>assert.equal(ctx.perfDay(p,'2026-12-06').state,'unknown'));
check('MDD includes same-day loss after gain',()=>{const d=ctx.perfDrawdown(ctx.perfClosed(p),p.reference_usd);assert.equal(d.amount,0);assert.equal(d.basis,'GROSS');const n=ctx.perfDrawdown(ctx.perfClosed(p),p.reference_usd,'NET');assert.equal(n.amount,null);assert.equal(n.knownAmount,4)});
check('gross curve remains complete while costs are unknown',()=>{const s=ctx.perfSeries(p,'ALL','2026-12','all');assert.equal(s[2].net,156.25);assert.equal(s[3].net,442.5);assert.equal(s[3].basis,'GROSS')});
check('unknown period never becomes zero',()=>assert.equal(ctx.perfRange(p,'ALL','2026-11','month').net,null));
check('future theory values cannot affect metrics',()=>{const q=structuredClone(p);q.theory=[{net_usd:999999999}];assert.equal(ctx.perfRange(q,'ALL','2026-12','all').confirmed,120.25)});
const t=(id,exit,net)=>({id,asset:'MES',status:'CLOSED',entry_at:exit,exit_at:exit,net_usd:net,fees_usd:0,gross_usd:net});
const q={...structuredClone(p),trades:[t('A','2026-01-31T23:00:00+09:00',1000),t('B','2026-02-01T08:00:00+09:00',200)],dates:['2026-01-31','2026-02-01'],history:[]};
check('monthly opening capital differs from total',()=>{assert.equal(ctx.perfRange(q,'ALL','2026-02','month').base,101000);assert.equal(ctx.perfRange(q,'ALL','2026-02','month').returnPct,200/101000*100);assert.equal(ctx.perfRange(q,'ALL','2026-02','all').returnPct,1.2)});
check('unknown prior cost uses gross opening capital',()=>{const r=structuredClone(q);r.trades[0].net_usd=null;const s=ctx.perfRange(r,'ALL','2026-02','month');assert.equal(s.net,200);assert.equal(s.returnPct,200/101000*100);assert.equal(s.basis,'GROSS')});
check('confirmed zero is separate',()=>{const r=structuredClone(q);r.trades[1].net_usd=0;assert.equal(ctx.perfDay(r,'2026-02-01').state,'zero')});
check('only recorded holiday is holiday',()=>{const r=structuredClone(q);r.trades=[];r.history=[{date:'2026-02-01',cutoff:'2026-02-01T08:00:00+09:00',decisions:['MES','ZT'].map(asset=>({asset,strategy:'per_product',action:'WAIT',reason:'MARKET_CLOSED'}))}];assert.equal(ctx.perfDay(r,'2026-02-01').state,'holiday')});


check('numeric gross KPIs stay separate from confirmed net',()=>{const r=ctx.perfRange(p,'ALL','2026-12','all');assert.equal(r.value,442.5);assert.equal(r.net,null);assert.equal(r.confirmed,120.25);assert.equal(r.displayWins/r.count,0.75);assert.equal(r.returnPct,0.4425)});
check('calendar sums match curve and headline',()=>{assert.equal(p.dates.map(d=>ctx.perfDay(p,d).value).reduce((a,b)=>a+b,0),442.5)});

console.log(JSON.stringify({all_pass:true,checks:count}));
