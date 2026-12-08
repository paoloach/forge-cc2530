import re,sys,glob,collections
def h(d):
    c=collections.Counter(); b=collections.Counter()
    for f in glob.glob(d+'/*.lst'):
        for l in open(f,errors='replace'):
            m=re.match(r'^   \\   ([0-9A-F]{6})   ([0-9A-F]{2,}|\.\.\.\.[0-9A-F.]*)\s+(\w+)\s*(.*)',l)
            if not m: continue
            hexs=m.group(2); n=len(hexs)//2
            op=m.group(3); a=m.group(4).split(';')[0].strip()
            k=op
            c[k]+=1; b[k]+=n
            if op=='LCALL' and 'Subroutine' in a: c['LCALL sub']+=1;b['LCALL sub']+=n
            if op=='MOV' and '?V' in a: c['MOV ?V']+=1;b['MOV ?V']+=n
            if op=='LJMP' : c['LJMP']+=0
            if '$+5' in a: c['$+5']+=1
            if op=='ADD' and a.endswith('#0x1'): c['ADD #1']+=1
            if op in('PUSH','POP') and 'DP' in a: c['PUSHPOP DP']+=1;b['PUSHPOP DP']+=n
    return c,b
a,ab=h(sys.argv[1]); m,mb=h(sys.argv[2])
keys=sorted(set(a)|set(m),key=lambda k:-(abs(mb[k]-ab[k]) if k in ab or k in mb else 0))
print('%-12s %8s %8s %8s %8s'%('op','n_orig','n_mine','B_orig','B_mine'))
for k in keys[:32]: print('%-12s %8d %8d %8d %8d'%(k,a[k],m[k],ab[k],mb[k]))
