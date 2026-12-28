"""Collect fresh native checks from separate environments; no service activation."""
import hashlib,json,subprocess,sys
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]

def verify():
    result={'schema_version':'agent-environments-v1','created_at':datetime.now(timezone.utc).isoformat(),'live_services_verified':False,'environments':{}}
    for name,folder,script in [('core','optional-evaluators-venv','verify_agent_stack.py'),('ragas','ragas-venv','verify_ragas_native.py')]:
        python=ROOT/'work'/folder/'Scripts/python.exe'
        if not python.is_file():result['environments'][name]={'status':'NOT_INSTALLED'};continue
        try:
            p=subprocess.run([str(python),str(ROOT/'scripts'/script)],cwd=ROOT,capture_output=True,text=True,encoding='utf-8',timeout=120)
            try:details=json.loads(p.stdout)
            except ValueError:details=None
            result['environments'][name]={'python':str(python),'exit_code':p.returncode,'details':details,'stdout':p.stdout,'stderr':p.stderr,'status':'CHECK_COMPLETED' if p.returncode==0 else 'BLOCKED'}
        except subprocess.TimeoutExpired:result['environments'][name]={'status':'BLOCKED','reason':'timeout'}
    promptfoo=ROOT/'reports/promptfoo-native-20261122.json'
    result['promptfoo']={'status':'NOT_VERIFIED','reason':'native report not available'}
    if promptfoo.is_file():
        raw=promptfoo.read_bytes()
        result['promptfoo']={'status':'RECORDED_EVIDENCE','report':str(promptfoo),'sha256':hashlib.sha256(raw).hexdigest(),'details':json.loads(raw)}
    return result

if __name__=='__main__':
    report=verify()
    output=ROOT/'reports/agent-environments-20261122.json'
    output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(output)
