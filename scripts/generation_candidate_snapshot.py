"""Create read-only-stage copies of writing-site source under the shared frozen dependency tree."""
from pathlib import Path
from hashlib import sha256
import json
import shutil
import sys

root = Path(__file__).resolve().parents[1]
business = Path("E:/AI/codex/writing-site")
dep = root / "work/paired-offline-flow/deps/07bacc4705e7d4c3"
versions = dep / "generation-candidates"
kind = sys.argv[1]
assert kind in ("baseline", "candidate")
def digest(p):
    return sha256(p.read_bytes()).hexdigest()

files = [p.relative_to(business) for p in (business / "src").rglob("*") if p.is_file()]
files.extend([Path("package-lock.json"), Path("package.json")])
assert digest(business / "package-lock.json") == "07bacc4705e7d4c316030b143f9af136d425c395b7d04e96d79cb21f7ae96429"
manifest = {p.as_posix():digest(business/p) for p in sorted(files)}
data = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf8")
tag = kind + "-" + sha256(data).hexdigest()[:16]
target = versions / tag
if not target.exists():
    target.mkdir(parents=True)
    for p in files:
        (target/p).parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(business/p,target/p)
    (target / "source-files.json").write_bytes(data)
assert (target / "source-files.json").read_bytes() == data
assert all(digest(target/p)==h for p,h in manifest.items())
print(tag,len(files),sha256(data).hexdigest())
