import assert from 'node:assert/strict';
import {query,transform,number,handle} from '../lib/nh-query.mjs';
import {decodeHTTP} from '../lib/nh-http.mjs';
const checks=[];function check(name,ok){assert.ok(ok,name);checks.push(name)}
check('missing_is_null',number(null)===null&&number('')===null&&number('abc')===null);
check('zero_and_negative_preserved',number('0')===0&&number('-3.5')===-3.5);
const key='UNIT_KEY_ONLY_123456',secret='UNIT_SECRET_ONLY_123456',token='UNIT_TOKEN_ONLY_123456';
const calls=[];
const responses=[{access_token:token,scopes:'S'},{cur_cd:'USD',biz_dt:'20261210',dps_tot_amt:'1000',tot_acc_aset_wth_amt:'1005',pl_amt:'5',ac_no:'private-account'},
{nrec:'0',nxt_key:'',Occurs1:[]},{nrec:'1',nxt_key:'',Occurs1:[{occurs1_sym:'MESZ26',occurs1_exec_qty:'1',occurs1_exec_pric:'7000',occurs1_exec_tm:'20261210083515',occurs1_ord_no:'private-order'}]},
{nrec:'2',nxt_key:'',Occurs1:[{occurs1_prd_cd:'MES',occurs1_cls_pl_amt:'10',occurs1_net_pl_amt:'8'},{occurs1_prd_cd:'-',occurs1_cls_pl_amt:'10',occurs1_net_pl_amt:'8',occurs1_fee:'2'}]}];
const credentials={appKey:key,appSecret:secret};
const data=await query(credentials,async(url,options)=>{calls.push({url,options});return new Response(JSON.stringify(responses[calls.length-1]),{status:200})},undefined,async()=>{});
check('exact_five_read_endpoints',calls.length===5&&calls.every(c=>c.url.startsWith('https://apidemo.futures.co.kr/'))&&!calls.some(c=>c.url.endsWith('/order')));
check('credentials_released_from_input',credentials.appKey===null&&credentials.appSecret===null);
check('cumulative_total_not_double_counted',data.cumulative.total.realized===10&&data.cumulative.items.length===1);
check('empty_positions_confirmed',data.positions.complete&&data.positions.items.length===0);
check('actual_fill_fields_only',data.fills.items[0].filled_quantity===1&&data.fills.items[0].fill_price===7000);
check('no_credentials_identifiers_output',![key,secret,token,'private-account','private-order'].some(s=>JSON.stringify(data).includes(s)));
check('no_generated_strategy',!['history','thesis','decisions','networks'].some(k=>k in data));
let count=0;await assert.rejects(()=>query({appKey:key,appSecret:secret},async()=>{count++;return new Response(JSON.stringify({scopes:'R',access_token:token}))},undefined,async()=>{}));check('real_scope_blocked_before_reads',count===1);
const incomplete=transform({cumulative:{rows:responses[4].Occurs1,complete:false}},'now','19700101','20261210');check('partial_total_not_asserted',incomplete.cumulative.total===null);
const missing=transform({deposit:{raw:{cur_cd:'USD'}}},'now','19700101','20261210');check('missing_metrics_not_zero',missing.balance.unrealized===null&&missing.balance.equity===null);
let r=await handle(new Request('https://example.com/api/nh/query'),{});check('get_denied',r.status===405);
r=await handle(new Request('https://example.com/api/nh/query',{method:'POST',headers:{Origin:'https://evil.example','Content-Type':'application/json'},body:'{}'}),{});check('cross_origin_denied_before_db',r.status===403);
r=await handle(new Request('https://example.com/api/nh/query?appKey=bad',{method:'POST',headers:{Origin:'https://example.com','Content-Type':'application/json'},body:'{}'}),{});check('credentials_in_url_denied',r.status===403);
r=await handle(new Request('https://example.com/api/nh/query',{method:'POST',headers:{Origin:'https://example.com','Content-Type':'application/json'},body:JSON.stringify({appKey:key,appSecret:secret,host:'real'})}),{});check('host_injection_denied',r.status===400);
check('no_cache',r.headers.get('Cache-Control').includes('no-store'));
const bytes=s=>new TextEncoder().encode(s);
check('tls_http_content_length',await decodeHTTP(bytes('HTTP/1.1 200 OK\r\nContent-Length: 2\r\nContent-Type: application/json\r\n\r\n{}')).text()==='{}');
check('tls_http_chunked',await decodeHTTP(bytes('HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\n{}\r\n0\r\n\r\n')).text()==='{}');
for(const [name,raw] of Object.entries({incomplete_length:'HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\n{}',incomplete_chunk:'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n3\r\n{}\r\n0\r\n\r\n',conflicting_framing:'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nContent-Length: 2\r\n\r\n{}',unsupported_compression:'HTTP/1.1 200 OK\r\nContent-Encoding: gzip\r\n\r\n{}'})){
 assert.throws(()=>decodeHTTP(bytes(raw)));check(name+'_rejected',true);
}
const pagedCalls=[];let n=0;const paged=await query({appKey:key,appSecret:secret},async(url,options)=>{
 pagedCalls.push(url);n++;
 if(n===1)return Response.json({access_token:token,scopes:'S'});
 if(url.endsWith('/deposit'))return Response.json({cur_cd:'USD'});
 return Response.json({nrec:'1',nxt_key:'same-cursor',Occurs1:[{occurs1_prd_cd:'-',occurs1_cls_pl_amt:'9'}]});
},undefined,async()=>{});
check('repeated_cursor_cannot_create_confirmed_total',paged.cumulative.complete===false&&paged.cumulative.total===null&&pagedCalls.length===8);
let rejectedCalls=0;await assert.rejects(()=>query({appKey:key,appSecret:secret},async()=>{rejectedCalls++;return new Response('',{status:302,headers:{Location:'https://untrusted.example'}})},undefined,async()=>{}));check('redirect_not_followed',rejectedCalls===1);
const partial=await query({appKey:key,appSecret:secret},async(url)=>url.endsWith('/token')?Response.json({scopes:'S',access_token:token}):new Response('',{status:500}),undefined,async()=>{});
check('query_failures_not_fabricated_zero',partial.balance===null&&partial.cumulative===null&&partial.positions===null&&partial.fills===null&&partial.issues.length===4);
const positions=transform({positions:{complete:true,rows:[{occurs1_sym:'MESZ26',occurs1_trd_tp:'1',occurs1_opint_qty:'2',occurs1_avg_pric:'7000.25',occurs1_last_pric:'7001',occurs1_pl_amt:'7.5',occurs1_cur_cd:'USD',account:'private'},{occurs1_sym:'ZTZ26',occurs1_trd_tp:'2',occurs1_opint_qty:'1',occurs1_pl_amt:'-3'}]}},'now','19700101','20261210');
check('nonzero_position_fields',positions.positions.items[0].direction==='BUY'&&positions.positions.items[0].quantity===2&&positions.positions.items[0].unrealized===7.5&&positions.positions.items[1].direction==='SELL'&&positions.positions.items[1].unrealized===-3);
const separate=await Promise.all([111,222].map(async amount=>query({appKey:key+amount,appSecret:secret+amount},async(url,options)=>{
 if(url.endsWith('/token'))return Response.json({scopes:'S',access_token:token+amount});
 assert.equal(options.headers.Authorization,'Bearer '+token+amount);
 if(url.endsWith('/deposit'))return Response.json({cur_cd:'USD',tot_acc_aset_wth_amt:String(amount)});
 return Response.json({nrec:'0',nxt_key:'',Occurs1:[]});
},undefined,async()=>{})));
check('simultaneous_credentials_and_results_isolated',separate[0].balance.equity===111&&separate[1].balance.equity===222);
console.log(JSON.stringify({all_pass:true,checks:checks.length}));
