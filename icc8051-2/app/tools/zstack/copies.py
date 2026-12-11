#!/usr/bin/env python3
"""copies.py <listdir> [<listdir2>] [-n N] [--fn STEP] [--show PATTERN]

Count, in the final listings (*.lst written by proj.sh, after optimize and the outliner), the
"computed in Rk, then copied" sequences that the destination-driven generator steps G1..G8
(HANDOFF_OTTIMIZZAZIONI.md) target. Shared code moved out by the outliner (??SubroutineN,
?ICC_*) appears once, as in the output. With a second directory (for example IAR's List_orig)
the counts are printed side by side.

For every pattern: occurrences, bytes of the instructions involved, and an estimate of the
bytes saved if the value had been computed in place. The estimate rule of each pattern is
printed with it and is meant to be conservative: a register whose liveness is unknown (end of a
straight-line region, a call that may read it) counts as live, and only the copy itself is
counted, not what a better register choice could save around it.

The listing parsing is the one of hist.py/fn.py (IAR listing format, also used by icc8051-2).
"""
import collections
import glob
import os
import re
import sys

INS = re.compile(r'^   \\   ([0-9A-F]{6})   ([0-9A-F.]{2,})\s+(\S+)\s*(.*)$')
LAB = re.compile(r'^   \\                     (\S+):\s*$')
ALU = {'ADD', 'ADDC', 'SUBB', 'ANL', 'ORL', 'XRL'}
UNCOND = {'LJMP', 'SJMP', 'AJMP', 'RET', 'RETI', 'JMP'}
CONDJ = {'JZ', 'JNZ', 'JC', 'JNC', 'JB', 'JNB', 'JBC', 'CJNE', 'DJNZ'}
EXIT_STUB = re.compile(r'^\?(ICC_LEAVE|ICC_FREE|ICC_POPDPTR|BANKED_LEAVE|BRET)')


def norm(o):
    """Operand: R0..R7 also written as direct 0x0..0x7 (bank 0)."""
    o = o.strip()
    m = re.fullmatch(r'0x([0-7])', o)
    if m:
        return 'R' + m.group(1)
    return o


class Ins:
    __slots__ = ('mn', 'ops', 'nb', 'func', 'reg', 'mod', 'idx', 'labels', 'labmap', 'memo')

    def __init__(self, mn, ops, nb):
        self.mn, self.ops, self.nb = mn, ops, nb
        self.labels = []

    def __repr__(self):
        return '%s %s' % (self.mn, ','.join(self.ops))


def target(i):
    t = i.ops[0] if i.ops else ''
    t = t.replace('& 0xFFFF', '').strip().strip('`')
    return t


def c_call(i):
    """A call (or tail jump) to a C function: banked relay, plain name, or ?CALL_IND."""
    if i.mn not in ('LCALL', 'ACALL', 'LJMP'):
        return False
    t = target(i)
    if t.endswith('::?relay'):
        return True
    if t == '?CALL_IND':
        return i.mn != 'LJMP'
    return not t.startswith('?') and not t.startswith('$') and i.mn != 'LJMP'


def is_reg(o):
    return re.fullmatch(r'R[0-7]', o) is not None


def is_v(o):
    return o.startswith('?V')


def parse(path):
    mod = os.path.basename(path)[:-4]
    out = []
    func = '?'
    pending = []
    for line in open(path, errors='replace'):
        m = LAB.match(line)
        if m:
            name = m.group(1).strip('`')
            if name.endswith('::?relay'):
                func = '[relay]'
            elif re.match(r'^\?\??Subroutine\d+(_\d+)?$', name) or (name.startswith('?') and not name.startswith('??')):
                func = '[shared %s]' % name
            elif not name.startswith('?'):
                func = name
            pending.append(name)
            continue
        m = INS.match(line)
        if not m:
            continue
        hexs, mn, rest = m.group(2), m.group(3), m.group(4)
        if mn in ('DC8', 'DC16', 'DC24', 'DC32', 'DB', 'DW', 'DS'):
            continue
        ops_s = rest.split(';')[0].strip() if '`' not in rest else rest.split('`;')[0] + '`'
        ops = [norm(o) for o in re.split(r',(?![^`]*`)', ops_s)] if ops_s else []
        i = Ins(mn, ops, len(hexs) // 2)
        i.func, i.mod, i.labels = func, mod, pending
        pending = []
        out.append(i)
    # straight-line regions: a label or an unconditional jump/return ends one
    r = 0
    for k, i in enumerate(out):
        i.idx = k
        if i.labels:
            r += 1
        i.reg = r
        if i.mn in UNCOND:
            r += 1
    if out:
        out[0].labmap = {l: i.idx for i in out for l in i.labels}
        out[0].memo = {}
    return out


def reads(i, r):
    """Does instruction i read register r (R0..R7)?"""
    ops = i.ops
    if i.mn in ('LCALL', 'ACALL'):
        # a C call reads its argument registers; a runtime or shared part may read anything
        return r in ('R1', 'R2', 'R3', 'R4', 'R5') or not c_call(i)
    if i.mn == 'MOV' and ops and ops[0] == r:
        return r in ops[1:] or ('@' + r) in ops[1:]
    return r in ops or ('@' + r) in ops


def writes(i, r):
    if i.mn in ('MOV', 'POP') and i.ops and i.ops[0] == r:
        return True
    if i.mn in ('INC', 'DEC', 'XCH', 'DJNZ') and i.ops and i.ops[0] == r:
        return True
    if i.mn == 'XCH' and len(i.ops) > 1 and i.ops[1] == r:
        return True
    if i.mn in ('LCALL', 'ACALL'):
        return r in ('R0', 'R1', 'R2', 'R3', 'R4', 'R5')
    return False


def is_exit(L, k):
    """Instruction k is a function exit (RET or a jump to a leave stub)."""
    i = L[k]
    if i.mn in ('RET', 'RETI'):
        return True
    return i.mn in ('LJMP', 'AJMP', 'SJMP') and bool(EXIT_STUB.match(target(i)))


def dead_after(L, k, r):
    """r is not read after instruction k: rewritten first, or the function exits. Unknown
    (another region, a call or subroutine that may read it) counts as live."""
    j = k + 1
    while j < len(L) and L[j].reg == L[k].reg:
        i = L[j]
        if is_exit(L, j):
            return True
        if i.mn in ('LCALL', 'ACALL'):
            return r == 'R0' and c_call(i)
        if reads(i, r):
            return False
        if writes(i, r):
            return True
        j += 1
    return False


def mov(i, d=None, s=None):
    return i.mn == 'MOV' and len(i.ops) == 2 and (d is None or d(i.ops[0])) and (s is None or s(i.ops[1]))


class Counter:
    def __init__(self):
        self.n = collections.Counter()
        self.b = collections.Counter()
        self.s = collections.Counter()
        self.fs = collections.defaultdict(collections.Counter)  # pattern -> func -> saved
        self.fb = collections.defaultdict(collections.Counter)  # pattern -> func -> bytes
        self.ex = collections.defaultdict(list)  # pattern -> examples

    def add(self, key, ins_list, saved):
        b = sum(i.nb for i in ins_list)
        f = '%s:%s' % (ins_list[0].mod, ins_list[0].func)
        self.n[key] += 1
        self.b[key] += b
        self.s[key] += saved
        self.fs[key][f] += saved
        self.fb[key][f] += b
        self.ex[key].append((f, saved, ' / '.join(map(str, ins_list)), ins_list[0].idx, ins_list[-1].idx))


PATTERNS = [
    # key, step, description, estimate rule
    ('G1a', 'G1', 'MOV A,Rk / MOV Rj,A into an argument register before a C call',
     '2 per pair when k=2..5 (value computed in Rj); 0 from R0/R1/R6/R7 (a local)'),
    ('G1b', 'G1', 'MOV ?Vn,Rk|A ... MOV Rj,?Vn round trip of a temporary (?Vn dead after) into an argument register',
     '2 per round trip (kept in a register: the 4 bytes become at most a 2-byte move)'),
    ('G1x', 'G1', '  (info) C calls / calls with >=1 G1a or G1b', '0'),
    ('G2a', 'G2', 'MOV A,R1 / MOV Rk,A right after a C call (byte result)',
     '2 when k=2..5 (result used from R1); 0 into R0/R6/R7 (a local)'),
    ('G2b', 'G2', '3-byte rotation R1..R3 -> R2..R4 right after a C call', '4 of 6'),
    ('G2c', 'G2', 'MOV A,R2 / MOV R1,A before RET / leave stub (byte return)', '2 (value computed in R1)'),
    ('G2d', 'G2', '3-byte R2..R4 -> R1..R3 before RET / leave stub', '4 of 6'),
    ('G3a', 'G3', 'MOV Rk,A|#k|dir / MOV ?Vn,Rk (value passes through Rk only to be stored)',
     '1 when Rk is dead after (MOV ?Vn,A|#k|dir directly), 0 otherwise'),
    ('G3x', 'G3', '  (info) all MOV ?Vn,Rk with k=2..5 not right after a C call', '0'),
    ('G4a', 'G4', 'MOV ?Vn,Rk|A temporary (dead after), read back by ALU A,?Vn or MOV A,?Vn + ALU',
     '2 (the save; operand kept in a free register)'),
    ('G5a', 'G5', 'MOV DPL,Rk / MOV DPH,Rj', '1 per byte whose Rk was just set from A|dir|#k and is dead after'),
    ('G5b', 'G5', '  (info) MOV Rk,DPL / MOV Rj,DPH', '0'),
    ('G5c', 'G5', 'round trip MOV Rk,DPL/DPH ... MOV DPL/DPH,Rk with DPTR unchanged', '4 (the reload pair)'),
    ('G5d', 'G5', '  (info) MOV DPL,A / MOV DPH,A (already direct)', '0'),
    ('G6a', 'G6', 'p++ through Rk: MOV Rk,p / ADD A,#c / ADDC / MOV DPL,Rk..',
     'bytes - (DPTR from p + c*INC DPTR + MOV p,DPL/DPH), if > 0'),
    ('G7a', 'G7', 'XRL A,#k / JNZ', '1 (CJNE A,#k,L)'),
    ('G7b', 'G7', '  (info) XRL A,#k / JZ', '0 (needs inverted layout)'),
    ('G7c', 'G7', 'MOV Rk,A / MOV A,Rk / Jcc or ORL+Jcc (value tested after a copy)',
     '1 (reload) + 1 if Rk dead'),
    ('G7d', 'G7', '  (info) CLR C / SUBB A,#k / JC|JNC', '0 (CJNE A,#k,$+3 / JC is also 5 bytes)'),
    ('G7e', 'G7', '  (info) CJNE A,#k,..', '0'),
    ('G7f', 'G7', '  (info) MOV A,Rk (k=2..5) + JZ/JNZ or XRL|ORL|ANL+Jcc: tested value materialised in R2..R5', '0'),
    ('G8a', 'G8', 'LCALL ?XLOAD_R2345 + 4x MOV ?Vn,R2..R5', '6 (MOV R0,#?Vn / LCALL ?L_MOV_X)'),
    ('G8b', 'G8', '4x MOV R2..R5,?Vn + LCALL ?XSTORE_R2345', '6 (MOV R0,#?Vn / LCALL ?L_MOV_TO_X)'),
    ('G8c', 'G8', '4x MOV R2..R5,?Vm + 4x MOV ?Vn,R2..R5 (area copy)', '4 (MOV ?Vn,?Vm x4)'),
    ('G8d', 'G8', '  (info) other 4x MOV ?Vn,R2..R5 / 4x MOV R2..R5,?Vn', '0'),
    ('G8e', 'G8', '  (info) LCALL ?XLOAD_R2345 / ?XSTORE_R2345', '0'),
]


def four(L, k, store):
    """4 consecutive moves between ?V and R2..R5 starting at k (stores ?V<-R, else loads)."""
    if k + 4 > len(L):
        return False
    seen = set()
    for j in range(k, k + 4):
        i = L[j]
        if i.reg != L[k].reg or i.mn != 'MOV' or len(i.ops) != 2:
            return False
        d, s = i.ops
        if store and not (is_v(d) and s in ('R2', 'R3', 'R4', 'R5')):
            return False
        if not store and not (is_v(s) and d in ('R2', 'R3', 'R4', 'R5')):
            return False
        seen.add(s if store else d)
    return len(seen) == 4


def count(L, C):
    n = len(L)
    used = set()
    calls = 0
    calls_g1 = 0
    for k, i in enumerate(L):
        # ---- G1: argument setup before a C call
        if c_call(i):
            calls += 1
            hit = False
            lo = k
            while lo - 1 >= 0 and L[lo - 1].reg == i.reg and k - lo < 40 and not c_call(L[lo - 1]):
                lo -= 1
            for j in range(lo, k - 1):
                a, b = L[j], L[j + 1]
                if mov(a, lambda d: d == 'A', is_reg) and mov(b, lambda d: d in ('R1', 'R2', 'R3', 'R4', 'R5'), lambda s: s == 'A') \
                        and a.ops[1] != b.ops[0] and b.reg == a.reg \
                        and not any(writes(L[t], b.ops[0]) for t in range(j + 2, k)) and j not in used:
                    C.add('G1a', [a, b], 2 if a.ops[1] in ('R2', 'R3', 'R4', 'R5') else 0)
                    used.add(j)
                    hit = True
            # round trips: the save may sit before nested calls of the same region
            lo2 = k
            while lo2 - 1 >= 0 and L[lo2 - 1].reg == i.reg and k - lo2 < 80:
                lo2 -= 1
            for t in range(lo, k):
                rl = L[t]
                if not mov(rl, lambda d: d in ('R1', 'R2', 'R3', 'R4', 'R5'), is_v):
                    continue
                if any(writes(L[u], rl.ops[0]) for u in range(t + 1, k)):
                    continue
                v = rl.ops[1]
                for s in range(t - 1, lo2 - 1, -1):
                    w = L[s]
                    if w.ops and w.ops[0] == v and w.mn in ('MOV', 'INC', 'DEC', 'POP', 'XCH'):
                        if mov(w, lambda d: True, lambda x: x == 'A' or is_reg(x)):
                            # temporary: ?Vn not read again later in the region
                            if dead_v_after(L, k, v):
                                C.add('G1b', [w, rl], 2)
                                hit = True
                        break
                    if v in w.ops:
                        break
            calls_g1 += hit
        # ---- G2: results after a call, returns before exits
        if c_call(i) and i.mn != 'LJMP' and k + 2 < n and L[k + 1].reg == i.reg:
            a, b = L[k + 1], L[k + 2]
            if mov(a, lambda d: d == 'A', lambda s: s == 'R1') and mov(b, is_reg, lambda s: s == 'A') and b.ops[0] != 'R1' and not b.labels:
                C.add('G2a', [a, b], 2 if b.ops[0] in ('R2', 'R3', 'R4', 'R5') else 0)
            seq = [str(x) for x in L[k + 1:k + 7]]
            if seq == ['MOV A,R3', 'MOV R4,A', 'MOV A,R2', 'MOV R3,A', 'MOV A,R1', 'MOV R2,A']:
                C.add('G2b', L[k + 1:k + 7], 4)
        if str(i) == 'MOV A,R2' and k + 1 < n and str(L[k + 1]) == 'MOV R1,A':
            j = k + 2
            three = [str(x) for x in L[k + 2:k + 6]] == ['MOV A,R3', 'MOV R2,A', 'MOV A,R4', 'MOV R3,A']
            if three:
                j = k + 6
            if j < n and exit_or_jump_to_exit(L, j):
                if three:
                    C.add('G2d', L[k:k + 6], 4)
                else:
                    C.add('G2c', L[k:k + 2], 2)
        # ---- G3: a value through Rk only to be stored into ?Vn
        if mov(i, is_v, lambda s: s in ('R2', 'R3', 'R4', 'R5')) and k > 0:
            p = L[k - 1]
            if not (c_call(p) or (k > 1 and c_call(L[k - 2]) and mov(p, is_v, is_reg))):
                C.add('G3x', [i], 0)
            if mov(p, lambda d: d == i.ops[1], lambda s: s == 'A' or s.startswith('#') or is_v(s) or s.startswith('0x')) \
                    and p.reg == i.reg and not i.labels:
                C.add('G3a', [p, i], 1 if dead_after(L, k, i.ops[1]) else 0)
        # ---- G4: temporary saved in ?Vn and read back by an ALU op
        if mov(i, is_v, lambda s: s == 'A' or s in ('R2', 'R3', 'R4', 'R5')):
            v = i.ops[0]
            for t in range(k + 1, min(n, k + 30)):
                u = L[t]
                if u.reg != i.reg:
                    break
                if v not in u.ops:
                    continue
                rd = None
                if u.mn in ALU and u.ops == ['A', v]:
                    rd = [u]
                elif str(u) == 'MOV A,' + v and t + 1 < n and L[t + 1].mn in ALU and L[t + 1].ops[0] == 'A' \
                        and L[t + 1].reg == i.reg:
                    rd = [u]
                if rd and dead_v_after(L, t, v):
                    C.add('G4a', [i] + rd, 2)
                break
        # ---- G5: addresses through R2/R3
        if k + 1 < n and L[k + 1].reg == i.reg and not L[k + 1].labels:
            a, b = i, L[k + 1]
            pa = {x.ops[0]: x.ops[1] for x in (a, b) if mov(x, lambda d: d in ('DPL', 'DPH'), is_reg)}
            if len(pa) == 2:
                saved = 0
                for x in (a, b):
                    r = x.ops[1]
                    # last writer of r in the region
                    for w in range(k - 1, -1, -1):
                        if L[w].reg != i.reg:
                            break
                        if writes(L[w], r):
                            if mov(L[w], lambda d: d == r, lambda s: s == 'A' or s.startswith('#') or is_v(s)) \
                                    and dead_after(L, k + 1, r):
                                saved += 1
                            break
                C.add('G5a', [a, b], saved)
                # round trip: MOV Rk,DPL / MOV Rj,DPH earlier, DPTR unchanged since
                for w in range(k - 1, -1, -1):
                    x = L[w]
                    if x.reg != i.reg:
                        break
                    if mov(x, lambda d: d == pa['DPL'], lambda s: s == 'DPL') and w + 1 < k and \
                            mov(L[w + 1], lambda d: d == pa['DPH'], lambda s: s == 'DPH'):
                        C.add('G5c', [x, L[w + 1], a, b], 4)
                        break
                    if 'DPTR' in x.ops or 'DPL' in x.ops or 'DPH' in x.ops or x.mn in ('LCALL', 'ACALL'):
                        if x.mn not in ('MOVX', 'MOVC'):
                            break
                    if any(writes(x, r) for r in pa.values()):
                        break
            if mov(a, is_reg, lambda s: s == 'DPL') and mov(b, is_reg, lambda s: s == 'DPH'):
                C.add('G5b', [a, b], 0)
        if mov(i, lambda d: d in ('DPL', 'DPH'), lambda s: s == 'A'):
            C.add('G5d', [i], 0)
        # ---- G6: p++ with the pointer copied to Rk/Rj, incremented, then moved to DPTR
        if i.mn == 'ADD' and len(i.ops) == 2 and i.ops[0] == 'A' and re.fullmatch(r'#0x[1-4]', i.ops[1]) and 1 <= k and k + 6 < n:
            s0, w0, s1, a1, w1 = L[k - 1], L[k + 1], L[k + 2], L[k + 3], L[k + 4]
            if all(x.reg == i.reg for x in (s0, w0, s1, a1, w1)) and mov(s0, lambda d: d == 'A', is_reg) \
                    and mov(w0, lambda d: True, lambda s: s == 'A') and mov(s1, lambda d: d == 'A', is_reg) \
                    and str(a1) == 'ADDC A,#0x0' and mov(w1, lambda d: True, lambda s: s == 'A'):
                rk, rj, p0, p1 = s0.ops[1], s1.ops[1], w0.ops[0], w1.ops[0]
                # the loads of rk/rj from p0/p1 just before
                lk = [x for x in L[max(0, k - 4):k - 1] if x.reg == i.reg and mov(x, lambda d: d in (rk, rj), lambda s: s in (p0, p1))]
                dp = [x for x in L[k + 5:k + 9] if x.reg == i.reg and mov(x, lambda d: d in ('DPL', 'DPH'), lambda s: s in (rk, rj))]
                if len(lk) == 2 and len(dp) == 2:
                    c = int(i.ops[1][1:], 16)
                    seq = lk + [s0, i, w0, s1, a1, w1] + dp
                    used_b = sum(x.nb for x in seq)
                    cost = lambda o: 2 if is_reg(o) else 3
                    iar = cost(p0) + cost(p1) + c + cost(p0) + cost(p1)
                    C.add('G6a', seq, max(0, used_b - iar))
        # ---- G7: conditions
        if i.mn == 'XRL' and i.ops[:1] == ['A'] and len(i.ops) == 2 and i.ops[1].startswith('#') and k + 1 < n:
            j = L[k + 1]
            if j.reg == i.reg and not j.labels:
                if j.mn == 'JNZ':
                    C.add('G7a', [i, j], 1)
                elif j.mn == 'JZ':
                    C.add('G7b', [i, j], 0)
        if mov(i, lambda d: d == 'A', is_reg) and k > 0 and k + 1 < n and not i.labels:
            p = L[k - 1]
            r = i.ops[1]
            j = L[k + 1]
            tail = None
            if j.mn in ('JZ', 'JNZ') and j.reg == i.reg:
                tail = [j]
            elif j.mn == 'ORL' and k + 2 < n and L[k + 2].mn in ('JZ', 'JNZ') and L[k + 2].reg == i.reg:
                tail = [j, L[k + 2]]
            if tail and mov(p, lambda d: d == r, lambda s: s == 'A') and p.reg == i.reg:
                C.add('G7c', [p, i] + tail, 1 + (1 if dead_after(L, k, r) else 0))
        if str(i) == 'CLR C' and k + 2 < n and L[k + 1].mn == 'SUBB' and L[k + 1].ops[1:2] and \
                L[k + 1].ops[1].startswith('#') and L[k + 2].mn in ('JC', 'JNC') and L[k + 2].reg == i.reg:
            C.add('G7d', L[k:k + 3], 0)
        if mov(i, lambda d: d == 'A', lambda s: s in ('R2', 'R3', 'R4', 'R5')) and k + 1 < n and L[k + 1].reg == i.reg:
            j = L[k + 1]
            if j.mn in ('JZ', 'JNZ') or (j.mn in ('XRL', 'ORL', 'ANL') and k + 2 < n and L[k + 2].mn in ('JZ', 'JNZ')):
                C.add('G7f', [i, j], 0)
        if i.mn == 'CJNE' and i.ops[:1] == ['A'] and i.ops[1].startswith('#'):
            C.add('G7e', [i], 0)
        # ---- G8: long values through R2..R5
        if i.mn == 'LCALL' and target(i) == '?XLOAD_R2345':
            C.add('G8e', [i], 0)
            if four(L, k + 1, True) and L[k + 1].reg == i.reg:
                C.add('G8a', [i] + L[k + 1:k + 5], 6)
                used.add(('s4', k + 1))
        if i.mn == 'LCALL' and target(i) == '?XSTORE_R2345':
            C.add('G8e', [i], 0)
            # loads right before, possibly with the DPTR setup in between
            for s in range(k - 4, max(-1, k - 10), -1):
                if s >= 0 and four(L, s, False) and L[s].reg == i.reg:
                    C.add('G8b', L[s:s + 4] + [i], 6)
                    used.add(('l4', s))
                    break
        if four(L, k, False) and four(L, k + 4, True):
            C.add('G8c', L[k:k + 8], 4)
            used.add(('l4', k))
            used.add(('s4', k + 4))
    for k in range(n):
        if four(L, k, True) and ('s4', k) not in used and (k == 0 or not four(L, k - 1, True)):
            C.add('G8d', L[k:k + 4], 0)
        if four(L, k, False) and ('l4', k) not in used and (k == 0 or not four(L, k - 1, False)):
            C.add('G8d', L[k:k + 4], 0)
    C.n['G1x'] += calls
    C.b['G1x'] += calls_g1


def sub_vrefs(L, label, seen=None):
    """?Vn referenced by the module code reached from `label` (a shared part or a _sub of the
    function: calls and jumps inside the module are followed, until RET)."""
    memo = L[0].memo if L else {}
    if label in memo:
        return memo[label]
    seen = set() if seen is None else seen
    if label in seen or label not in L[0].labmap:
        return set()
    seen.add(label)
    out = set()
    j = L[0].labmap[label]
    steps = 0
    while j < len(L) and steps < 400:
        i = L[j]
        out |= {o for o in i.ops if is_v(o)}
        if i.mn in ('LCALL', 'ACALL', 'LJMP', 'SJMP', 'AJMP') or i.mn in CONDJ:
            t = i.ops[-1].replace('& 0xFFFF', '').strip() if i.ops else ''
            if t in L[0].labmap:
                out |= sub_vrefs(L, t, seen)
        if i.mn in ('RET', 'RETI') or i.mn in ('LJMP', 'SJMP', 'AJMP'):
            break
        j += 1
        steps += 1
    memo[label] = out
    return out


def dead_v_after(L, t, v):
    """Heuristic for a temporary: after instruction t, the next reference to v in the same
    function (in listing order) is a write, or there is none. A call or jump to module code
    that references v counts as a read; jumps inside the function are not followed (a loop back
    edge could still read v)."""
    f = L[t].func
    for j in range(t + 1, len(L)):
        i = L[j]
        if i.func != f:
            return True
        if v in i.ops:
            return i.mn == 'MOV' and i.ops[0] == v and v not in i.ops[1:]
        tg = i.ops[-1].replace('& 0xFFFF', '').strip() if i.ops else ''
        if (i.mn in ('LCALL', 'ACALL') or 'Subroutine' in tg) and tg in L[0].labmap and v in sub_vrefs(L, tg):
            return False
    return True


def exit_or_jump_to_exit(L, j):
    """L[j] is an exit, or an unconditional jump to a label whose first instruction is one."""
    if is_exit(L, j):
        return True
    i = L[j]
    if i.mn in ('SJMP', 'LJMP', 'AJMP'):
        t = target(i)
        for x in L:  # labels are rare enough per module
            if t in x.labels:
                return is_exit(L, x.idx)
    return False


def run(d):
    C = Counter()
    total = 0
    for f in sorted(glob.glob(d + '/*.lst')):
        L = parse(f)
        total += sum(i.nb for i in L)
        count(L, C)
    return C, total


def main():
    args = [a for a in sys.argv[1:] if a != '-v']
    top = 10
    fnstep = None
    if '-n' in args:
        k = args.index('-n'); top = int(args[k + 1]); del args[k:k + 2]
    show = None
    if '--show' in args:
        k = args.index('--show'); show = args[k + 1]; del args[k:k + 2]
    if '--fn' in args:
        k = args.index('--fn'); fnstep = args[k + 1]; del args[k:k + 2]
    if not args:
        print(__doc__)
        sys.exit(1)
    res = [run(d) for d in args]
    C, total = res[0]
    if show:
        import random
        ex = C.ex[show]
        random.Random(1).shuffle(ex)
        for f, s, t, a, b in ex[:top]:
            print('%-50s %d  %s' % (f, s, t))
            if '-v' in sys.argv:
                L = parse(args[0] + '/' + f.split(':')[0] + '.lst')
                for i in L[max(0, a - 4):b + 3]:
                    print('      %s%s%s' % (' '.join(x + ': ' for x in i.labels), '>> ' if a <= i.idx <= b else '   ', i))
        return
    print('code bytes in listings: ' + '  '.join('%s %d' % (os.path.basename(d.rstrip('/')) or d, t)
                                                 for d, (_, t) in zip(args, res)))
    hdr = '%-4s %-5s %6s %6s %6s' % ('step', 'pat', 'n', 'bytes', 'saved')
    if len(res) > 1:
        hdr += ' | %6s %6s %6s' % ('n2', 'bytes2', 'saved2')
    print(hdr + '  description [estimate rule]')
    steps = collections.OrderedDict()
    for key, step, desc, rule in PATTERNS:
        row = '%-4s %-5s %6d %6d %6d' % (step, key, C.n[key], C.b[key], C.s[key])
        if len(res) > 1:
            C2 = res[1][0]
            row += ' | %6d %6d %6d' % (C2.n[key], C2.b[key], C2.s[key])
        if key == 'G1x':
            row = '%-4s %-5s %6d %6d %6s' % (step, key, C.n[key], C.b[key], '-')
            if len(res) > 1:
                row += ' | %6d %6d %6s' % (res[1][0].n[key], res[1][0].b[key], '-')
        print(row + '  %s [%s]' % (desc, rule))
        if key != 'G1x':
            s = steps.setdefault(step, [0, 0, 0, 0])
            s[0] += C.b[key] if C.s[key] else 0
            s[1] += C.s[key]
            if len(res) > 1:
                s[2] += res[1][0].b[key] if res[1][0].s[key] else 0
                s[3] += res[1][0].s[key]
    print('\nper step (bytes of the patterns with a saving / estimated saving):')
    for st, (b, s, b2, s2) in sorted(steps.items(), key=lambda x: -x[1][1]):
        print('  %-3s %6d %6d' % (st, b, s) + ('   | %6d %6d' % (b2, s2) if len(res) > 1 else ''))
    # top functions by estimated saving
    tot = collections.Counter()
    per = collections.defaultdict(collections.Counter)
    for key, step, _, _ in PATTERNS:
        if fnstep and step != fnstep and key != fnstep:
            continue
        for f, s in C.fs[key].items():
            tot[f] += s
            per[f][step] += s
    print('\ntop %d functions by estimated saving%s:' % (top, ' (' + fnstep + ')' if fnstep else ''))
    for f, s in tot.most_common(top):
        print('  %5d  %-55s %s' % (s, f, ' '.join('%s:%d' % kv for kv in sorted(per[f].items()) if kv[1])))


if __name__ == '__main__':
    main()
