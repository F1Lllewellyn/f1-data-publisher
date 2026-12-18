import json,csv,re,collections,os
O='/home/user/repo/docs/forensic_index_2026-12-18/'
W=json.load(open('/home/user/fx/wf.json')); R={r['file']:r for r in json.load(open('/home/user/fx/runs.json'))}
A=json.load(open('/home/user/fx/artifacts_all.json'))
def role(w):
    f=w['file']; t=w['triggers']
    if f in('f1_autopilot_patch_receiver.yml','f1_1c_repository_dispatch_catchall.yml'): return 'DISABLED receiver'
    if f.startswith('f1-2027-live-capture') and 'tests' not in f: return '2027 live capture (current)'
    if f in('f1-2027-model-offline-tests.yml','f1-2027-live-capture-tests.yml'): return 'CI (2027)'
    if f.startswith('dr002-') and 'tests' not in f: return 'DR-002 shadow pilot (manual, Oct 2026)'
    if re.search(r'(qatar|vegas|las-vegas|sp2026|issue367)',f): return 'One-shot 2026 event (dated)'
    if re.search(r'(run-now|safe-test|one-click|button)',f) and not w['crons']: return 'Manual button (June 2026)'
    if t==['pull_request'] or (set(t)<= {'pull_request','workflow_dispatch'} and 'test' in f) : return 'CI'
    if f.startswith('openf1-'): return 'OpenF1 ingest (scheduled)'
    if w['crons'] or w['workflow_run']: return 'Legacy 2026 engine loop (scheduled/chained)'
    return 'Manual / legacy'
rows=[]
for w in W:
    r=R.get(w['file'],{})
    rows.append(dict(file=w['file'],name=w['name'],role=role(w),state=r.get('state',''),triggers=';'.join(w['triggers']),cron=' | '.join(w['crons'])[:200],
      chained_from=';'.join(w['workflow_run'] or []),dispatches=';'.join(w['dispatches']),secrets=';'.join(s for s in w['secrets'] if s!='GITHUB_TOKEN'),
      scripts=';'.join(w['scripts']),artifacts_uploaded=';'.join(u['name'] for u in w['uploads']),retention=';'.join(str(u['retention']) for u in w['uploads'] if u['retention']),
      artifacts_downloaded=';'.join(d['name'][:80] for d in w['downloads']),git_writes='yes' if w['git_write'] else '',
      total_runs=r.get('total',''),last_run=r.get('last',''),last_event=r.get('last_event',''),last_conclusion=r.get('last_concl',''),last_success=r.get('last_success',''),
      last30=';'.join('%s=%s'%kv for kv in (r.get('recent') or {}).items())))
for f,r in R.items():
    if not any(x['file']==f for x in rows):
        rows.append(dict(file=f,name=r['name'],role='Registered, file NOT on main (branch-only)',state=r['state'],total_runs=r['total'],last_run=r['last'],last_event=r['last_event'],last_conclusion=r['last_concl'],last_success=r['last_success']))
k=list(rows[0].keys())
with open(O+'workflows.csv','w',newline='') as fh:
    c=csv.DictWriter(fh,k); c.writeheader(); [c.writerow({x:r.get(x,'') for x in k}) for r in rows]
json.dump(collections.Counter(r['role'] for r in rows),open('/home/user/fx/roles.json','w'))
# artifacts by family
def fam(n):
    n=re.sub(r'\d{8,}.*$','',n); n=re.sub(r'[-_]\d+[-_]\d+$','',n); n=re.sub(r'[-_](\d[\dTZ_.-]*)$','',n); return n.rstrip('-_')
g=collections.defaultdict(list)
for a in A: g[fam(a['name'])].append(a)
fr=[]
for k2,v in g.items():
    v.sort(key=lambda a:a['created_at'])
    fr.append(dict(family=k2,count=len(v),total_MB=round(sum(a['size_in_bytes'] for a in v)/1e6,1),largest_MB=round(max(a['size_in_bytes'] for a in v)/1e6,1),oldest_created=v[0]['created_at'][:10],first_expiry=v[0]['expires_at'][:10],newest_created=v[-1]['created_at'][:10],last_expiry=v[-1]['expires_at'][:10],newest_artifact_id=v[-1]['id'],newest_run_id=v[-1]['workflow_run']['id']))
fr.sort(key=lambda r:-r['total_MB'])
with open(O+'artifacts_by_family.csv','w',newline='') as fh:
    c=csv.DictWriter(fh,list(fr[0].keys())); c.writeheader(); c.writerows(fr)
print('families',len(fr),'total GB',round(sum(r['total_MB'] for r in fr)/1e3,1))
# scripts
S=json.load(open('/home/user/fx/scripts.json'))
with open(O+'scripts.csv','w',newline='') as fh:
    c=csv.writer(fh); c.writerow(['path','lines','last_commit','referenced_by_workflows','referenced_by_scripts','tests_mentioning','repo_paths_mentioned','external_hosts','status'])
    for s in S:
        st='wired' if s['workflows'] else ('library (imported)' if s['imported_by'] else ('test-only' if s['tests'] else 'NO STATIC REFERENCE'))
        c.writerow([s['path'],s['lines'],s['last'],';'.join(s['workflows']),';'.join(s['imported_by']),s['tests'],';'.join(s['paths'])[:300],';'.join(s['ext']),st])
D=json.load(open('/home/user/fx/data.json'))
with open(O+'data_stores_committed.csv','w',newline='') as fh:
    c=csv.writer(fh); c.writerow(['path','files','MB','last_commit','written_or_read_by_workflows','mentioned_by_scripts','tests_mentioning'])
    for d in D: c.writerow([d['path'],d['files'],round(d['bytes']/1e6,1),d['last'],';'.join(d['workflows']),';'.join(os.path.basename(x) for x in d['scripts'])[:300],d['tests']])
B=json.load(open('/home/user/fx/branches.json'))
with open(O+'branches.csv','w',newline='') as fh:
    c=csv.writer(fh); c.writerow(['branch','head','status_vs_main','ahead','behind','last_unique_commit','prs','files_unique_vs_main','top_dirs','last_commit_subject','class'])
    for b in sorted(B,key=lambda b:b['branch']):
        prs=';'.join('#%d %s'%tuple(t) for t in b['prs'])
        if b['branch']=='main': cl='default'
        elif not b['ahead']: cl='fully merged (0 unique commits) - safe-to-prune candidate'
        elif any(s=='open' for _,s in b['prs']): cl='OPEN PR - unmerged work'
        elif any(s=='merged' for _,s in b['prs']): cl='merged via squash (residual diff only)'
        elif any(s=='closed' for _,s in b['prs']): cl='closed PR, unmerged - kept'
        else: cl='NO PR - unmerged work, review'
        c.writerow([b['branch'],b['head'],b['status'],b['ahead'],b['behind'],b['last'],prs,b['nfiles'],json.dumps(b['tops']),b['msg'],cl])
print(collections.Counter(r['role'] for r in rows))
