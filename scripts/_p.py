import requests,json,numpy as np
S=requests.Session(); S.headers["User-Agent"]="Mozilla/5.0"
print(json.dumps(S.post("https://data.rcc-acis.org/StnMeta",json={"sids":"PHLthr","meta":"name,valid_daterange,sids,ll","elems":"snow,avgt,pcpn"}).json())[:500])
r=S.post("https://data.rcc-acis.org/StnData",json={"sid":"PHLthr","sdate":"1872-01","edate":"2026-11","elems":[{"name":n,"interval":"mly","duration":"mly","reduce":{"reduce":q,"add":"mcnt"}} for n,q in(("snow","sum"),("avgt","mean"),("pcpn","sum"),("snow","max"))]},timeout=90)
for m,s,t,p,x in r.json()["data"]: print("MON",m,s[0],s[1],t[0],t[1],p[0],p[1],x[0])
for u in("https://psl.noaa.gov/gcos_wgsp/Timeseries/Data/nino34.long.data","https://psl.noaa.gov/data/timeseries/month/data/nino34.long.data","https://psl.noaa.gov/data/timeseries/month/data/ersst.v5.nino34.data","https://psl.noaa.gov/gcos_wgsp/Timeseries/Data/nino34.long.anom.data"):
    q=S.get(u,timeout=60); print("SRC",q.status_code,u,q.text[:80].replace("\n"," | "))
    if q.ok and "anom" not in u and "ersst" not in u:
        for ln in q.text.splitlines():
            a=ln.split()
            if len(a)==13: print("NINO",*a)
        break
for ln in S.get("https://www.cpc.ncep.noaa.gov/data/indices/oni.ascii.txt").text.splitlines()[1:]:
    a=ln.split()
    if a[0]=="DJF": print("ONI",a[1],a[3])
