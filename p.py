import requests,json,datetime as D,os
B="https://charts.ecmwf.int/opencharts-api/v1/"
r=requests.get(B+"packages/opencharts/products/",timeout=60).json(); os.makedirs("o",exist_ok=True)
def walk(x):
    if isinstance(x,dict):
        if str(x.get("name","")).startswith(("aifs-extended","aifs_opencharts_ext")): print(json.dumps(x)[:1500]); print()
        for v in x.values(): walk(v)
    elif isinstance(x,list):
        for v in x: walk(v)
walk(r)
T=D.datetime.utcnow().replace(hour=0,minute=0,second=0,microsecond=0)
def get(n,tag,**k):
    for back in range(0,4):
        b=T-D.timedelta(days=back); q=dict(base_time=b.strftime("%Y-%m-%dT%H:%M:%SZ"),**k)
        a=requests.get(B+f"products/{n}/",params=q,timeout=120); print(n,tag,b.date(),a.status_code,a.text[:700])
        if a.ok:
            try: u=a.json()["data"]["link"]["href"]
            except Exception as e: print(e); return
            i=requests.get(u,timeout=120); print(u,i.status_code,len(i.content),i.headers.get("access-control-allow-origin")); open(f"o/{tag}.png","wb").write(i.content); return
get("aifs-extended-anomaly-2t","t2",projection="opencharts_north_america")
get("aifs-extended-anomaly-2t","t2d")
get("aifs-extended-anomaly-z500","z",projection="opencharts_north_america")
get("aifs_opencharts_extended_meteogram","met",lat=39.87,lon=-75.23,station_name="Philadelphia")
