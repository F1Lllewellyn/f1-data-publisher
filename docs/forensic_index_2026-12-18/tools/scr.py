import os,re,json,glob,subprocess
os.chdir('/home/user/repo')
files=[f for f in glob.glob('scripts/**/*',recursive=True)+glob.glob('workbook_bridge/*')+glob.glob('installer/*')+glob.glob('*.py')+glob.glob('F1_Peak_Elite_System_Installer_v1/**/*',recursive=True) if os.path.isfile(f) and re.search(r'\.(py|sh|js|mjs|ps1|cmd)$',f)]
wf={os.path.basename(f):open(f).read() for f in glob.glob('.github/workflows/*.yml')}
tests={f:open(f,errors='ignore').read() for f in glob.glob('tests/**/*.py',recursive=True)}
srcs={f:open(f,errors='ignore').read() for f in files}
res=[]
for f in sorted(files):
    b=os.path.basename(f); stem=b.rsplit('.',1)[0]
    in_wf=[k for k,v in wf.items() if b in v or f in v]
    in_t=[k for k,v in tests.items() if stem in v]
    in_s=[k for k,v in srcs.items() if k!=f and (stem in v)]
    log=subprocess.run(['git','log','-1','--format=%cs','--',f],capture_output=True,text=True).stdout.strip()
    txt=srcs[f]
    reads=sorted(set(re.findall(r'["\']((?:latest|history|data|ledgers|manifests|configs?|workbooks|schemas|health)/[^"\'\s{}]*)',txt)))[:25]
    ext=sorted(set(re.findall(r'https?://([A-Za-z0-9.-]+)',txt)))
    res.append(dict(path=f,lines=txt.count('\n'),last=log,workflows=in_wf,tests=len(in_t),imported_by=in_s[:8],paths=reads,ext=ext))
json.dump(res,open('/home/user/fx/scripts.json','w'),indent=1)
orph=[r for r in res if not r['workflows'] and not r['imported_by']]
print(len(res),'scripts; orphan (no workflow, no import):',len(orph),'; test-only:',sum(1 for r in orph if r['tests']))
for r in orph: print(' ',r['path'],r['lines'],r['last'],'tests=%d'%r['tests'])
