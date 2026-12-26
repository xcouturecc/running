"""Single-run allowlist: exact CN originals, verified against destination before and after."""
import hashlib
import io
import logging
import os
import time
import zipfile
import requests
import garth
from activity_audit import pages,timestamp

ALLOW = {
    "688591f07aa293d908e0dd0752e9a7955ea6ae316ae1cdb0c3ac8fd7b0b07bf0",
    "c9fddc15641581b312a07b3394acd1b5a7d8f2cc24422fe26e07f45d89b0f0eb",
}
IDS = {'b75f6ecd32661a05cbfd45edeea0087ff65e63cd337be21adfbf3c3bb169e3ad','e03825d2dfc485b0c3e684f65fd35f9e3f9d28bc1bfc707e52b39767e3ca8d02'}
def digest(value):
    return hashlib.sha256(str(value).encode()).hexdigest()

def session(domain,secret):
    auth=garth.Client()
    auth.configure(domain=domain,timeout=30)
    auth.loads(os.environ[secret])
    if auth.domain!=domain:raise ValueError()
    if auth.oauth2_token.expired:auth.refresh_oauth2()
    def request(path,files=None):
        for delay in [60,120,None]:
            try:
                return once(path,files)
            except requests.HTTPError as exc:
                if files is not None or exc.response.status_code!=429 or delay is None:
                    raise
                wait=exc.response.headers.get("Retry-After",str(delay))
                if not wait.isdigit() or int(wait)>240:raise
                print("CHECK waiting on read",domain,flush=True)
                time.sleep(max(delay,int(wait)))
    def once(path,files=None):
        resp=requests.request("GET" if files is None else "POST",
            "https://connectapi."+domain+"/"+path,files=files,timeout=45,
            headers={"Authorization":str(auth.oauth2_token),"nk":"NT"},
            allow_redirects=False)
        resp.raise_for_status()
        if not 200<=resp.status_code<300:raise ValueError()
        return resp
    return request

def inventory(api):
    def fetch(i):
        return api(f"activitylist-service/activities/search/activities?start={100*i}&limit=100").json()
    return {x["activityId"]:x for x in pages(fetch,"activityId")}

def original(api,i):
    data=api(f"download-service/files/activity/{i}").content
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        item,=z.infolist()
        if item.file_size>32000000:raise ValueError()
        ext=item.filename.split(".")[-1].lower()
        if ext not in {"tcx","fit"}:raise ValueError()
        return "activity."+ext,z.read(item)

def near(x,y):
    dt=abs(timestamp(x["startTimeGMT"])-timestamp(y["startTimeGMT"]))
    return dt<3600 or (dt<90000 and abs(x["distance"]-y["distance"])<max(50,x["distance"]*.05))

def main():
    logging.disable(logging.CRITICAL)
    if os.environ.get("GITHUB_RUN_ATTEMPT")!="1":raise ValueError()
    cn=session("garmin.cn","GARMIN_CN")
    print("CHECK source authenticated",flush=True)
    dest=session("garmin.com","GARMIN_GLOBAL")
    print("CHECK authenticated",flush=True)
    source=inventory(cn)
    print("CHECK source count",len(source),flush=True)
    plan=[(x,original(cn,i)) for i,x in source.items() if digest(i) in IDS]
    if len(plan)!=2 or {hashlib.sha256(f[1]).hexdigest() for x,f in plan}!=ALLOW:raise ValueError()
    print("CHECK originals verified",flush=True)
    previous=None
    for number,(x,file) in enumerate(plan):
        before=inventory(dest)
        print("CHECK target count",len(before),flush=True)
        if len(before)!=614+number or not any(digest(k)=="09220d62b868640f5af4786f3e33e1d1957067b9f6f9779efd1d569fd39a6858" for k in before):raise ValueError()
        if previous is not None and set(before)!=set(previous):raise ValueError()
        if any(near(x,y) for y in before.values()):raise ValueError()
        print("CHECK target clear",number+1,flush=True)
        result=dest("upload-service/upload/",files={"file":file}).json()["detailedImportResult"]
        if result.get("failures") or len(result.get("successes",[]))!=1:raise ValueError()
        time.sleep(8)
        after=inventory(dest)
        if not set(before)<set(after):raise ValueError()
        new,=set(after)-set(before)
        y=after[new]
        if (sum(near(x,z) for z in after.values())!=1 or x["startTimeGMT"]!=y["startTimeGMT"]
            or x["activityType"]["typeKey"]!=y["activityType"]["typeKey"]
            or abs(x["distance"]-y["distance"])>1 or abs(x["duration"]-y["duration"])>1
            or x["averageHR"]!=y["averageHR"]):raise ValueError()
        if original(dest,new)[1]!=file[1]:raise ValueError()
        print("CHECK verified",number+1,len(after),flush=True)
        previous=after
if __name__=="__main__":
    try:main()
    except Exception as e:
        print("CHECK stopped",type(e).__name__,getattr(getattr(e,'response',None),'status_code',None))
        raise SystemExit(1)
