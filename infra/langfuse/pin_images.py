"""Resolve public registry tags without Docker Engine or stored credentials."""
import hashlib
import json
from pathlib import Path
import re
import urllib.request
import urllib.error
import urllib.parse

ROOT=Path(__file__).resolve().parent
IMAGES={
 'POSTGRES_IMAGE':('registry-1.docker.io','library/postgres','17.6','docker.io/library/postgres'),
 'REDIS_IMAGE':('registry-1.docker.io','library/redis','7.4.5','docker.io/library/redis'),
 'CLICKHOUSE_IMAGE':('registry-1.docker.io','clickhouse/clickhouse-server','25.12','docker.io/clickhouse/clickhouse-server'),
 'MINIO_IMAGE':('cgr.dev','chainguard/minio','latest','cgr.dev/chainguard/minio'),
 'LANGFUSE_WEB_IMAGE':('docker.langfuse.com','langfuse/langfuse','4.59.0','docker.langfuse.com/langfuse/langfuse'),
 'LANGFUSE_WORKER_IMAGE':('docker.langfuse.com','langfuse/langfuse-worker','4.59.0','docker.langfuse.com/langfuse/langfuse-worker'),
}
ACCEPT='application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json'


def resolve(host,repo,tag):
    url=f'https://{host}/v2/{repo}/manifests/{tag}'
    headers={'Accept':ACCEPT}
    try:
        response=urllib.request.urlopen(urllib.request.Request(url,headers=headers),timeout=25)
    except urllib.error.HTTPError as error:
        if error.code!=401:raise
        fields=dict(re.findall(r'(\w+)="([^"]+)"',error.headers.get('WWW-Authenticate','')))
        realm=fields.pop('realm')
        if urllib.parse.urlparse(realm).scheme!='https':raise ValueError('unsafe auth endpoint')
        with urllib.request.urlopen(realm+'?'+urllib.parse.urlencode(fields),timeout=25) as auth:
            data=json.load(auth)
        headers['Authorization']='Bearer '+(data.get('token') or data['access_token'])
        response=urllib.request.urlopen(urllib.request.Request(url,headers=headers),timeout=25)
    with response:
        raw=response.read(); digest='sha256:'+hashlib.sha256(raw).hexdigest()
        if response.headers.get('Docker-Content-Digest',digest)!=digest:raise ValueError('manifest digest mismatch')
    return digest


if __name__=='__main__':
    results={}
    for key,(host,repo,tag,image) in IMAGES.items():
        try:
            digest=resolve(host,repo,tag)
            results[key]={'image':image+'@'+digest,'source_tag':tag,'verified':True}
        except Exception as error:
            results[key]={'source_tag':tag,'verified':False,'error_type':type(error).__name__}
        print(key,results[key]['verified'],flush=True)
    (ROOT/'image-lock.json').write_text(json.dumps(results,indent=2),encoding='utf8')
    with (ROOT/'images.env').open('w',encoding='utf8') as file:
        for key,value in results.items():
            if value['verified']:file.write(key+'='+value['image']+'\n')
