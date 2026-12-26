import requests,json
r=requests.post("https://data.rcc-acis.org/StnData",json={"sid":"PHLthr","sdate":"1884-01-01","edate":"2026-12-25","elems":[{"name":"snow"},{"name":"maxt"},{"name":"mint"},{"name":"pcpn"},{"name":"snwd"}]},timeout=120).json()["data"]
f=lambda v:0.0 if v in("T","M","S") else float(str(v).rstrip("A"))
d=[(x[0],f(x[1])) for x in r]; ev=[]; cur=[]
for i,(k,s) in enumerate(d):
    if s>0 or r[i][1]=="T" and cur and s==0 and i+1<len(d) and d[i+1][1]>0 and False: cur.append((k,s))
    elif cur: ev.append((round(sum(q[1] for q in cur),1),cur)); cur=[]
ev.sort(key=lambda e:-e[0])
for t,c in ev[:15]: print(t,c)
idx={x[0]:x for x in r}
for t,c in ev[:8]:
    for k,_ in c: print("DAY",idx[k])
for u in ["https://mesonet.agron.iastate.edu/archive/data/1996/01/07/GIS/uscomp/n0r_199601071800.png","https://mesonet.agron.iastate.edu/archive/data/1996/01/08/GIS/uscomp/n0r_199601080000.png","https://mesonet.agron.iastate.edu/archive/data/2009/12/19/GIS/uscomp/n0r_200912191800.png","https://mesonet.agron.iastate.edu/archive/data/2010/02/06/GIS/uscomp/n0r_201002060600.png","https://mesonet.agron.iastate.edu/archive/data/2016/01/23/GIS/uscomp/n0q_201601231200.png","https://mesonet.agron.iastate.edu/archive/data/2010/02/06/GIS/uscomp/n0r_201002060600.wld"]:
    a=requests.get(u,timeout=60); print("RAD",u[-28:],a.status_code,len(a.content),a.text[:120] if u.endswith("wld") else "")
import re
for y in ("1996/01/07","2009/12/19","1995/02/04"):
    a=requests.get(f"https://mesonet.agron.iastate.edu/archive/data/{y}/GIS/uscomp/",timeout=60); print("LIST",y,a.status_code,sorted(set(re.findall(r'n0[rq]_\d+\.png',a.text)))[:3],len(set(re.findall(r'n0[rq]_\d+\.png',a.text))))
for p in ("1996/01/07/KDIX","1996/01/08/KDOX","2010/02/06/KDIX"):
    a=requests.get(f"https://unidata-nexrad-level2.s3.amazonaws.com/?list-type=2&prefix={p}/&max-keys=5",timeout=60); print("L2",p,a.status_code,re.findall(r"<Key>([^<]*)",a.text)[:3])
