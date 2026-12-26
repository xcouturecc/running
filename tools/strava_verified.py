import os
import time
import logging
import hashlib
from datetime import datetime
import requests
from forward_two import session, inventory, original, digest

PLAN = {"58a71aded56f492d4add1f11d70588de92858c7fbf39a9a37570be32181be3d1": "7f00030799b4bf66a2f5361a4668c544e6a3ccf0d3ea1b2a556aa663f5536109", "5838be5a83734d539859910319ba876220a10434c0ee65b2d0b2ee6708d40522": "de454abc1104e82faee42168dc901c20f69696210719b056ec2ccda9eacaed83", "51e27c76346be95188283c8946e59bca7b56b81d3b648112c844eb19b34c2d31": "779fc99225cb715276ace2cfeb95d97f2da1d3285a39742f9b5fb13510f8f5c3", "1eb96ecd67ff8e981c1e5740b3d3d632fd28d83d62b9173f578a69d83671823b": "232de8d6fe3ee363121f0c2af500ede21125c13f14cd103df6d03a5ee1a898fd", "7eed93810228ef6d762463e30f3e44aabcca821c1f1568cc1e357ce496995f46": "f8cc3939cffe8ecc5330de6ae09e9fadda21a5d325f503f7e1477976a428bd6f", "49b7432ec99e0829cdd211b0a3245d94abfcd614444a5c7a43081275efc2a1c5": "b907e40dac6e79c4fcfcfe8ab56ebd63308fd8fc55b14b4b4c98c750c47a9d4a", "95a37faa500301341cfe5ca925d52efeb2901a2a1621fcc306f27c72065b7d52": "7dac0b90406647a241d2df8581f11a5a02ed6f34506a4d37518706607ccc483c", "c1830f11edbb70276d9ae5ae6d19fdec44a0a4ba72e03ad4e8d05a8b04b860c9": "adc35c60140b0ae3606edc7f4961376feab87719427f3a59dca9824e385ea6a9", "b75f6ecd32661a05cbfd45edeea0087ff65e63cd337be21adfbf3c3bb169e3ad": "c9fddc15641581b312a07b3394acd1b5a7d8f2cc24422fe26e07f45d89b0f0eb", "e68b398c387915f664d6686046deec081b5ad524beff4be9c050b086d043bfbd": "8c2108dc1d70f81eb5a240af770bc95a35d63a883bf185eb50958cc5e6bdb5ca", "e03825d2dfc485b0c3e684f65fd35f9e3f9d28bc1bfc707e52b39767e3ca8d02": "688591f07aa293d908e0dd0752e9a7955ea6ae316ae1cdb0c3ac8fd7b0b07bf0"}
ANCHOR = "e6bb951c7c5888b276266b5bd1c166626e665f4e01b60fce4700f96ab86ceb76"

def stamp(value):
    return datetime.fromisoformat(value.replace('Z','+00:00')).replace(tzinfo=None)

def check(condition):
    if not condition:
        raise ValueError("verification failed")

def conflict(x,y):
    delta=(stamp(x['startTimeGMT'])-stamp(y['start_date'])).total_seconds()
    return (abs(delta)<90 or -x['elapsedDuration']<delta<y['elapsed_time']
        or (x["distance"]>0 and abs(delta)<90000 and abs(x['distance']-y['distance'])<max(50,x['distance']*.05)
            and abs(x['duration']-y['elapsed_time'])<max(60,x['duration']*.1)))

def main():
    logging.disable(logging.CRITICAL)
    check(os.environ["GITHUB_RUN_ATTEMPT"]=="1")
    cn=session('garmin.cn','GARMIN_CN')
    source=inventory(cn)
    plan=[x for i,x in source.items() if digest(i) in PLAN]
    check(len(plan)==len(PLAN)==11)
    auth=requests.post('https://www.strava.com/oauth/token',data={
        'client_id':os.environ['STRAVA_ID'],'client_secret':os.environ['STRAVA_SECRET'],
        'refresh_token':os.environ['STRAVA_REFRESH'],'grant_type':'refresh_token'
    },allow_redirects=False,timeout=30)
    auth.raise_for_status()
    headers={'Authorization':'Bearer '+auth.json()['access_token']}
    def api(path,**kw):
        r=requests.request('POST' if 'files' in kw else 'GET','https://www.strava.com/api/v3/'+path,headers=headers,timeout=45,allow_redirects=False,**kw)
        r.raise_for_status()
        return r.json()
    def read():
        rows={}
        for n in range(1,100):
            batch=api('athlete/activities',params={'per_page':200,'page':n})
            check(isinstance(batch,list))
            if not batch:
                check(any(digest(i)==ANCHOR for i in rows))
                return rows
            for r in batch:
                check(r['id'] not in rows)
                rows[r['id']]=r
        raise ValueError()
    current=read()
    check(len(current)>=604)
    remaining=[]
    for x in plan:
        near=[r for r in current.values() if conflict(x,r)]
        if near:
            check(len(near)==1 and abs((stamp(near[0]['start_date'])-stamp(x['startTimeGMT'])).total_seconds())<=10)
            continue
        remaining.append(x)
    check(len(current)+len(remaining)==615)
    print('CHECK missing',len(remaining),flush=True)
    for x in remaining:
        i=x['activityId']
        filename,data=original(cn,i)
        check(hashlib.sha256(data).hexdigest()==PLAN[digest(i)])
        t=int(stamp(x['startTimeGMT']).timestamp())
        recent=api('athlete/activities',params={'after':t-90001,'before':t+90001,'per_page':200})
        check(len(recent)<200 and not any(conflict(x,r) for r in recent))
        print('CHECK submitting',len(current)+1,flush=True)
        upload=api('uploads',data={'data_type':filename.split('.')[-1],'external_id':'cn-'+digest(i)},files={'file':(filename,data)})
        for _ in range(10):
            check(not upload.get('error'))
            if upload.get('activity_id'):break
            time.sleep(5)
            upload=api('uploads/'+str(upload['id']))
        aid=upload['activity_id']
        check(aid and aid not in current)
        detail=api('activities/'+str(aid))
        check(abs((stamp(detail['start_date'])-stamp(x['startTimeGMT'])).total_seconds())<=15)
        current[aid]=detail
        print('CHECK verified',len(current),flush=True)
    after=read()
    check(set(after)==set(current) and len(after)==615)
    check(all(sum(abs((stamp(y['start_date'])-stamp(x['startTimeGMT'])).total_seconds())<=15 for y in after.values())==1 for x in plan))
    print('CHECK all verified',len(after))
if __name__=='__main__':
    try:main()
    except Exception as e:
        print('CHECK stopped',type(e).__name__,getattr(getattr(e,'response',None),'status_code',None))
        raise SystemExit(1)
