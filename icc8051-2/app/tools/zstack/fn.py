import re,sys,glob,os
def fns(p):
    t=open(p,errors='replace').read()
    i=t.rfind('Maximum stack usage') 
    d={}
    for m in re.finditer(r'^\s+(\d+)\s+(\S+)\s*$',t,re.M):
        if '::?relay' in m.group(2): continue
        d[m.group(2)]=int(m.group(1))
    return d
O,M=sys.argv[1],sys.argv[2]
rows=[]
for f in glob.glob(O+'/*.lst'):
    n=os.path.basename(f); g=M+'/'+n
    if not os.path.exists(g): continue
    a,b=fns(f),fns(g)
    for k in a:
        if k in b: rows.append((b[k]-a[k],n[:-4],k,a[k],b[k]))
rows.sort(reverse=True)
print(len(rows),'funcs; sum diff',sum(r[0] for r in rows))
for r in rows[:int(sys.argv[3])]: print(r)
