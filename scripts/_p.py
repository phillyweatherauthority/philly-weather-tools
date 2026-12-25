import requests,re,json,numpy as np
S=requests.Session(); S.headers["User-Agent"]="Mozilla/5.0"
r=S.post("https://data.rcc-acis.org/StnData",json={"sid":"PHLthr","sdate":"1949-07","edate":"2026-11","elems":[{"name":"snow","interval":"mly","duration":"mly","reduce":{"reduce":"sum","add":"mcnt"}},{"name":"avgt","interval":"mly","duration":"mly","reduce":{"reduce":"mean","add":"mcnt"}},{"name":"pcpn","interval":"mly","duration":"mly","reduce":{"reduce":"sum","add":"mcnt"}}]},timeout=90)
print(r.status_code,json.dumps(r.json())[:600])
d={}
for m,s,t,p in r.json()["data"]:
    f=lambda x:0.0 if x[0]=="T" else (float(x[0]) if x[0] not in("M","S") else np.nan)
    d[m]=(f(s),f(t),f(p),s[1],t[1])
oni={}
for ln in S.get("https://www.cpc.ncep.noaa.gov/data/indices/oni.ascii.txt").text.splitlines()[1:]:
    a=ln.split(); oni[(a[0],int(a[1]))]=float(a[3])
R=S.get("https://www.cpc.ncep.noaa.gov/data/indices/RONI.ascii.txt"); print("RONI",R.status_code,R.text[:200],R.text[-200:])
for y in range(1950,2026):
    ks=[f"{y}-{m:02d}" for m in range(7,13)]+[f"{y+1}-{m:02d}" for m in range(1,7)]
    if any(k not in d for k in ks): print(y,"missing"); continue
    sn=sum(d[k][0] for k in ks); w=[f"{y}-12",f"{y+1}-01",f"{y+1}-02"]
    print("ROW",y,round(sn,1),round(np.mean([d[k][1] for k in w]),1),round(sum(d[k][2] for k in w),2),oni.get(("DJF",y+1)),"miss",sum(d[k][3] for k in ks),max(d[k][0] for k in ks))
for u in("https://www.whoi.edu/wp-content/uploads/2018/11/ElNinoLaNina_83611_250533_410915.jpg","https://www.climate.gov/sites/default/files/ENSOPageWhatisElNinoTest_0.png","https://www.climate.gov/sites/default/files/styles/full_width_620_alternate_image/public/Fig3_ENSOindices_SST_610.png?itok=IgBUyod_","https://ggweather.com/enso/oni.png"):
    try: q=S.get(u,timeout=30); print(q.status_code,q.headers.get("content-type"),q.headers.get("last-modified"),u)
    except Exception as e: print("ERR",u,str(e)[:60])
