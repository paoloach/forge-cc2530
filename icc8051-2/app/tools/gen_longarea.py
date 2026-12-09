import random,sys
# gen_longarea.py <seed>: a random test of long locals, 32-bit area operations and +=/-= chains
# (ICC_NOLONGAREA/ICC_NOLONGADD), e.g. python3 tools/gen_longarea.py 7 > /tmp/la/la7.c, then
# tools/exectest_linux.sh --tests /tmp/la. The fuzzer rarely produces these shapes.
r=random.Random(int(sys.argv[1]))
L32=['x','y','z','s']; L16=['p','q']; L8=['c8','d8']
def atom32():
    k=r.randrange(9)
    if k<3: return r.choice(L32)
    if k==3: return r.choice(['a','b'])
    if k==4: return '(u32)'+r.choice(L16+L8)
    if k==5: return str(r.choice([0,1,3,60,255,256,3600,86400,100003,0x7FFFFFFF,0xFFFFFFFF]))+'UL'
    if k==6: return 'g'+r.choice(['x','y'])
    if k==7: return 'vb8'
    return 'id32('+r.choice(L32+['a'])+')'
def e32(d=0):
    if d>2 or r.random()<0.3: return atom32()
    op=r.choice(['*','/','%','+','-','+','*','^'])
    a,b=e32(d+1),e32(d+1)
    if op in '/%': b='(%s | 1)'%b
    return '(%s %s %s)'%(a,op,b)
def stmt(depth=0):
    k=r.randrange(12)
    v=r.choice(L32)
    if k<3: return '%s = %s;'%(v,e32())
    if k<6: return '%s %s= %s;'%(v,r.choice(['+','-','+','*']),e32())
    if k==6: return '%s = (u16)%s;'%(r.choice(L16),e32())
    if k==7: return '%s = (u8)%s;'%(r.choice(L8),e32())
    if k==8 and depth<2:
        iv='i%d'%depth; return 'for (%s = 0; %s < %d; %s++) { %s %s }'%(iv,iv,r.randrange(1,4),iv,stmt(depth+1),stmt(depth+1))
    if k==9 and depth<2:
        return 'if (%s & 1) { %s } else { %s }'%(atom32(),stmt(depth+1),stmt(depth+1))
    if k==10: return 'p32(%s);'%v
    return '{ u32 t = %s; %s += t * %s; }'%(e32(),v,atom32())
print('#include "t.h"')
print('u32 gx = 0x12345UL, gy = 77UL; volatile u8 vb8 = 200;')
print('u32 id32(u32 v) { return v; }')
nf=6
for f in range(nf):
    print('u32 f%d(u32 a, u32 b)\n{'%f)
    print('  u32 x = a, y = b, z = 5, s = 0; u16 p = (u16)a, q = 9; u8 c8 = (u8)b, d8 = 3; u8 i0, i1;')
    for _ in range(r.randrange(4,10)): print('  '+stmt())
    print('  return x ^ y ^ z ^ s ^ p ^ q ^ c8 ^ d8;\n}')
print('static const u32 vals[] = {0, 1, 59, 3600, 86401, 0x7FFFFFFFUL, 0x80000000UL, 0xFFFFFFFFUL, 0x12345678UL};')
print('int main(void)\n{\n  u8 i, j;\n  for (i = 0; i < 9; i += 2) for (j = 1; j < 9; j += 3) {')
for f in range(nf): print('    p32(f%d(vals[i], vals[j]));'%f)
print('    nl();\n  }\n  done();\n  return 0;\n}')
