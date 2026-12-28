"""Actual business BM25 on synthetic isolated corpus, no historical release claims."""
import hashlib
import json
from pathlib import Path
import subprocess
from apps.api.writing_metrics import aggregate_metrics

ROOT=Path(__file__).resolve().parents[2]
BUSINESS=Path('E:/AI/codex/writing-site/src')


def experiment_input():
    docs=[('a','Solar storage','Solar energy battery storage reduces evening electricity shortages.'),
          ('b','Solar panels','Solar energy photovoltaic panels produce daytime electricity.'),
          ('c','Wind storage','Wind turbine battery storage supports renewable electricity.'),
          ('d','Finance','Corporate bond interest rates and market liquidity.')]
    return {'k':2,'corpus':[dict(id=i,title=t,text=text,kind='literature',level='fulltext') for i,t,text in docs],
            'tasks':[{'id':'storage','queries':{'baseline':'energy','candidate':'solar battery storage'},'qrels':{'a':3,'b':1,'c':1,'d':0}},
                     {'id':'finance','queries':{'baseline':'market','candidate':'corporate bond interest'},'qrels':{'a':0,'b':0,'c':0,'d':3}},
                     {'id':'negative','queries':{'baseline':'galaxy','candidate':'galaxy telescope'},'qrels':{'a':0,'b':0,'c':0,'d':0}}]}


def manifest():
    files=sorted(BUSINESS.glob('*.mjs'))+[Path(__file__),Path(__file__).with_suffix('.mjs')]
    return {str(p.relative_to(BUSINESS)) if p.parent==BUSINESS else p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in files}


def run_experiment():
    frozen=experiment_input();before=manifest()
    process=subprocess.run(['node',str(Path(__file__).with_suffix('.mjs'))],input=json.dumps(frozen),
        capture_output=True,text=True,encoding='utf-8',timeout=30,check=True)
    if before!=manifest():raise ValueError('source changed during retrieval experiment')
    hits=json.loads(process.stdout);reports={}
    tasks={t['id']:t for t in frozen['tasks']}
    for version in ('baseline','candidate'):
        records=[]
        for row in hits:
            ranking=list(dict.fromkeys(h['sourceId'] for h in row['versions'][version]))
            records.append(dict(event_id=version+'-'+row['task_id'],task_id=row['task_id'],task_version='frozen-v1',
                evidence_mode='real_retrieval_synthetic_corpus',applicable=['recall_at_k','mrr','ndcg_at_k'],
                rag={'ranking':ranking,'qrels':tasks[row['task_id']]['qrels'],'labels_complete':True}))
        reports[version]=aggregate_metrics(records,{'k':frozen['k'],'currency':'CNY'})
    return {'schema_version':'retrieval-configuration-experiment-v1','input':frozen,'source_manifest':before,
            'raw_hits':hits,'reports':reports,'real_quality_validated':False,
            'limits':['Real business retrieval, synthetic corpus and fixed labels; configuration experiment, not historical releases','Query refinement compared; no model, production corpus or network accessed']}
