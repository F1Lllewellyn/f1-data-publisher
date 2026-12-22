import os,glob,json,subprocess,re
os.chdir('/home/user/repo')
wf={os.path.basename(f):open(f).read() for f in glob.glob('.github/workflows/*.yml')}
sc={f:open(f,errors='ignore').read() for f in glob.glob('scripts/**/*',recursive=True) if os.path.isfile(f) and re.search(r'\.(py|sh|mjs|js)$',f)}
tests={f:open(f,errors='ignore').read() for f in glob.glob('tests/**/*.py',recursive=True)}
rows=[]
dirs=[]
for top in ['latest','history','data','ledgers','manifests','health','logs','configs','config','schemas','workbooks','_archive','sample_outputs','templates','workbook_bridge']:
    if not os.path.isdir(top): continue
    subs=[os.path.join(top,s) for s in sorted(os.listdir(top))]
    dirs+= subs if top in ('latest','history','data','_archive') else [top]
for d in dirs:
    n=0;sz=0
    for r,_,fs in os.walk(d):
        for f in fs: n+=1; sz+=os.path.getsize(os.path.join(r,f))
    last=subprocess.run(['git','log','-1','--format=%cs %an','--',d],capture_output=True,text=True).stdout.strip()
    first=subprocess.run(['git','log','--reverse','--format=%cs','--',d],capture_output=True,text=True).stdout.split('\n')[0] if n<2000 else ''
    key=d
    W=[k for k,v in wf.items() if key in v]
    S=[k for k,v in sc.items() if key in v]
    T=[k for k,v in tests.items() if key in v]
    rows.append(dict(path=d,files=n,bytes=sz,last=last,workflows=W,scripts=S,tests=len(T)))
json.dump(rows,open('/home/user/fx/data.json','w'),indent=1)
for r in rows: print(r['path'][:60].ljust(61),r['files'],round(r['bytes']/1e6,1),'MB',r['last'][:10],'wf=%d sc=%d t=%d'%(len(r['workflows']),len(r['scripts']),r['tests']))
