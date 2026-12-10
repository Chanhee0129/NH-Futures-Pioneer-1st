import {decodeHTTP} from './nh-http.mjs';
import {connect} from 'cloudflare:sockets';

const HOST='apidemo.futures.co.kr';
const PATHS=new Set(['/auth-service/v1/token',...['deposit','open-interest','order-history','cumulative-pl'].map(s=>'/trade/v1/overseas/'+s)]);
const LIMIT=2100000;
const encoder=new TextEncoder();
export async function nhTransport(url,options){
 const u=new URL(url);
 if(u.protocol!=='https:'||u.hostname!==HOST||u.port||u.username||u.password||u.search||u.hash||!PATHS.has(u.pathname)||options.method!=='POST')throw Error('endpoint_blocked');
 if(options.signal?.aborted)throw new DOMException('Aborted','AbortError');
 const body=encoder.encode(options.body),headers=new Headers(options.headers);
 for(const [name,value] of headers){if(!['content-type','accept','user-agent','authorization','cache-control'].includes(name)||/[\r\n]/.test(value))throw Error('header_blocked')}
 let socket;
 const close=()=>{try{socket?.close().catch(()=>{})}catch{}};
 const timer=setTimeout(close,20000);options.signal?.addEventListener('abort',close,{once:true});
 try{
  socket=connect({hostname:HOST,port:443},{secureTransport:'on',allowHalfOpen:false});
  await socket.opened;
  const request=`POST ${u.pathname} HTTP/1.1\r\nHost: ${HOST}\r\nConnection: close\r\nAccept-Encoding: identity\r\nContent-Length: ${body.length}\r\n`+Array.from(headers,([k,v])=>`${k}: ${v}\r\n`).join('')+'\r\n';
  const writer=socket.writable.getWriter();await writer.write(encoder.encode(request));await writer.write(body);writer.releaseLock();
  const reader=socket.readable.getReader(),chunks=[];let size=0;
  while(true){const {done,value}=await reader.read();if(done)break;size+=value.length;if(size>LIMIT)throw Error('response_size');chunks.push(value)}
  const bytes=new Uint8Array(size);let at=0;for(const c of chunks){bytes.set(c,at);at+=c.length}
  if(options.signal?.aborted)throw new DOMException('Aborted','AbortError');
  return decodeHTTP(bytes);
 }finally{clearTimeout(timer);options.signal?.removeEventListener('abort',close);close()}
}
