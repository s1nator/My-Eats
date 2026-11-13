"""Create/import dashboards; credentials stay in the Kubernetes Secret.

Requires Grafana :13000 and VictoriaMetrics :18428 port-forwards.
Run from repository root: python3 monitoring/grafana/setup.py
"""
import base64
import json
import re
import subprocess
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SECRET = json.loads(subprocess.check_output([
    'kubectl', 'get', 'secret', 'grafana', '-n', 'monitoring', '-o', 'json'
]))['data']
AUTH = 'Basic ' + base64.b64encode(
    base64.b64decode(SECRET['admin-user']) + b':' + base64.b64decode(SECRET['admin-password'])
).decode()


def api(path, data=None, method=None):
    req = urllib.request.Request('http://localhost:13000' + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers={'Authorization': AUTH, 'Content-Type': 'application/json'}, method=method)
    with urllib.request.urlopen(req, timeout=60) as response:
        return json.load(response)


DS = {'type': 'prometheus', 'uid': 'my-eats-victoriametrics'}
source = dict(DS, name='VictoriaMetrics — My Eats', access='proxy',
    url='http://vmsingle-victoria-metrics-single-server.default.svc.cluster.local:8428',
    isDefault=True, jsonData={'httpMethod': 'POST', 'timeInterval': '15s', 'prometheusType': 'Prometheus'})
existing = api('/api/datasources')
if any(d['uid'] == DS['uid'] for d in existing):
    api('/api/datasources/uid/' + DS['uid'], source, 'PUT')
else:
    api('/api/datasources', source)


def panel(pid, title, exprs, x, y, w=8, h=7, unit='short', stat=False, description=''):
    if isinstance(exprs, str):
        exprs = [(exprs, '')]
    return dict(id=pid, title=title, type='stat' if stat else 'timeseries', datasource=DS,
        description=description, gridPos=dict(x=x, y=y, w=w, h=h),
        targets=[dict(refId=chr(65+i), expr=e, legendFormat=l, datasource=DS,
                      range=not stat, instant=stat, editorMode='code') for i, (e,l) in enumerate(exprs)],
        fieldConfig={'defaults': {'unit': unit, 'color': {'mode': 'palette-classic'},
            'thresholds': {'mode': 'absolute', 'steps': [{'color': 'green', 'value': None}]},
            'custom': {'lineWidth': 2, 'fillOpacity': 10, 'spanNulls': False}}, 'overrides': []},
        options={'reduceOptions': {'calcs': ['lastNotNull'], 'fields': '', 'values': False},
            'colorMode': 'value', 'graphMode': 'area', 'textMode': 'auto',
            'legend': {'displayMode': 'list', 'placement': 'bottom'},
            'tooltip': {'mode': 'multi', 'sort': 'none'}})


B = 'app="backend-1",namespace="default"'
H = B + ',handler=~"/api/v1/.*"'
P = 'app="slo-prober",namespace="default"'
http = f'sum(rate(http_requests_total{{{H}}}[$__rate_interval]))'
errors = f'(sum(rate(http_requests_total{{{H},status=~"5.."}}[$__rate_interval])) or (0 * {http}))'
sla = f'100 * avg_over_time(my_eats_probe_success{{{P}}}[$__range])'
panels = [
    panel(1, 'Backend — доступные реплики', f'sum(up{{{B}}})', 0,0,6,4,stat=True,
          description='Доступность scrape /metrics; бизнес-проверка отдельно в пробере. Ожидаются 2 реплики.'),
    panel(2, 'API — RPS', http, 6,0,6,4,unit='reqps',stat=True),
    panel(3, 'API — HTTP 5xx, %', f'100 * {errors} / {http}', 12,0,6,4,unit='percent',stat=True,
          description='При отсутствии запросов доля не определена. 4xx показаны отдельно по статусам.'),
    panel(4, 'SLA пробера — выбранный период', sla, 18,0,6,4,unit='percent',stat=True,
          description='Доля успешных записанных проверок меню. Только наблюдаемый период; пропуски не считаются успехом. Цель 99.9%, полнота — ниже.'),
    panel(5, 'RED / Traffic — RPS по маршрутам', f'sum by(handler)(rate(http_requests_total{{{H}}}[$__rate_interval]))',0,4,unit='reqps'),
    panel(6, 'RED / Errors — ответы по статусам', f'sum by(status)(rate(http_requests_total{{{H}}}[$__rate_interval]))',8,4,unit='reqps'),
    panel(7, 'RED / Duration — p50, p95, p99', [(f'histogram_quantile({q},sum by(le)(rate(http_request_duration_seconds_bucket{{{H}}}[$__rate_interval])))',label) for q,label in [(0.5,'p50'),(0.95,'p95'),(0.99,'p99')]],16,4,unit='s',
          description='Гистограмма API исключает /metrics. Квантили приблизительные: buckets 0.1, 0.5, 1, +Inf.'),
    panel(8, 'Golden Signals — частота HTTP 5xx', errors,0,11,unit='reqps'),
    panel(9, 'Пробер — HTTP 200 и корректный JSON', f'my_eats_probe_success{{{P}}}',8,11,unit='short',
          description='1 — меню доступно, 0 — ошибка или таймаут 2 с. Проверка каждые 5 с, scrape 15 с.'),
    panel(10, 'SLA — полнота данных за выбранный период', f'clamp_max(100 * sum(count_over_time(my_eats_probe_success{{{P}}}[$__range])) / ($__range_s / 15), 100)',16,11,unit='percent',stat=True,
          description='Число записанных проб / ожидаемое число scrape с шагом 15 с. При малой полноте нельзя делать вывод о SLA за весь период.'),
    panel(11, 'USE / CPU — ядра по репликам', f'rate(process_cpu_seconds_total{{{B}}}[$__rate_interval])',0,18,unit='cores'),
    panel(12, 'USE / Memory — RSS по репликам', f'process_resident_memory_bytes{{{B}}}',8,18,unit='bytes'),
    panel(13, 'USE / Saturation — занятость FD', f'100 * process_open_fds{{{B}}} / process_max_fds{{{B}}}',16,18,unit='percent',
          description='Занятость лимита файловых дескрипторов — индикатор исчерпания ресурса. Метрика очередей запросов приложением не экспортируется.'),
    panel(14, 'Python — сборки GC по поколениям', f'sum by(generation)(rate(python_gc_collections_total{{{B}}}[$__rate_interval]))',0,25,unit='ops'),
    panel(15, 'Python — несобираемые объекты GC', f'sum by(generation)(increase(python_gc_objects_uncollectable_total{{{B}}}[$__range]))',8,25),
    panel(16, 'Runtime — uptime по репликам', f'time() - process_start_time_seconds{{{B}}}',16,25,unit='s'),
]
for p in panels:
    for t in p['targets']:
        if not t['legendFormat']:
            t['legendFormat'] = '{{pod}}' if p['id'] in (9,11,12,13,16) else '{{generation}}' if p['id'] in (14,15) else p['title']
    if p['id'] in (5,6):
        p['targets'][0]['legendFormat'] = '{{handler}}' if p['id']==5 else '{{status}}'
panels[3]['fieldConfig']['defaults']['thresholds']['steps'] = [
    {'color':'red','value':None},{'color':'green','value':99.9}]
panels[3]['fieldConfig']['defaults']['color'] = {'mode':'thresholds'}

app = dict(uid='my-eats-overview', title='My Eats — Application / RED / USE / SLA',
    schemaVersion=39, version=0, tags=['my-eats','RED','USE','SLA'], timezone='browser',
    refresh='15s', time={'from':'now-15m','to':'now'}, panels=panels,
    templating={'list':[]}, annotations={'list':[]},
    description='FastAPI, Python runtime и независимый пробер. Источник — VictoriaMetrics. SLA только по наблюдаемым данным; проверяйте полноту.',
    links=[{'title':'PostgreSQL Exporter','url':'/d/my-eats-postgresql','type':'link'}])

# Adapt the real imported catalog dashboard, retaining its layout and database panels.
pg = json.loads((ROOT/'postgresql-original.json').read_text())
pg.update(uid='my-eats-postgresql', id=None, version=0,
    title='PostgreSQL Database — My Eats (9628)', schemaVersion=39,
    time={'from':'now-15m','to':'now'}, refresh='15s')
pg.pop('__inputs',None)
pg.pop('__requires',None)
pg['description'] = 'Imported Grafana.com #9628; adapted to namespace/instance labels and modern stat/timeseries. Runtime panels describe exporter, not PostgreSQL server.'
pg['links'] = [{'title':'My Eats — Application','url':'/d/my-eats-overview','type':'link'}]
def variable(name, query, current, multi=False):
    return dict(name=name,label=name,type='query',datasource=DS,
        query=query,definition=query,refresh=1,sort=1,multi=multi,includeAll=multi,
        allValue='.*' if multi else None,options=[],current={'text':current,'value':current})
pg['templating']['list'] = [
    variable('namespace','label_values(pg_up, namespace)','default'),
    variable('instance','label_values(pg_up{namespace="$namespace"}, instance)','10.244.0.5:9187'),
    variable('datname','label_values(pg_stat_database_numbackends{instance="$instance"}, datname)','$__all',True),
    variable('mode','label_values(pg_locks_count{instance="$instance"}, mode)','$__all',True)]
for p in pg['panels']:
    if p['type']=='row':
        continue
    old_type=p['type']
    unit=p.get('format',p.get('yaxes',[{}])[0].get('format','short'))
    if p['id']==10: unit='short'
    fresh=panel(p['id'],p['title'],[],**{k:p['gridPos'][k] for k in ('x','y','w','h')},unit=unit,stat=old_type=='singlestat')
    targets=p.get('targets',[])
    p.update(type=fresh['type'],datasource=DS,fieldConfig=fresh['fieldConfig'],options=fresh['options'])
    for t in targets:
        t['expr']=t['expr'].replace('release="$release", ','').replace('release="$release",','')
        t['expr']=re.sub(r'\s*!=\s*0\s*$', '', t['expr'])
        t.update(datasource=DS, range=old_type!='singlestat', instant=old_type=='singlestat',editorMode='code')
    if p['id']==28:
        p['title']='PostgreSQL UP'
        p['targets'][0]['expr']='pg_up{namespace="$namespace",instance="$instance"}'
        p['fieldConfig']['defaults']['unit']='short'
    if p['id']==36:
        p['options']['textMode']='name'
    if p['id']==22:
        p['title']='Exporter CPU (cores)'
        p['targets'][0]['expr']='rate(process_cpu_seconds_total{app="postgres-exporter",instance="$instance"}[$__rate_interval])'
        p['fieldConfig']['defaults']['unit']='cores'
    if p['id']==24:
        p['title']='Exporter Memory'
        for t in p['targets']:
            t['expr']=re.sub(r'avg\(rate\((.*?)\[5m\]\)\)',r'\1',t['expr'])
        p['fieldConfig']['defaults']['unit']='bytes'
    if p['id']==26: p['title']='Exporter Open File Descriptors'
    if p['id'] in (22,24,26):
        p['description']='Метрики процесса postgres-exporter, а не процесса PostgreSQL.'
    for t in p['targets']:
        t['expr']=t['expr'].replace('[5m]','[$__rate_interval]')

for name,dashboard in [('my-eats-dashboard.json',app),('postgresql-dashboard.json',pg)]:
    print(api('/api/dashboards/db', {'dashboard':dashboard,'overwrite':True,'message':'Monitoring assignment: live dashboards'}))
    saved=api('/api/dashboards/uid/'+dashboard['uid'])['dashboard']
    saved['id']=None
    (ROOT/name).write_text(json.dumps(saved,ensure_ascii=False,indent=2)+'\n')
print('Datasource health:', api('/api/datasources/uid/'+DS['uid']+'/health'))
