import random, sys
random.seed(int(sys.argv[1]) if len(sys.argv) > 1 else 7)
NF = 12
out = []
out.append('#include "t.h"')
out.append('// Generated sparse byte switches (tools/gen_switchsparse.py, seed 7): values computed before the')
out.append('// switch and read only inside case bodies (reached only through the table), signed and')
out.append('// unsigned selectors, ranges and singles sharing targets, with and without default.')
out.append('static volatile u8 va, vb;')
out.append('static u8 sink;')
out.append('static void touch(u8 x) { sink ^= x; }')
for f in range(NF):
    signed = f % 3 == 2
    sel_t = 's8' if signed else 'u8'
    lo, hi = (-128, 127) if signed else (0, 255)
    ntargets = random.randint(3, 7)
    vals = set()
    groups = []
    for t in range(ntargets):
        g = []
        for _ in range(random.randint(1, 3)):
            if random.random() < 0.5:
                a = random.randint(lo, hi - 6); b = a + random.randint(1, 6)
                rng = list(range(a, b + 1))
            else:
                rng = [random.randint(lo, hi)]
            rng = [v for v in rng if v not in vals]
            vals.update(rng)
            g += rng
        if g:
            groups.append(g)
    has_def = f % 2 == 0
    call = f % 4 == 1
    out.append(f'static u8 sw{f}({sel_t} s, u8 a, u8 b)')
    out.append('{')
    out.append('  u8 t = (u8)(a + b);')
    out.append('  u8 u = (u8)(a ^ (b << 1));')
    out.append('  u8 w = (u8)(a - b);')
    if call:
        out.append('  touch(t);')
    out.append('  switch (s) {')
    for k, g in enumerate(groups):
        labels = ' '.join(f'case {v}:' for v in sorted(g))
        out.append(f'  {labels}')
        expr = random.choice(['t', 'u', 'w', '(u8)(t + u)', '(u8)(u - w)', '(u8)(t ^ w)', f'(u8)(t + {k})'])
        kind = random.random()
        if kind < 0.4:
            out.append(f'    return {expr};')
        elif kind < 0.8:
            out.append(f'    t = {expr}; break;')
        else:
            out.append(f'    w = (u8)({expr} + 3);  /* fall through */')
    if has_def:
        out.append('  default:')
        out.append('    u = (u8)(u + w); break;')
    out.append('  }')
    out.append('  return (u8)(t + u + w);')
    out.append('}')
out.append('int main(void)')
out.append('{')
out.append('  u16 i;')
for f in range(NF):
    cast = 's8' if f % 3 == 2 else 'u8'
    out.append(f'  for (i = 0; i < 256; i++) {{ va = (u8)i; vb = (u8)(i * 7 + {f}); p8(sw{f}(({cast})va, va, vb)); }}')
    out.append('  nl();')
out.append('  p8(sink); nl();')
out.append('  done();')
out.append('  return 0;')
out.append('}')
print('\n'.join(out))
