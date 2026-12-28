"""Archive stage evidence without inventing unavailable historical measurements."""
import hashlib
import json
from datetime import datetime,timezone
from pathlib import Path
import uuid

ROOT=Path(__file__).resolve().parents[1]


def verify_corpus(path):
    path=Path(path).resolve()
    if not path.is_relative_to(ROOT):raise ValueError('snapshot must be inside project')
    raw=path.read_bytes();data=json.loads(raw)
    docs=data['documents']
    if not docs:raise ValueError('empty corpus')
    for doc in docs:
        if hashlib.sha256(doc['text'].encode('utf-8')).hexdigest()!=doc['text_sha256']:
            raise ValueError('document text hash mismatch: '+doc['id'])
    return {'path':str(path),'sha256':hashlib.sha256(raw).hexdigest(),'documents':len(docs),'verified_text_hashes':len(docs),'qrels_status':data.get('qrels_status')}


def make_report(corpus,stage_reports):
    return {'schema_version':'literature-version-stage-report-v1','created_at':datetime.now(timezone.utc).isoformat(),
            'corpus':verify_corpus(corpus),'stages':stage_reports,'model_calls':0,
            'unmeasured':{k:{'old':None,'new':None,'delta':None,'reason':reason} for k,reason in {
                'generation_quality':'未调用生成模型，未取得盲评标签',
                'token_cost':'未调用模型，缺少实际用量记录；不将未测量记为零',
                'user_adoption':'无真实用户采纳事件',
                'time_saving':'无人工对照计时',
                'semantic_retrieval':'无独立相关性标签，标题定位不能替代语义检索验收'}.items()},
            'real_quality_validated':False}


def save_report(report):
    directory=ROOT/'instances/writing/reports/literature-versions'
    directory.mkdir(parents=True,exist_ok=True)
    path=directory/(datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid.uuid4().hex+'.json')
    raw=json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False).encode('utf-8')
    with path.open('xb') as f:f.write(raw)
    with path.with_suffix('.sha256').open('x',encoding='ascii') as f:f.write(hashlib.sha256(raw).hexdigest())
    return path
