import openpyxl,glob,os,sys,json
prev=set()
out='/home/user/dump'
summary=[]
for f in sorted(glob.glob('/home/user/wb/v*.xlsx')):
    v=os.path.basename(f)[:-5]
    wb=openpyxl.load_workbook(f,read_only=False,data_only=False)
    names=wb.sheetnames
    new=[n for n in names if n not in prev]
    nform=0
    os.makedirs(f'{out}/{v}',exist_ok=True)
    for n in names:
        ws=wb[n]
        rows=[]
        for r in ws.iter_rows(values_only=True):
            if any(c is not None for c in r):
                rows.append('\t'.join('' if c is None else str(c) for c in r))
                nform+=sum(1 for c in r if isinstance(c,str) and c.startswith('='))
        if n in new:
            open(f'{out}/{v}/'+n.replace('/','_')+'.tsv','w').write('\n'.join(rows))
    summary.append((v,len(names),len(new),nform,new))
    prev=set(names) if v not in ('v19','v20','v21','v22','v23') else prev|set(names)
for s in summary: print(s[0],s[1],'new',s[2],'formulas',s[3]); print('   ',s[4])
