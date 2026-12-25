import requests,json,collections,re,time
from datetime import datetime,timedelta,timezone
S=requests.Session()
def g(u,**k):
    for i in range(3):
        try:
            t=time.time(); r=S.get(u,timeout=60,**k); return r
        except Exception as e: err=str(e)[:100]
    print("ERR",u,err)
now=datetime.now(timezone.utc)
for off in (0,12,24):
    t=(now-timedelta(hours=6+off)); t=t.replace(hour=0 if t.hour<12 else 12)
    d,h=f"{t:%Y%m%d}",f"{t:%H}"
    for s in (24,168,240):
        for kind in ("ef","ep","cf","pf","em"):
            r=g(f"https://storage.googleapis.com/ecmwf-open-data/{d}/{h}z/ifs/0p25/enfo/{d}{h}0000-{s}h-enfo-{kind}.index")
            if r is None or r.status_code!=200: print(d,h,s,kind,r and r.status_code); continue
            recs=[json.loads(x) for x in r.text.splitlines() if x[:1]=="{"]
            c=collections.defaultdict(set)
            for x in recs: c[(x.get("type"),x["param"],x.get("levtype"))].add(x.get("number") if x.get("levtype")=="sfc" else x.get("levelist"))
            print(d,h,s,kind,len(recs)); 
            if off==0 and s in(24,240):
                for k,v in sorted(c.items(),key=str): print("   ",k,len(v),sorted(map(str,v))[:16])
    b=f"https://nomads.ncep.noaa.gov/pub/data/nccf/com/naefs/prod/cmce.{d}/{h}/pgrb2ap5/"
    r=g(b); 
    if r is not None:
        n=re.findall(r'href="([^"]+)"',r.text); print("NOMADS",b,r.status_code,len(n)); 
        print("  members",sorted({x.split('.')[0] for x in n})[:40]); print("  f240", [x for x in n if 'f240' in x and 'geavg' in x])
        for f in ("cmc_geavg","cmc_gep01"):
            for fh in("024","240"):
                q=g(b+f"{f}.t{h}z.pgrb2a.0p50.f{fh}.idx"); print("   ",f,fh,q is not None and q.status_code)
                if q is not None and q.ok: print(q.text[:5000])
    for base in (f"https://dd.weather.gc.ca/{d}/WXO-DD/ensemble/geps/grib2/raw/{h}/",f"https://dd.weather.gc.ca/today/ensemble/geps/grib2/raw/{h}/"):
        r=g(base+"024/")
        n=re.findall(r'href="([^"]+grib2)"',r.text) if r is not None else []
        print("DD",base,r is not None and r.status_code,len(n))
        if off==0: print("\n".join(n))
        q=g(base+"240/"); print("   240h",q is not None and q.status_code, q is not None and len(re.findall('grib2"',q.text)))
        if n:
            f=[x for x in n if "TMP_TGL_2m" in x][0]; t0=time.time(); q=g(base+"024/"+f); print("  dl",f,q.status_code,len(q.content),time.time()-t0); break
