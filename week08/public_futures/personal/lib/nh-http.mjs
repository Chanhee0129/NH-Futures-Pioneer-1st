const LIMIT=2100000;
export function decodeHTTP(bytes){
 const binary=new TextDecoder('iso-8859-1').decode(bytes);
 const boundary=binary.indexOf('\r\n\r\n');
 if(boundary<0||boundary>32768)throw Error('invalid_http');
 const lines=binary.slice(0,boundary).split('\r\n'),match=/^HTTP\/1\.[01] (\d{3})(?: |$)/.exec(lines.shift());
 if(!match)throw Error('invalid_http');
 const headers=new Headers();
 for(const line of lines){const i=line.indexOf(':');if(i<1)throw Error('invalid_http');headers.append(line.slice(0,i),line.slice(i+1).trim())}
 if(headers.get('content-encoding')&&!/^identity$/i.test(headers.get('content-encoding')))throw Error('encoding_unsupported');
 let body=bytes.slice(boundary+4);
 if(headers.get('transfer-encoding')){
  if(headers.get('transfer-encoding').toLowerCase()!=='chunked'||headers.has('content-length'))throw Error('invalid_framing');
  const chunks=[];let offset=0,size=0;
  while(true){
   let end=offset;while(end+1<body.length&&!(body[end]===13&&body[end+1]===10))end++;
   const line=new TextDecoder().decode(body.slice(offset,end));
   if(!/^[0-9a-fA-F]{1,8}(?:;[^\r\n]*)?$/.test(line)||end+1>=body.length)throw Error('invalid_chunk');
   const n=parseInt(line,16);offset=end+2;
   if(n===0){if(offset+2>body.length)throw Error('incomplete_chunk');break}
   if(offset+n+2>body.length||body[offset+n]!==13||body[offset+n+1]!==10)throw Error('incomplete_chunk');
   size+=n;if(size>LIMIT)throw Error('response_size');chunks.push(body.slice(offset,offset+n));offset+=n+2;
  }
  body=new Uint8Array(size);let at=0;for(const c of chunks){body.set(c,at);at+=c.length}
  headers.delete('transfer-encoding');
 }else if(headers.has('content-length')){
  const length=headers.get('content-length');if(!/^\d+$/.test(length)||Number(length)!==body.length)throw Error('incomplete_response');
 }
 headers.set('Content-Length',String(body.length));
 return new Response(body,{status:Number(match[1]),headers});
}
