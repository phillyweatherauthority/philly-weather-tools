import requests,re,io,csv,collections
from urllib.parse import quote
S=requests.Session(); S.headers["User-Agent"]="Mozilla/5.0 Chrome/126"
for h in("https://osmc.noaa.gov/erddap","http://osmc.noaa.gov/erddap","https://erddap.osmc.noaa.gov/erddap"):
    try: r=S.get(h+"/search/index.csv?page=1&itemsPerPage=100&searchFor=OSMC",timeout=60); print(r.status_code,h); [print("  ",x["Dataset ID"],"|",x["Title"][:90]) for x in csv.DictReader(io.StringIO(r.text))] if r.ok else 0
    except Exception as e: print("ERR",h,str(e)[:100]); continue
    for ds in("OSMC_30day","OSMC_RealTime"):
        q=S.get(f"{h}/info/{ds}/index.csv",timeout=60); print(ds,q.status_code); 
        if q.ok: print(" ".join(x[1] for x in csv.reader(io.StringIO(q.text)) if x[0]=="variable"))
        u=f"{h}/tabledap/{ds}.csv?"+quote('platform_code,platform_type,time,latitude,longitude,observation_depth,sst,ztmp,winddir,windspd&time>=now-5days&latitude>=-10&latitude<=10&platform_type="TROPICAL MOORED BUOYS"',safe="=&,<>:-.")
        q=S.get(u,timeout=180); print(q.status_code,len(q.text),q.text[:900])
        if q.ok:
            R=list(csv.DictReader(io.StringIO(q.text)))[1:]; c=collections.defaultdict(lambda:[0,0,0,set(),None,""])
            for x in R:
                k=(x["platform_code"],); d=c[k]; d[0]+=x["sst"] not in("NaN",""); d[1]+=x["windspd"] not in("NaN",""); d[2]+=x["ztmp"] not in("NaN",""); d[3].add(x["observation_depth"]); d[4]=(x["latitude"],x["longitude"]); d[5]=max(d[5],x["time"])
            for k,d in sorted(c.items(),key=lambda z:float(z[1][4][1])): print(k,d[0],d[1],d[2],sorted(d[3],key=float)[:14],d[4],d[5])
            print([x for x in R if x["ztmp"] not in("NaN","")][:3]); break
q=S.get("https://tao.ndbc.noaa.gov/data-download/",timeout=60); print(q.status_code,re.findall(r'''(?:href|src|action|name|value)=["']([^"']+)''',q.text)[:120])
