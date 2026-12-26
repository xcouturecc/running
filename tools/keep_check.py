from activity_audit import keep_ids,private_rows
import requests,json,logging,datetime
logging.disable(logging.CRITICAL)
try:
    with requests.Session() as s:
        ids,doubtful=keep_ids(s)
    old={int(a['run_id']) for a in json.load(open('src/static/activities.json'))}
    t=datetime.datetime.fromisoformat('2026-05-05T17:45:27+08:00').timestamp()*1000
    print('CHECK Keep total,missing prior,flagged,near missing run',len(ids),len(old-ids),doubtful,sum(abs(row[2]-t)<120000 for row in private_rows['keep']))
except Exception as e:
    print('CHECK Keep incomplete',type(e).__name__)
