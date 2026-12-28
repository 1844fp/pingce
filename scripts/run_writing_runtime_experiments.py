"""Execute real local modules on isolated synthetic materials and archive evidence."""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
import sys
import uuid

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def run_experiments():
    from integrations.yanxu.retrieval_experiment import run_experiment as retrieval
    from integrations.yanxu.writing_quality_experiment import run_experiment as quality
    results={}
    for name,runner in [('retrieval',retrieval),('writing_quality',quality)]:
        try:results[name]={'status':'COMPLETED','evidence':runner()}
        except Exception as exc:
            results[name]={'status':'ERROR','error_type':'EXPERIMENT_ERROR','error':str(exc)}
    return {'schema_version':'writing-runtime-experiments-v1',
            'created_at':datetime.now(timezone.utc).isoformat(),'experiments':results,
            'gate':'ERROR' if any(r['status']=='ERROR' for r in results.values()) else 'NEEDS_REVIEW',
            'real_quality_validated':False,'model_calls':0,
            'runner_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            'limits':['当前业务模块的配置与材料对照，不是历史发布版本比较',
                      '使用隔离合成材料，不证明生产检索、语义质量或用户收益',
                      '没有记录的其他指标不计算、不补造数值']}


def save_report(report):
    directory=ROOT/'instances/writing/reports/runtime-experiments'
    directory.mkdir(parents=True,exist_ok=True)
    path=directory/(datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid.uuid4().hex+'.json')
    payload=json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False)
    with path.open('xb') as f:f.write(payload.encode('utf-8'))
    with path.with_suffix('.sha256').open('x',encoding='ascii') as f:
        f.write(hashlib.sha256(payload.encode('utf-8')).hexdigest())
    return path


if __name__=='__main__':
    report=run_experiments()
    print(save_report(report))
    if report['gate']=='ERROR':raise SystemExit(1)
