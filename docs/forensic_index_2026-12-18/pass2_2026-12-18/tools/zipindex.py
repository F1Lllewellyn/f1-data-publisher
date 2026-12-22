"""Read an Actions artifact ZIP's central directory via HTTP range requests (no full download).
usage: python -I zipindex.py <artifact_id> <outjson>"""
import sys, json, subprocess, io, zipfile, urllib.request, os, re

REPO = "F1Lllewellyn/f1-data-publisher"
aid, out = sys.argv[1], sys.argv[2]
tok = subprocess.check_output(["gh", "auth", "token"], text=True).strip()

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None

opener = urllib.request.build_opener(NoRedirect)
req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/actions/artifacts/{aid}/zip",
                             headers={"Authorization": f"Bearer {tok}", "User-Agent": "zipindex"})
res = {"artifact_id": aid}
try:
    opener.open(req)
    raise SystemExit("no redirect")
except urllib.error.HTTPError as e:
    if e.code != 302:
        res["error"] = f"api {e.code}"; json.dump(res, open(out, "w")); sys.exit(0)
    url = e.headers["Location"]
res["shard"] = re.search(r"https://([^.]+)\.", url).group(1)
ALLOWED={f"productionresultssa{n}" for n in (0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,30,31,32)}
if res["shard"] not in ALLOWED:
    res["error"]="shard not allowed"; json.dump(res, open(out,"w")); print(aid,res["shard"],"SKIP"); sys.exit(0)

class RangeFile(io.RawIOBase):
    def __init__(self, url):
        self.url = url; self.pos = 0; self.calls = 0
        r = urllib.request.urlopen(urllib.request.Request(url, headers={"Range": "bytes=0-0"}), timeout=60)
        self.size = int(r.headers["Content-Range"].split("/")[1])
    def seekable(self): return True
    def readable(self): return True
    def tell(self): return self.pos
    def seek(self, off, whence=0):
        self.pos = off if whence == 0 else (self.pos + off if whence == 1 else self.size + off)
        return self.pos
    def read(self, n=-1):
        if n is None or n < 0: n = self.size - self.pos
        if n == 0 or self.pos >= self.size: return b""
        end = min(self.pos + n, self.size) - 1
        self.calls += 1
        r = urllib.request.urlopen(urllib.request.Request(self.url, headers={"Range": f"bytes={self.pos}-{end}"}), timeout=120)
        d = r.read(); self.pos += len(d); return d
    def readinto(self, b):
        d = self.read(len(b)); b[:len(d)] = d; return len(d)

try:
    f = RangeFile(url)
    res["zip_bytes"] = f.size
    z = zipfile.ZipFile(io.BufferedReader(f, buffer_size=1 << 16))
    res["members"] = [[i.filename, i.file_size, f"{i.date_time[0]:04d}-{i.date_time[1]:02d}-{i.date_time[2]:02d}"] for i in z.infolist()]
    # small text samples of up to 3 manifest-like members
    samples = {}
    for i in z.infolist():
        nm = i.filename.lower()
        if len(samples) >= 4: break
        if i.file_size < 40000 and re.search(r"(manifest|summary|status|readme|receipt|decision|report)[^/]*\.(json|md|txt|csv)$", nm):
            samples[i.filename] = z.read(i).decode("utf-8", "replace")[:1500]
    res["samples"] = samples
except urllib.error.HTTPError as e:
    res["error"] = f"blob {e.code}"
except Exception as e:
    res["error"] = f"{type(e).__name__}: {str(e)[:200]}"
json.dump(res, open(out, "w"), indent=1)
print(aid, res.get("shard"), res.get("error", f"{len(res.get('members', []))} members"))
