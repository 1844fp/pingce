"""Fixed offline browser journey; local real UI/API, synthetic material, no models."""
import hashlib
import importlib.util
from pathlib import Path
import uuid

ROOT=Path(__file__).resolve().parents[2]
BUSINESS=Path('E:/AI/codex/writing-site')


def get_manifest():
    business=[BUSINESS/'server.mjs',BUSINESS/'package.json',BUSINESS/'package-lock.json']
    business+=list((BUSINESS/'src').rglob('*.mjs'))+list((BUSINESS/'web').glob('*'))
    files={'business/'+p.relative_to(BUSINESS).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(business) if p.is_file()}
    for p in (Path(__file__),ROOT/'tests/browser_writing_journey.py',ROOT/'scripts/serve_writing_journey.mjs'):
        files['evaluation/'+p.relative_to(ROOT).as_posix()]=hashlib.sha256(p.read_bytes()).hexdigest()
    return {'schema':1,'version':'browser-offline-v1','files':files}


def execute(case,spec):
    target=spec['target']
    if target['adapter']!='yanxu-browser' or target.get('mode')!='correct':raise ValueError('Only fixed browser baseline is supported')
    if case.get('input')!={'operation':'offline_browser_journey'}:raise ValueError('Only fixed synthetic browser journey is allowed')
    before=get_manifest()
    if target.get('manifest')!=before:raise ValueError('Browser application or evaluation source drift')
    path=ROOT/'tests/browser_writing_journey.py'
    module_spec=importlib.util.spec_from_file_location('evaluation_browser_journey',path)
    module=importlib.util.module_from_spec(module_spec)
    # Compile directly to avoid .pyc writes outside explicitly controlled output paths.
    exec(compile(path.read_bytes(),str(path),'exec'),module.__dict__)
    from apps.api.profiles import profile
    scope=ROOT if profile()=='hub' else ROOT/'instances'/profile()
    destination=scope/'reports'/'browser-runs'/str(uuid.uuid4())
    try:
        report=module.main(destination,scope/'work')
        output={'passed':True,'checks_completed':len(report['checks']),'server_outbound_attempts':report['server_outbound_attempts'],
                'browser_outbound_attempts':report['browser_outbound_attempts'],'model_calls':report['model_calls']}
    except AssertionError as exc:
        # An asserted business invariant failure is a scoreable failure, not a target transport error.
        output={'passed':False,'failure':str(exc)[:1000]}
    if get_manifest()!=before:raise ValueError('Browser application changed during execution')
    return {'output':output,'actions':['execute_synthetic_browser_journey'],
            'trace':[{'name':'writing_browser_journey','status':'OK' if output['passed'] else 'FAILED',
                      'mode':'real_ui_api_synthetic_material','report_directory':destination.relative_to(ROOT).as_posix(),'manifest':before}],
            'usage':{'cost':0,'currency':'USD','modelCalls':0}}
