import pathlib, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
p = pathlib.Path(sys.argv[1]); key = sys.argv[2]; n = int(sys.argv[3]) if len(sys.argv) > 3 else 25
t = p.read_text(encoding="utf-8", errors="replace").splitlines()
for i, l in enumerate(t):
    if key in l:
        for j in range(i, min(i + n, len(t))):
            print("%4d %s" % (j + 1, t[j].rstrip()))
        break
else:
    print("not found:", key)
