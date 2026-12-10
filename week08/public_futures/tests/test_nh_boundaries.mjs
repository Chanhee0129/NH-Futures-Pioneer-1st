import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {registerHooks} from 'node:module';
import {handle} from '../lib/nh-query.mjs';

// Fixed synthetic values; this suite never contacts NH or uses account credentials.
const KEY='UNIT_BOUNDARY_KEY_123456',SECRET='UNIT_BOUNDARY_SECRET_123456',TOKEN='UNIT_BOUNDARY_TOKEN_123456';
const checks=[];
const check=(name,condition)=>{assert.ok(condition,name);checks.push(name)};
let calls=0;const stored=[];
function database(count=1){return {prepare(sql){return {bind(...values){stored.push({sql,values});return this},async first(){return {count}},async run(){return {meta:{changes:1}}}}}}}
const request=(body={appKey:KEY,appSecret:SECRET},extra={})=>new Request('https://test.example/api/nh/query',{method:'POST',headers:{Origin:'https://test.example','Content-Type':'application/json',...extra},body:JSON.stringify(body)});
const transport=async(url)=>{calls++;if(url.endsWith('/token'))return Response.json({scopes:'S',access_token:TOKEN});if(url.endsWith('/deposit'))return Response.json({cur_cd:'USD',tot_acc_aset_wth_amt:'123',ac_no:'UNIT_PRIVATE_ACCOUNT'});return Response.json({nrec:'0',nxt_key:'',Occurs1:[]})};
let response=await handle(request(),{DB:database()},transport);const result=await response.text();
check('authorized_demo_handler',response.status===200&&JSON.parse(result).data.balance.equity===123);
check('only_auth_and_four_reads',calls===5);
check('no_cookie_or_shared_session',!response.headers.has('Set-Cookie'));
check('no_secrets_or_identifiers_in_body',![KEY,SECRET,TOKEN,'UNIT_PRIVATE_ACCOUNT'].some(x=>result.includes(x)));
check('database_contains_only_rate_limit',stored.every(x=>x.sql.includes('enroll_limits'))&&![KEY,SECRET,TOKEN,'UNIT_PRIVATE_ACCOUNT'].some(x=>JSON.stringify(stored).includes(x)));
check('private_and_cdn_no_store',response.headers.get('Cache-Control').includes('private')&&response.headers.get('CDN-Cache-Control')==='no-store'&&response.headers.get('Cloudflare-CDN-Cache-Control')==='no-store');
calls=0;response=await handle(request(),{DB:database(61)},transport);check('rate_limit_before_nh',response.status===429&&calls===0);
response=await handle(request(),{},transport);check('missing_database_fails_closed',response.status===502&&calls===0);
response=await handle(request({}, {'Content-Length':'9000'}),{DB:database()},transport);check('request_length_limit',response.status===413&&calls===0);
response=await handle(request({appKey:KEY,appSecret:SECRET,account:'B'}),{DB:database()},transport);check('account_selector_rejected',response.status===400&&calls===0);
response=await handle(request({appKey:KEY,appSecret:SECRET,endpoint:'/order'}),{DB:database()},transport);check('order_injection_rejected',response.status===400&&calls===0);
response=await handle(new Request('https://test.example/api/nh/query',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({appKey:KEY,appSecret:SECRET})}),{DB:database()},transport);check('missing_origin_rejected',response.status===403&&calls===0);
response=await handle(request(undefined,{'Sec-Fetch-Site':'cross-site'}),{DB:database()},transport);check('cross_site_rejected',response.status===403&&calls===0);

// Stub the Cloudflare socket module and test the actual transport's pre-connect boundary.
globalThis.__saSocketCalls=0;
const hooks=registerHooks({resolve(specifier,context,next){if(specifier==='cloudflare:sockets')return {url:'data:text/javascript,export function connect(){globalThis.__saSocketCalls++;throw Error("TEST_NO_NETWORK")}',shortCircuit:true};return next(specifier,context)}});
const {nhTransport}=await import('../lib/nh-transport.mjs');
const options={method:'POST',body:'{}',headers:{'Content-Type':'application/json'}};
for(const [name,url] of Object.entries({real_host:'https://api.futures.co.kr/auth-service/v1/token',order:'https://apidemo.futures.co.kr/trade/v1/overseas/order',cancel:'https://apidemo.futures.co.kr/trade/v1/overseas/cancel',plain_http:'http://apidemo.futures.co.kr/auth-service/v1/token',custom_port:'https://apidemo.futures.co.kr:8443/auth-service/v1/token',userinfo:'https://user@apidemo.futures.co.kr/auth-service/v1/token',query:'https://apidemo.futures.co.kr/auth-service/v1/token?host=other'})){
 await assert.rejects(()=>nhTransport(url,options),/endpoint_blocked/);check(name+'_blocked_before_socket',globalThis.__saSocketCalls===0);
}
await assert.rejects(()=>nhTransport('https://apidemo.futures.co.kr/auth-service/v1/token',{...options,headers:{'X-Forwarded-Host':'evil.example'}}),/header_blocked/);check('header_injection_blocked',globalThis.__saSocketCalls===0);
hooks.deregister();
const source=await readFile(new URL('../lib/nh-transport.mjs',import.meta.url),'utf8');
check('tls_required',source.includes("secureTransport:'on'")&&source.includes('port:443'));
console.log(JSON.stringify({all_pass:true,checks:checks.length,nh_requests:0}));
