import sys, struct, os
def cp_strings(path):
    data=open(path,'rb').read()
    if data[:4]!=b'\xca\xfe\xba\xbe': return []
    n=struct.unpack('>H',data[8:10])[0]; i=10; out=[]; idx=1
    while idx<n:
        tag=data[i]
        if tag==1:
            l=struct.unpack('>H',data[i+1:i+3])[0]; out.append(data[i+3:i+3+l].decode('utf-8','replace')); i+=3+l
        elif tag in (3,4): i+=5
        elif tag in (5,6): i+=9; idx+=1
        elif tag in (7,8,16,19,20): i+=3
        elif tag in (9,10,11,12,17,18): i+=5
        elif tag==15: i+=4
        else: break
        idx+=1
    return out
root=sys.argv[1]
for dp,_,fs in os.walk(root):
    for f in fs:
        if f.endswith('.class'):
            p=os.path.join(dp,f)
            rel=os.path.relpath(p,root)
            if any(k in rel for k in sys.argv[2:]) or not sys.argv[2:]:
                print('=== '+rel)
                for s in cp_strings(p):
                    if len(s)>1 and not s.startswith('(') and '/' not in s[:1]:
                        print('   ',s)
