import re,gzip,csv,io,json,collections,urllib.request as u
from concurrent.futures import ThreadPoolExecutor as P
B="https://openaq-data-archive.s3.amazonaws.com/"
def ls(y):
    return re.findall('<Key>([^<]+)',u.urlopen(f"{B}?list-type=2&prefix=records/csv.gz/locationid=8415/year={y}/&max-keys=1000",timeout=20).read().decode())
def g(k):
    for _ in range(3):
        try: return list(csv.DictReader(io.StringIO(gzip.decompress(u.urlopen(B+k,timeout=20).read()).decode())))
        except Exception as e: err=e
    print('failed',k,err); return []
with P(24) as p:
    ks=[k for l in p.map(ls,range(2016,2027)) for k in l]
    print('files/yr',collections.Counter(re.search(r'year=(\d+)',k)[1] for k in ks))
    allr=[r for l in p.map(g,ks) for r in l]
bad=[r for r in allr if not r.get('parameter')]; print('rows without parameter',len(bad),bad[:2])
rows=[r for r in allr if r.get('parameter')=='pm25']
print('units',collections.Counter(r['units'] for r in rows),'first',rows[0]['datetime'],'last',max(r['datetime'] for r in rows))
v=[float(r['value']) for r in rows]; print('n',len(v),'neg',sum(x<0 for x in v),'>800',sum(x>800 for x in v),'max',max(v))
json.dump([(r['datetime'],float(r['value'])) for r in rows],open('obs.json','w'))
