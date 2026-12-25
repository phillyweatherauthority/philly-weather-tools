import requests,json,re
from datetime import datetime,timedelta,timezone
import numpy as np, eccodes
S=requests.Session()
G="https://storage.googleapis.com/ecmwf-open-data"
def g(u,**k):
    for i in range(4):
        try: return S.get(u,timeout=90,**k)
        except Exception as e: err=e
    raise err
def msgs(b):
    o=0
    while o<len(b):
        n=int.from_bytes(b[o+8:o+16],"big"); yield b[o:o+n]; o+=n
def dec(m):
    h=eccodes.codes_new_from_message(m); K={}
    for k in("shortName","units","stepRange","perturbationNumber","Ni","Nj","latitudeOfFirstGridPointInDegrees","longitudeOfFirstGridPointInDegrees","jScansPositively","iDirectionIncrementInDegrees","parameterCategory","parameterNumber","typeOfStatisticalProcessing"):
        try:K[k]=eccodes.codes_get(h,k)
        except Exception:K[k]=None
    v=eccodes.codes_get_values(h).reshape(K["Nj"],K["Ni"]); eccodes.codes_release(h); return K,v
d="20261225"
for s in (6,24,168,240):
    for x in ("index","grib2"):
        r=requests.head(f"{G}/{d}/00z/ifs/0p25/enfo/{d}000000-{s}h-enfo-ef.{x}"); print("ENS",s,x,r.headers.get("Last-Modified"),r.headers.get("Content-Length"))
r=requests.head(f"{G}/{d}/00z/aifs-ens/0p25/enfo/{d}000000-240h-enfo-pf.index"); print("AIFSENS 240",r.headers.get("Last-Modified"))
r=requests.head(f"{G}/{d}/00z/ifs/0p25/oper/{d}000000-240h-oper-fc.index"); print("IFS 240",r.headers.get("Last-Modified"))
N=f"https://nomads.ncep.noaa.gov/pub/data/nccf/com/naefs/prod/cmce.{d}/00/pgrb2ap5/cmc_geavg.t00z.pgrb2a.0p50.f240"
r=requests.head(N); print("NOMADS geavg240",r.headers.get("Last-Modified"),r.headers.get("Content-Length"))
for x in ("20261225","20261215","20261205","20261126","20261120"):
    print("DD keep",x,g(f"https://dd.weather.gc.ca/{x}/WXO-DD/ensemble/geps/grib2/raw/00/168/").status_code)
for x in ("20261224","20261220","20261210","20261125"):
    print("ENS keep",x,g(f"{G}/{x}/00z/ifs/0p25/enfo/{x}000000-168h-enfo-ef.index").status_code)
B=f"https://dd.weather.gc.ca/{d}/WXO-DD/ensemble/geps/grib2/raw/00/"
t=g(B+"240/").text; print("DD 240 listing time",re.findall(r'TMP_TGL_2m.*?(\d{4}-\d\d-\d\d \d\d:\d\d)',t))
def at(K,v,la=40.0,lo=284.75):
    di=K["iDirectionIncrementInDegrees"];sg=1 if K["jScansPositively"] else -1
    j=int(round((la-K["latitudeOfFirstGridPointInDegrees"])/(sg*di)));i=int(round(((lo-K["longitudeOfFirstGridPointInDegrees"])%360)/di))%K["Ni"]
    return v[j,i]
for var in("TMP_TGL_2m","APCP_SFC_0","ASNOW_SFC_0","ARAIN_SFC_0","WEASD_SFC_0","CAPE_SFC_0","PRMSL_MSL_0","HGT_ISBL_0500"):
  for fh in("006","024","030","240"):
    r=g(f"{B}{fh}/CMC_geps-raw_{var}_latlon0p5x0p5_{d}00_P{fh}_allmbrs.grib2")
    if r.status_code!=200: print(var,fh,r.status_code); continue
    ms=[dec(m) for m in msgs(r.content)]
    if fh=="006": print(ms[0][0])
    a=[round(float(at(*m)),3) for m in ms]; print(var,fh,len(ms),"step",ms[0][0]["stepRange"],"nums",[m[0]["perturbationNumber"] for m in ms][:25],"max",float(np.nanmax(ms[0][1])),"PHL",a[:8])
r=g(N.replace("f240","f030")); print("geavg size",len(r.content))
for m in msgs(r.content):
    K,v=dec(m)
    if K["parameterCategory"]==1 and K["parameterNumber"] in(8,192,193,194,195): print(K,"min/max/mean",v.min(),v.max(),v.mean(),"PHL",at(K,v))
r=g(f"{G}/{d}/00z/ifs/0p25/enfo/{d}000000-24h-enfo-ef.index")
L=[json.loads(x) for x in r.text.splitlines()]
for p in("2t","tp","sf","gh","10fg","ptype"):
    x=[q for q in L if q["param"]==p and q.get("number")=="1" and q.get("levelist") in(None,"500")][0]
    b=g(f"{G}/{d}/00z/ifs/0p25/enfo/{d}000000-24h-enfo-ef.grib2",headers={"Range":f"bytes={x['_offset']}-{x['_offset']+x['_length']-1}"}).content
    K,v=dec(b); print(p,K["units"],K["stepRange"],K["Ni"],"max",v.max(),"PHL",at(K,v),len(b))
