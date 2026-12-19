import yaml, glob, re, json, os, sys
os.chdir('/home/user/repo')
out=[]
for f in sorted(glob.glob('.github/workflows/*.yml')+glob.glob('.github/workflows/*.yaml')):
    txt=open(f).read()
    d=yaml.safe_load(txt) or {}
    on=d.get(True, d.get('on'))
    if isinstance(on,str): trig={on:None}
    elif isinstance(on,list): trig={k:None for k in on}
    else: trig=on or {}
    crons=[c['cron'] for c in (trig.get('schedule') or [])] if isinstance(trig.get('schedule'),list) else []
    secrets=sorted(set(re.findall(r'secrets\.([A-Za-z0-9_]+)',txt)))
    vars_=sorted(set(re.findall(r'vars\.([A-Za-z0-9_]+)',txt)))
    scripts=sorted(set(re.findall(r'((?:scripts|tests|tools|installer|workbook_bridge)/[A-Za-z0-9_./-]+\.(?:py|sh|js|mjs|ps1))',txt)))
    uploads=[];downloads=[]
    jobs=d.get('jobs') or {}
    perms=d.get('permissions')
    writes_git=bool(re.search(r'git (push|commit)',txt))
    calls=sorted(set(re.findall(r'uses:\s*\./\.github/workflows/([A-Za-z0-9_.-]+)',txt)))
    dispatches=sorted(set(re.findall(r'workflows/([A-Za-z0-9_.-]+\.ya?ml)/dispatches',txt)) | set(re.findall(r'gh workflow run\s+"?([A-Za-z0-9_.-]+)',txt)))
    for jn,j in jobs.items():
        for s in (j.get('steps') or []):
            u=str(s.get('uses',''))
            w=s.get('with') or {}
            if 'upload-artifact' in u: uploads.append({'name':str(w.get('name')),'path':str(w.get('path'))[:300],'retention':w.get('retention-days')})
            if 'download-artifact' in u: downloads.append({'name':str(w.get('name')),'run-id':str(w.get('run-id','')),'pattern':str(w.get('pattern',''))})
    paths_w=sorted(set(re.findall(r'git add\s+([^\n;&|]+)',txt)))
    roots=sorted(set(re.findall(r'\b(latest|history|data|ledgers|manifests|health|logs|configs?|workbooks|docs|schemas)/[A-Za-z0-9_./*-]*',txt)))
    ext=sorted(set(h for h in re.findall(r'https?://([A-Za-z0-9.-]+)',txt)))
    ext+= [k for k in ['fastf1','openf1','jolpi','ergast','livetiming','f1tv','fia.com','googleapis','drive'] if k in txt.lower() and k not in ext]
    out.append(dict(file=os.path.basename(f),name=d.get('name'),triggers=sorted(map(str,trig.keys())),crons=crons,
      dispatch_types=(trig.get('repository_dispatch') or {}).get('types') if isinstance(trig.get('repository_dispatch'),dict) else None,
      workflow_run=(trig.get('workflow_run') or {}).get('workflows') if isinstance(trig.get('workflow_run'),dict) else None,
      secrets=secrets,vars=vars_,scripts=scripts,uploads=uploads,downloads=downloads,git_write=writes_git,git_add=paths_w[:10],
      calls=calls,dispatches=dispatches,ext=ext,lines=txt.count('\n'),
      noop_signals=len(re.findall(r'(exit 0|\|\| true|continue-on-error: true|NOOP|PASS_NOOP|skip)',txt))))
json.dump(out,open('/home/user/fx/wf.json','w'),indent=1)
print(len(out))
