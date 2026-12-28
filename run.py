"""Start an independent local evaluation site and exactly one worker."""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT=Path(__file__).resolve().parent

def local_langfuse_environment(site):
    if site not in ('writing','data'):raise ValueError('Local Langfuse requires an independent site')
    credentials=json.loads((ROOT/'infra/langfuse/.local/credentials.json').read_text(encoding='utf-8'))['projects'][site]
    prefix='EVAL_'+site.upper()+'_LANGFUSE_'
    return {prefix+key:value for key,value in {'ENABLED':'1','BASE_URL':'http://127.0.0.1:3300','SERVER_VERSION':'4.59.0','PUBLIC_KEY':credentials['public_key'],'SECRET_KEY':credentials['secret_key']}.items()}


def select_python(explicit=None,observability=False):
    selected=Path(explicit) if explicit else ROOT/'work/optional-evaluators-venv/Scripts/python.exe' if observability else Path(sys.executable)
    if not selected.is_file():raise ValueError('Selected Python environment does not exist')
    checked=subprocess.run([str(selected),'-c','import fastapi,uvicorn,httpx; import pydantic; assert hasattr(pydantic,"model_validator")'],capture_output=True,timeout=30)
    if checked.returncode:raise ValueError('Selected environment lacks compatible API dependencies; install requirements.txt into that environment first')
    return str(selected.resolve())


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile',choices=['hub','writing','data'],default='hub')
    parser.add_argument('--port',type=int)
    environment=parser.add_mutually_exclusive_group()
    environment.add_argument('--python',help='Explicit existing Python executable; never installs packages')
    environment.add_argument('--observability-env',action='store_true',help='Use the isolated optional core environment')
    parser.add_argument('--local-langfuse',action='store_true',help='Explicitly export metadata to this local site project; requires optional SDK environment')
    args=parser.parse_args()
    try:python=select_python(args.python,args.observability_env)
    except (ValueError,subprocess.TimeoutExpired) as exc:parser.error(str(exc))
    port=args.port or {'hub':8765,'writing':8767,'data':8768}[args.profile]
    if not 1024<=port<=65535:parser.error('Port must be between 1024 and 65535')
    env={**os.environ,'EVAL_SERVICE_PROFILE':args.profile,'PYTHONIOENCODING':'utf-8'}
    if args.local_langfuse:
        try:env.update(local_langfuse_environment(args.profile))
        except (ValueError,KeyError,OSError):parser.error('Local Langfuse project configuration unavailable')
    if args.profile!='hub':
        directory=ROOT/'instances'/args.profile;directory.mkdir(parents=True,exist_ok=True)
        env.update(EVAL_DB=str(directory/'evaluation.db'),EVAL_ARTIFACT_ROOT=str(directory/'data/artifacts'))
    env['EVAL_GATEWAY_BASE_URL']=f'http://127.0.0.1:{port}'
    directory=ROOT/'apps/web'/('dist' if args.profile=='hub' else 'dist-'+args.profile)
    if not (directory/'index.html').is_file():parser.error('Build this site first with scripts/build_sites.py')
    children=[]
    try:
        flags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0
        children.append(subprocess.Popen([python,'-m','uvicorn','apps.api.main:app','--host','127.0.0.1','--port',str(port)],
                                         cwd=ROOT,env=env,creationflags=flags))
        children.append(subprocess.Popen([python,'-m','apps.api.worker','--stop-on-parent-eof'],
                                         cwd=ROOT,env=env,creationflags=flags,stdin=subprocess.PIPE))
        print(f'{args.profile} evaluation: http://127.0.0.1:{port} | Ctrl+C stops API and worker',flush=True)
        while all(child.poll() is None for child in children):time.sleep(.5)
        raise SystemExit('A service exited; check its error and selected port.')
    finally:
        if len(children)==2:
            worker=children[1]
            worker.stdin.close()
            try:
                worker.wait(timeout=15)
            except subprocess.TimeoutExpired:
                print('Worker stop timed out; startup recovery will record an interrupted run.',flush=True)
        for child in children:
            if child.poll() is None:child.terminate()
        for child in children:child.wait()


if __name__=='__main__':main()
