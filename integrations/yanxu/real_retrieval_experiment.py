"""Title localization on authorized real corpus, not semantic relevance scoring."""
import hashlib
import json
from pathlib import Path
import subprocess
from integrations.yanxu.retrieval_experiment import manifest


def run_real_retrieval(snapshot_path):
    raw=Path(snapshot_path).read_bytes();snapshot=json.loads(raw)
    for doc in snapshot['documents']:
        if hashlib.sha256(doc['text'].encode()).hexdigest()!=doc['text_sha256']:
            raise ValueError('document hash mismatch')
    before=manifest()
    process=subprocess.run(['node',str(Path(__file__).with_suffix('.mjs'))],input=raw.decode(),
        capture_output=True,text=True,encoding='utf-8',timeout=600,check=True)
    if before!=manifest():raise ValueError('retrieval source drift')
    rows=json.loads(process.stdout)
    found=sum(any(h['sourceId']==r['expected_title_document_id'] for h in r['hits']) for r in rows)
    return {'schema_version':'real-corpus-title-diagnostic-v1','snapshot_sha256':hashlib.sha256(raw).hexdigest(),
            'source_manifest':before,'raw_results':rows,'title_hit_at_5':{'found':found,'total':len(rows),'rate':found/len(rows) if rows else None},
            'baseline_status':'UNAVAILABLE_NO_HISTORICAL_RETRIEVAL_MODULE',
            'semantic_accuracy':None,'improvement':None,
            'limits':['Exact title localization is not semantic retrieval accuracy','Historical release has no corresponding retrieval module; no improvement claim']}
