import requests,re,netCDF4,numpy as np
S=requests.Session(); S.headers["User-Agent"]="Mozilla/5.0 Chrome/126"
def g(u,n=1500):
    try: r=S.get(u,timeout=90); print("\n##",r.status_code,len(r.content),u); print(r.text[:n] if n else ""); return r
    except Exception as e: print("\n## ERR",u,str(e)[:120])
r=S.get("https://www.pmel.noaa.gov/tao/drupal/assorted_plots/",timeout=60); t=re.sub(r"\s+"," ",re.sub(r"<script.*?</script>"," ",r.text,flags=re.S)); i=t.find("5-Day"); print([m for m in re.findall(r'(?:href|src|data)=["\']([^"\']+)',t) if re.search("plot|5|tao",m,re.I)][:60])
E="https://data.pmel.noaa.gov/pmel/erddap/tabledap/"
g("https://data.pmel.noaa.gov/pmel/erddap/search/index.csv?page=1&itemsPerPage=100&searchFor=tao+daily",0)
r=S.get("https://data.pmel.noaa.gov/pmel/erddap/search/index.csv?page=1&itemsPerPage=200&searchFor=TAO+TRITON",timeout=60)
import csv,io
for x in csv.DictReader(io.StringIO(r.text)): print(x["Dataset ID"],"|",x["Title"][:110])
for d,v in(("pmelTaoDySst","longitude,latitude,time,T_25"),("pmelTaoDyW","longitude,latitude,time,WU_422,WV_423"),("pmelTaoDyT","longitude,latitude,time,depth,T_20")):
    g(E+d+".das",0); r=g(E+f"{d}.csv?{v}&time>=now-6days&longitude>=130&longitude<=275",700)
    if r is not None and r.ok: print("rows",r.text.count("\n"), r.text[-200:])
for u in("https://psl.noaa.gov/thredds/dodsC/Datasets/noaa.oisst.v2.highres/sst.day.anom.2026.nc","https://psl.noaa.gov/thredds/dodsC/Datasets/noaa.oisst.v2.highres/sst.day.mean.ltm.1991-2020.nc"):
    try:
        d=netCDF4.Dataset(u); k=[x for x in("anom","sst") if x in d.variables][0]; tm=d["time"]; print(u,d[k].shape,netCDF4.num2date(tm[-1],tm.units),float(np.nanmean(np.ma.filled(d[k][-1,340:380,760:960],np.nan))))
    except Exception as e: print("ERR",u,str(e)[:150])
r=g("https://ftp.cpc.ncep.noaa.gov/NMME/realtime_anom/",0)
b="https://ftp.cpc.ncep.noaa.gov/NMME/realtime_anom/"
for p in("ENSMEAN/","NMME/","CFSv2/"):
    r=g(b+p,0)
    if r is not None and r.ok:
        L=re.findall(r'href="([^"?/][^"]*)"',r.text); print(L[-6:])
        q=S.get(b+p+L[-1],timeout=60); print(re.findall(r'href="([^"?/][^"]*)"',q.text)[:60])
r=S.get("https://www.cpc.ncep.noaa.gov/products/NMME/current/tmpsfc_Seas1.html",timeout=60); print(r.status_code,re.findall(r'(?:src|href)="([^"]+)"',r.text)[:40])
r=S.get("https://www.cpc.ncep.noaa.gov/products/CFSv2/CFSv2seasonal.shtml",timeout=60); print(sorted(set(re.findall(r'images\w*/[^"\']*SST[^"\']*',r.text))))
