"""Validate exported dashboard queries through Grafana's datasource proxy."""
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parent
secret = json.loads(subprocess.check_output([
    'kubectl', 'get', 'secret', 'grafana', '-n', 'monitoring', '-o', 'json']))['data']
auth = 'Basic ' + base64.b64encode(base64.b64decode(secret['admin-user']) + b':' +
                                 base64.b64decode(secret['admin-password'])).decode()
def get(path):
    with urllib.request.urlopen(urllib.request.Request('http://localhost:13000'+path,
        headers={'Authorization': auth}),timeout=60) as r:
        return json.load(r)
proxy = '/api/datasources/proxy/uid/my-eats-victoriametrics/api/v1/query?'
def query(expr):
    return get(proxy + urllib.parse.urlencode({'query':expr}))
instance=query('pg_up{app="postgres-exporter"}')['data']['result'][0]['metric']['instance']
tasks=[]
for name in ['my-eats-dashboard.json','postgresql-dashboard.json']:
    dashboard=json.loads((ROOT/name).read_text())
    for p in dashboard['panels']:
        for t in p.get('targets',[]):
            expr=t['expr']
            for a,b in {'$__rate_interval':'1m','$__range_s':'900','$__range':'15m',
                '$namespace':'default','$instance':instance,'$datname':'.*','$mode':'.*'}.items():
                expr=expr.replace(a,b)
            tasks.append((name,p['title'],expr))
def check(task):
    name,title,expr=task
    try:
        response=query(expr)
        results=response.get('data',{}).get('result',[])
        return dict(dashboard=name,panel=title,expr=expr,status=response['status'],
            series=len(results),values=[r['value'][1] for r in results],
            finite=all(r['value'][1] not in ('NaN','Inf','+Inf','-Inf') for r in results))
    except Exception as e:
        return dict(dashboard=name,panel=title,expr=expr,error=str(e))
with ThreadPoolExecutor(max_workers=4) as pool:
    checks=list(pool.map(check,tasks))
report={'checked_at_utc':datetime.now(timezone.utc).isoformat(),'queries':checks}
(ROOT/'verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
bad=[c for c in checks if c.get('status')!='success' or not c.get('series') or not c.get('finite')]
print(f'Queries checked: {len(checks)}; empty/error/nonfinite: {len(bad)}')
for c in bad: print(json.dumps(c,ensure_ascii=False))
raise SystemExit(bool(bad))
