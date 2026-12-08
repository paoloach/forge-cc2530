import re,sys,glob,os
def sz(p):
    t=open(p,errors='replace').read()
    d={}
    for m in re.finditer(r'^\s*([\d ]+?)\s+bytes?\s+(?:of|in segment)\s+(\w+)',t,re.M):
        d[m.group(2)]=d.get(m.group(2),0)+int(m.group(1).replace(' ','').replace('\xa0',''))
    return d
O,M=sys.argv[1],sys.argv[2]
rows=[];to=tm=0
for f in sorted(glob.glob(O+'/*.lst')):
    n=os.path.basename(f)
    g=M+'/'+n
    if not os.path.exists(g): continue
    a,b=sz(f),sz(g)
    ko=a.get('BANKED_CODE',0)+a.get('NEAR_CODE',0)+a.get('RCODE',0); km=b.get('BANKED_CODE',0)+b.get('NEAR_CODE',0)+b.get('RCODE',0)
    rows.append((km-ko,n,ko,km));to+=ko;tm+=km
rows.sort(reverse=True)
print('total orig',to,'mine',tm)
for r in rows[:25]: print(r)
print('...');
for r in rows[-5:]: print(r)
