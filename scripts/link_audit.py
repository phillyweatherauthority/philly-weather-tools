"""Audit every published page and the last 60 posts for broken images, embeds and links."""
import re, json, concurrent.futures as cf, requests
API = "https://public-api.wordpress.com/wp/v2/sites/161838059"
UA = {"User-Agent": "Mozilla/5.0 (link audit; phillyweatherauthority.com)"}
items = []
for kind, q in (("pages", "per_page=100&status=publish"), ("posts", "per_page=60")):
    r = requests.get(f"{API}/{kind}?{q}&_fields=id,link,title,content", timeout=60, headers=UA)
    items += r.json()
print("items", len(items))
pat = re.compile(r'(src|data-live-src|data-fallback|href)="([^"]+)"')
uses = {}
for it in items:
    html = it["content"]["rendered"]
    for attr, u in pat.findall(html):
        u = u.replace("&#038;", "&").replace("&amp;", "&")
        for part in (u.split(" ") if attr == "data-fallback" else [u]):
            if not part.startswith("http") or "{y}" in part:
                continue
            kind = "link" if attr == "href" else "media"
            uses.setdefault((part, kind), set()).add(it["link"])
print("urls", len(uses))
def check(key):
    u, kind = key
    try:
        r = requests.get(u, timeout=25, headers=UA, stream=True, allow_redirects=True)
        code = r.status_code
        ctype = r.headers.get("content-type", "")
        lm = r.headers.get("last-modified", "")
        r.close()
        return key, code, ctype, lm
    except Exception as e:
        return key, 0, type(e).__name__, ""
bad = []
with cf.ThreadPoolExecutor(16) as ex:
    for (u, kind), code, ctype, lm in ex.map(check, uses):
        stale = ""
        if kind == "media" and lm:
            from email.utils import parsedate_to_datetime
            from datetime import datetime, timezone
            age = (datetime.now(timezone.utc) - parsedate_to_datetime(lm)).days
            if age > 45 and ctype.startswith("image"):
                stale = f"stale {age}d"
        if code >= 400 or code == 0 or stale or (kind == "media" and code < 400 and "html" in ctype and "image" not in u):
            bad.append((kind, code, stale or ctype[:30], u, sorted(uses[(u, kind)])[:3]))
for b in sorted(bad):
    print(json.dumps(b))
