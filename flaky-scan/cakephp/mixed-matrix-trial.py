import json,os,sys,glob,shutil,subprocess,collections,re,tempfile
W=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T=tempfile.mkdtemp()
# Trial of 2026-12-30: lists the `real` or `unknown` entries whose failed jobs change from run to run, the sign of a flake.
# Usage: mixed-matrix-trial.py [state directory ...]; all but those on hold by default. Works on copies.
from concurrent.futures import ThreadPoolExecutor
def prepare(d):
  o=f'{T}/{d}'; os.makedirs(o)
  for f in ('scan.json','runs.jsonl','allruns.jsonl','failures.jsonl','manual.json','causes.json','alerts.json'):
    if os.path.exists(f'{W}/{d}/{f}'): shutil.copy(f'{W}/{d}/{f}',o)
  q=subprocess.run(['python3',W+'/flaky_scan.py','--quiet','--dir',o,'classify'],capture_output=True,text=True)
  return q.stderr[-200:] if q.returncode else ''
dirs=sys.argv[1:] or [d for d in (os.path.basename(os.path.dirname(f)) for f in sorted(glob.glob(W+'/*/scan.json'))) if d not in('laravel','livewire')]
with ThreadPoolExecutor(min(4,max(1,(os.cpu_count() or 2)//2))) as ex: failed=dict(zip(dirs,ex.map(prepare,dirs)))
for d in dirs:
  o=f'{T}/{d}'
  if failed[d]: print(d,'FAILED',failed[d]); continue
  b=json.load(open(o+'/out/backlog.json')); s=json.load(open(o+'/scan.json')); runs={}; name={}
  for l in open(o+'/runs.jsonl'): r=json.loads(l); runs[r['run_id']]=r
  for l in open(o+'/failures.jsonl'):
    x=json.loads(l)
    if 'key' not in x: name[x['job_id']]=x['job']
  main=set(s.get('maintained_branches') or []); hits=[]
  for k,x in b.items():
    if x['classification'] not in('real','unknown') or x['kind']!='test': continue
    if re.search('deprecat|consecutive|same commit|branch only|within|commits over',x['reason']) is None or 'deprecat' in x['reason']: continue
    g=collections.defaultdict(lambda:collections.defaultdict(set)); br=collections.defaultdict(set)
    for oc in x['occurrences']:
      base=(oc['workflow'],oc.get('base') or oc['branch']); g[base][oc['run_id']].add(oc['job']); br[base].add(oc['branch'])
    ok=False
    for base,rs in g.items():
      ids=list(rs);
      if len(ids)<3 or not (br[base]&main or len(br[base])>=4): continue
      red={i:{name.get(j) for j in runs[i]['failed_job_ids']} for i in ids}
      if any(None in v for v in red.values()): continue
      n=sum(1 for a in range(len(ids)) for c in range(a) if rs[ids[a]]-red[ids[c]] and rs[ids[c]]-red[ids[a]])
      if n>=2: ok=(n,len(ids))
    if ok: hits.append((x['classification'],x.get('status'),x['reason'][:45],ok,k[-95:]))
  print(d,len(b),'hits',len(hits));
  for h in hits[:14]: print('    ',h)

shutil.rmtree(T)
