import requests,re
S=requests.Session(); S.headers["User-Agent"]="Mozilla/5.0 Chrome/126"
import xml.etree.ElementTree as ET
r=S.get("https://www.ndbc.noaa.gov/activestations.xml"); L=[]
for s in ET.fromstring(r.content):
    la,lo=float(s.get("lat")),float(s.get("lon"))%360
    if abs(la)<=9.5 and 135<=lo<=270: L.append(s.get("id")); print(s.attrib)
for i in L[:4]:
    for u in(f"https://www.ndbc.noaa.gov/data/realtime2/{i}.txt",f"https://www.ndbc.noaa.gov/data/realtime2/{i.upper()}.txt",f"https://www.ndbc.noaa.gov/data/realtime2/{i}.ocean",f"https://www.ndbc.noaa.gov/data/5day2/{i}_5day.txt",f"https://www.ndbc.noaa.gov/data/latest_obs/{i}.txt"):
        q=S.get(u); print(q.status_code,u,q.text[:400] if q.ok else "")
q=S.get("https://www.ndbc.noaa.gov/data/latest_obs/latest_obs.txt"); print("\n".join(x for x in q.text.splitlines() if x[:5] in L)[:4000])
q=S.get("https://www.ndbc.noaa.gov/data/realtime2/"); n=sorted(set(re.findall(r'href="([0-9a-z]+)\.(\w+)"',q.text,re.I))); print([x for x in n if x[0].upper() in [z.upper() for z in L]][:80])
for u in("https://tao.ndbc.noaa.gov/","https://tao.ndbc.noaa.gov/tao/data_download/search_map.shtml","https://tao.ndbc.noaa.gov/refreshed/site.php?site=1","https://tao.ndbc.noaa.gov/proj_overview/pubs/","https://tao.ndbc.noaa.gov/tao/jsdisplay/"):
    try: q=S.get(u,timeout=40); print(q.status_code,q.url,len(q.text),sorted(set(re.findall(r'''(?:href|src|data)=["']([^"']+)''',q.text)))[:70])
    except Exception as e: print("ERR",u,str(e)[:80])
a=S.get("https://www.cpc.ncep.noaa.gov/data/indices/wksst9120.for").text.splitlines(); print("\n".join(x for x in a if re.search("(OCT|NOV|DEC)1997|(DEC|NOV)1982|NOV2015",x)))
