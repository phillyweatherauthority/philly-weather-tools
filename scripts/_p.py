import requests,re,datetime as D
S=requests.Session(); S.headers["User-Agent"]="Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126 Safari/537.36"
def h(u):
    try:
        r=S.get(u,timeout=40,headers={"Referer":"https://phillyweatherauthority.com/"}); return r.status_code,r.headers.get("content-type"),len(r.content),r.headers.get("last-modified"),r
    except Exception as e: return ("ERR",str(e)[:90],0,None,None)
P="https://www.pmel.noaa.gov/tao/drupal/assorted_plots/images/"
C="https://www.cpc.ncep.noaa.gov/products/"
U=["https://www.ospo.noaa.gov/data/cb/ssta/ssta.daily.current.png",P+"TAO_5Day_EQ_xz.gif"]+[P+x for x in("sst_wind_anom_5day.png","sst_wind_anom_5day_ps32.png","TAO_5Day_SST_Wind_Anom.gif","sst_wind_5day_ps32.png","sst_wind_anom.gif","TAO_5Day_EQ_xt.gif","sst_wind_anom_5day.gif","EQ_xz.gif")]
U+=[C+"CFSv2/imagesInd3/nino34Mon.gif",C+"CFSv2/imagesInd3/nino34Sea.gif",C+"people/wwang/cfsv2fcst/imagesInd3/nino34Mon.gif",C+"people/wwang/cfsv2fcst/imagesInd3/glbSSTMon.gif",C+"people/wwang/cfsv2fcst/imagesInd3/glbSSTSea.gif",C+"NMME/current/images/nino34.rescaling.ENSMEAN.png",C+"NMME/current/images/nino34.rescaling.NMME.png",C+"NMME/current/images/NMME_ensemble_tmpsfc_season1.png",C+"analysis_monitoring/ocean/anim/wkxzteq_anm.gif",C+"analysis_monitoring/ocean/weeklyenso_clim_81-10/wksl_anm.gif",C+"analysis_monitoring/enso_update/ssttlon5_c.gif",C+"analysis_monitoring/enso_update/sstanim.gif",C+"analysis_monitoring/enso_update/sstweek_c.gif",C+"analysis_monitoring/enso_update/ssta_c.gif",C+"analysis_monitoring/enso_advisory/figure2.gif",C+"analysis_monitoring/enso_advisory/figure02.gif","https://www.cpc.ncep.noaa.gov/data/indices/wksst9120.for","https://www.cpc.ncep.noaa.gov/data/indices/wksst8110.for","https://www.cpc.ncep.noaa.gov/data/indices/oni.ascii.txt","https://www.cpc.ncep.noaa.gov/data/indices/ersst5.nino.mth.91-20.ascii"]
for m in("2026/12","2026/11"):
    for f in(3,4): U.append(f"https://ensoforecast.iri.columbia.edu/figure{f}_plot/{m}")
for u in U:
    r=h(u); print(*r[:4],u)
    if u.endswith((".for",".ascii.txt",".ascii")) and r[4] is not None and r[0]==200: print(r[4].text[:200]); print(r[4].text[-420:])
for u in["https://www.pmel.noaa.gov/tao/drupal/assorted_plots/","https://www.pmel.noaa.gov/tao/drupal/disdel/","https://www.pmel.noaa.gov/tao/drupal/assorted_plots/index.html","https://www.pmel.noaa.gov/tao/jsdisplay/",C+"NMME/current/plume.html",C+"NMME/",C+"people/wwang/cfsv2fcst/",C+"CFSv2/CFSv2seasonal.shtml",C+"analysis_monitoring/enso_update/","https://iri.columbia.edu/our-expertise/climate/forecasts/enso/current/"]:
    r=h(u); print("PAGE",*r[:3],u)
    if r[4] is not None: print(sorted(set(re.findall(r'''(?:src|href)=["']([^"']+\.(?:gif|png|jpg|json)[^"']*)''',r[4].text)))[:45])
r=h(C+"analysis_monitoring/enso_advisory/ensodisc.shtml"); 
if r[4] is not None: print(re.sub(r"\s+"," ",re.sub(r"<[^>]+>"," ",r[4].text))[:5500])
for u in["https://downloads.psl.noaa.gov/Datasets/noaa.oisst.v2.highres/sst.day.anom.2026.nc","https://www.ncei.noaa.gov/data/sea-surface-temperature-optimum-interpolation/v2.1/access/avhrr/202612/","https://ensoforecast.iri.columbia.edu/","https://ftp.cpc.ncep.noaa.gov/NMME/realtime_anom/","https://erddap.aoml.noaa.gov/","https://data.pmel.noaa.gov/pmel/erddap/tabledap/pmelTaoDyT.das"]:
    try: r=S.get(u,timeout=40,stream=True); print(r.status_code,r.headers.get("content-length"),r.headers.get("last-modified"),u); 
    except Exception as e: print("ERR",u,str(e)[:80])
