"""Write a copy of the IDE command file whose list/object outputs go to another folder.
usage: mkcmd.py <src.tmp> <dst.tmp> <outdir>"""
import re, sys
src, dst, out = sys.argv[1], sys.argv[2], sys.argv[3]
t = open(src, encoding="latin-1").read()
t = re.sub(r'"-lC" "[^"]*"', lambda m: '"-lC" "%s\\List"' % out, t)
t = re.sub(r'"-lA" "[^"]*"', lambda m: '"-lA" "%s\\List"' % out, t)
t = re.sub(r'"-o" "[^"]*"', lambda m: '"-o" "%s\\Obj"' % out, t)
open(dst, "w", encoding="latin-1", newline="").write(t)
