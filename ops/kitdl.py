# -*- coding: utf-8 -*-
import pathlib,json,urllib.request,time,sys
root=pathlib.Path(__file__).resolve().parents[1]
key=json.loads((root/"credentials.json").read_text(encoding="utf-8-sig"))["keys"]["https://make.fun"]["key"]
u="https://make.fun/c/best-soccer-game-20261207-1600/kit?phase=final"
p=pathlib.Path(r"D:\tmp\kit_soccer.tgz"); log=root/"logs"/"kitdl.log"
def w(m):
    with open(log,"a",encoding="utf-8") as f: f.write("%s %s\n"%(time.strftime("%H:%M:%S"),m))
total=None
for attempt in range(1,40):
    pos=p.stat().st_size if p.exists() else 0
    hdr={"x-api-key":key}
    if pos: hdr["Range"]="bytes=%d-"%(pos)
    try:
        r=urllib.request.urlopen(urllib.request.Request(u,headers=hdr),timeout=120)
    except Exception as e:
        w("open_err %s"%str(e)[:70]); time.sleep(4); continue
    cr=r.headers.get("Content-Range"); cl=r.headers.get("Content-Length")
    if cr and "/" in cr: total=int(cr.split("/")[-1])
    w("try%d pos=%d http=%s len=%s total=%s"%(attempt,pos,r.status,cl,total))
    with open(p,"ab" if pos else "wb") as f:
        try:
            while True:
                b=r.read(1<<20)
                if not b: break
                f.write(b)
                if f.tell()%(10<<20)<(1<<20): w("size=%.1fMB"%(f.tell()/2**20))
        except Exception as e:
            w("read_err %s"%str(e)[:60])
    size=p.stat().st_size
    w("now=%.1fMB"%(size/2**20))
    if total and size>=total: w("DONE total=%d"%total); break
    time.sleep(3)
