import requests,json,re,io,numpy as np,eccodes as ec,netCDF4 as N,os
os.makedirs('p',exist_ok=True); o={}
S=requests.Session()
def get(u,**k):
    r=S.get(u,timeout=120,**k); print(r.status_code,len(r.content),u[:150],flush=True); return r
def field(u,pat):
    idx=get(u+'.idx').text.splitlines()
    for i,l in enumerate(idx):
        if re.search(pat,l):
            print('  ',l); a=int(l.split(':')[1]); b=int(idx[i+1].split(':')[1])-1 if i+1<len(idx) else ''
            c=get(u,headers={'Range':f'bytes={a}-{b}'}).content
            h=ec.codes_new_from_message(c); v=ec.codes_get_values(h); la=ec.codes_get_array(h,'latitudes'); lo=ec.codes_get_array(h,'longitudes'); lo=np.where(lo>180,lo-360,lo)
            m=(la>37)&(la<43)&(lo>-79)&(lo<-71.5); return la[m],lo[m],v[m]
    print('NO MATCH',pat,[l for l in idx if 'SNO' in l or 'WEASD' in l][:12])
H='https://noaa-hrrr-bdp-pds.s3.amazonaws.com/hrrr.20260222/conus/hrrr.t00z.wrfsfcf42.grib2'
G='https://noaa-gfs-bdp-pds.s3.amazonaws.com/gfs.20260222/00/atmos/gfs.t00z.pgrb2.0p25.f042'
for n,u,p in[('hrrr_asnow',H,r':ASNOW:surface:0-'),('hrrr_weasd',H,r':WEASD:surface:0-'),('hrrr_apcp',H,r':APCP:surface:0-'),('gfs_weasd',G,r':WEASD:surface:42'),('gfs_apcp',G,r':APCP:surface:0-'),('gfs_snod',G,r':SNOD:surface')]:
    try:
        r=field(u,p)
        if r: o[n+'_la'],o[n+'_lo'],o[n]=r
    except Exception as e: print(n,'ERR',e)
for d in('2026022400','2026022312'):
  for h in('48h','24h'):
    try:
        r=get(f'https://www.nohrsc.noaa.gov/snowfall_v2/data/202602/sfav2_CONUS_{h}_{d}.nc')
        if r.ok:
            x=N.Dataset('m',memory=r.content); print(x.variables.keys()); a=np.ma.filled(x['Data'][:],np.nan); la,lo=x['lat'][:],x['lon'][:]
            j=(la>37)&(la<43); i=(lo>-79)&(lo<-71.5); o[f'obs{h}_{d}']=np.asarray(a[np.ix_(j,i)],'f4'); o['obs_la']=la[j]; o['obs_lo']=lo[i]; print(getattr(x['Data'],'units',''))
    except Exception as e: print('ERR',e)
for s in('KPHL','KILG','KABE','KACY','KTTN','KRDG','KEWR','KNYC','KLGA','KBWI','KMDT','KDCA','KAVP','KJFK'):
    try:
        for q in get(f'https://mesonet.agron.iastate.edu/json/cli.py?station={s}&year=2026').json()['results']:
            if q['valid'] in('2026-02-22','2026-02-23','2026-02-24'): print(s,q['valid'],q.get('snow'),q.get('precip'),q.get('high'),q.get('low'))
    except Exception as e: print(s,'ERR',e)
r=get('https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py?station=PHL&data=tmpf&data=p01i&data=wxcodes&data=sknt&data=gust&data=vsby&year1=2026&month1=2&day1=22&year2=2026&month2=2&day2=24&tz=Etc/UTC&format=onlycomma&latlon=no&report_type=3')
open('p/phl.csv','w').write(r.text); print(r.text)
np.savez_compressed('p/verif.npz',**o)
