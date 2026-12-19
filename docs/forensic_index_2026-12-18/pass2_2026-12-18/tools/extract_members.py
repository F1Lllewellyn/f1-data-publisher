import sys,re,io,zipfile,urllib.request,subprocess,hashlib,json
sys.path.insert(0,'/home/user/fx2/tools')
aid,pat,out=sys.argv[1],sys.argv[2],sys.argv[3]
tok=subprocess.check_output(["gh","auth","token"],text=True).strip()
class NR(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*a,**k): return None
try:
    urllib.request.build_opener(NR).open(urllib.request.Request(f"https://api.github.com/repos/F1Lllewellyn/f1-data-publisher/actions/artifacts/{aid}/zip",headers={"Authorization":f"Bearer {tok}","User-Agent":"x"}))
except urllib.error.HTTPError as e: url=e.headers["Location"]
exec(open('/home/user/fx2/tools/zipindex.py').read().split('class RangeFile')[1].join(['class RangeFile','']).split('try:\n    f = RangeFile')[0]) if False else None
src=open('/home/user/fx2/tools/zipindex.py').read()
start=src.index('class RangeFile'); end=src.index('try:\n    f = RangeFile')
exec(src[start:end])
z=zipfile.ZipFile(io.BufferedReader(RangeFile(url),buffer_size=1<<20))
rx=re.compile(pat); n=0
with zipfile.ZipFile(out,'w',zipfile.ZIP_STORED) as o:
    for i in z.infolist():
        if rx.search(i.filename):
            o.writestr(i,z.read(i)); n+=1
print(n,'members')
