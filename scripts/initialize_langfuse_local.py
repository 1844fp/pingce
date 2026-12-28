"""Create local-only credentials and initialize one project via official headless env."""
import argparse,json,secrets,subprocess
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
DIRECTORY=ROOT/'infra/langfuse'

def initialize(site):
    if site not in ('writing','data'):raise ValueError('unknown site')
    path=DIRECTORY/'.local/credentials.json'
    path.parent.mkdir(exist_ok=True)
    if path.exists():data=json.loads(path.read_text(encoding='utf-8'))
    else:
        data={'email':'evaluation@localhost.invalid','password':secrets.token_hex(24),'projects':{}}
    if site not in data['projects']:
        data['projects'][site]={'public_key':'pk-lf-'+secrets.token_hex(16),'secret_key':'sk-lf-'+secrets.token_hex(24)}
    path.write_text(json.dumps(data,indent=2),encoding='utf-8')
    project=data['projects'][site]
    values={'LANGFUSE_INIT_ORG_ID':'evaluation-local','LANGFUSE_INIT_ORG_NAME':'Local evaluation','LANGFUSE_INIT_PROJECT_ID':'evaluation-'+site,'LANGFUSE_INIT_PROJECT_NAME':site,'LANGFUSE_INIT_PROJECT_PUBLIC_KEY':project['public_key'],'LANGFUSE_INIT_PROJECT_SECRET_KEY':project['secret_key'],'LANGFUSE_INIT_USER_EMAIL':data['email'],'LANGFUSE_INIT_USER_NAME':'Local evaluator','LANGFUSE_INIT_USER_PASSWORD':data['password']}
    envfile=DIRECTORY/'.env.init'
    envfile.write_text('\n'.join(k+'='+v for k,v in values.items()),encoding='utf-8')
    command=['docker','compose','--env-file','images.env','--env-file','.env.local','--env-file','.env.init','-p','evaluation-langfuse','-f','compose.local.yaml','up','-d','--no-deps','langfuse-web']
    command[command.index('up'):command.index('up')]=['-f','compose.ext4.yaml']
    return subprocess.run(command,cwd=DIRECTORY,timeout=120).returncode

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('site',choices=['writing','data'])
    raise SystemExit(initialize(parser.parse_args().site))
