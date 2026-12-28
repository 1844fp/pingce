"""Copy each domain's immutable history to new independent instances; never alter source."""
import argparse
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from apps.api.migrations import migrate
from apps.api.audit import append as audit_append
from apps.api.profiles import WRITING
ROOT=Path(__file__).resolve().parents[1]


def split(source,root=ROOT):
    source=Path(source).resolve();root=Path(root).resolve()
    destinations={site:root/'instances'/site/'evaluation.db' for site in ('writing','data')}
    if any(path.exists() for path in destinations.values()):raise FileExistsError('Independent database exists; never overwrite it')
    source_hash=hashlib.sha256(source.read_bytes()).hexdigest()
    with sqlite3.connect(source.as_uri()+'?mode=ro',uri=True) as original:
        original.row_factory=sqlite3.Row
        resources=[dict(row) for row in original.execute('SELECT * FROM resources')]
        runs=[dict(row) for row in original.execute('SELECT * FROM runs')]
        summaries={}
        for site,path in destinations.items():
            evaluations={'yanxu-writing-v1'} if site=='writing' else {'data-platform-v1','data-platform-v2','data-platform-http-v1'}
            datasets={r['id'] for r in resources if r['kind']=='dataset' and json.loads(r['body']).get('cases') and
                all(case.get('evaluation','exact') in evaluations for case in json.loads(r['body'])['cases'])}
            selected=[r for r in runs if json.loads(r['spec']).get('dataset_id') in datasets and
                (json.loads(r['spec']).get('target',{}).get('adapter') in (WRITING if site=='writing' else {'data-platform-local','datahub-http'}) or
                 json.loads(r['spec']).get('target',{}).get('adapter')=='http')]
            target_ids={json.loads(r['spec'])['target_id'] for r in selected}
            target_ids.update(r['id'] for r in resources if r['kind']=='target' and json.loads(r['body']).get('adapter') in
                              (WRITING if site=='writing' else {'data-platform-local','datahub-http'}))
            path.parent.mkdir(parents=True,exist_ok=True)
            with sqlite3.connect(path) as destination:
                destination.execute('PRAGMA foreign_keys=ON');migrate(destination)
                destination.execute('INSERT INTO instance_identity VALUES(1,?)',(site,))
                for row in resources:
                    if row['id'] in datasets|target_ids:destination.execute('INSERT INTO resources VALUES(?,?,?,?,?,?)',tuple(row.values()))
                source_tables={row[0] for row in original.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                for row in selected:
                    if row['status'] in ('QUEUED','RUNNING'):
                        row={**row,'status':'ERROR','error':'独立站点迁移不重放未完成任务','updated':time.time()}
                    destination.execute('INSERT INTO runs VALUES(?,?,?,?,?,?,?,?,?,?)',tuple(row.values()))
                    for table in ('results','reviews'):
                        for item in original.execute('SELECT * FROM '+table+' WHERE run_id=?',(row['id'],)):
                            destination.execute('INSERT INTO '+table+' VALUES('+','.join('?' for _ in item)+')',tuple(item))
                            if table=='reviews' and 'review_rubrics' in source_tables:
                                for rubric in original.execute('SELECT * FROM review_rubrics WHERE review_id=?',(item['id'],)):
                                    destination.execute('INSERT INTO review_rubrics VALUES(?,?,?)',tuple(rubric))
                    if 'gateway_sessions' in source_tables:
                        for session in original.execute('SELECT * FROM gateway_sessions WHERE run_id=?',(row['id'],)):
                            destination.execute('INSERT INTO gateway_sessions VALUES('+','.join('?' for _ in session)+')',tuple(session))
                            for event in original.execute('SELECT * FROM gateway_events WHERE session_id=?',(session['id'],)):
                                destination.execute('INSERT INTO gateway_events VALUES(?,?,?,?)',tuple(event))
                if 'preparations' in source_tables:
                    for prep in original.execute('SELECT * FROM preparations'):
                        if prep['dataset_id'] in datasets and prep['baseline_target_id'] in target_ids and (not prep['regression_target_id'] or prep['regression_target_id'] in target_ids):
                            destination.execute('INSERT INTO preparations VALUES(?,?,?,?,?,?,?)',tuple(prep))
                projects={r['project'] for r in selected}|{r['project'] for r in resources if r['id'] in datasets}
                for project in projects:audit_append(destination,project,'instance.history_imported',site,{'source_sha256':source_hash,'domain':site})
                counts={table:destination.execute('SELECT count(*) FROM '+table).fetchone()[0] for table in ('resources','runs','results','reviews')}
                if destination.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise ValueError('Imported database integrity failed')
                summaries[site]=counts
    if hashlib.sha256(source.read_bytes()).hexdigest()!=source_hash:raise ValueError('Source snapshot changed')
    document={'schema_version':'independent-site-import-v1','source_sha256':source_hash,'instances':summaries,
              'limits':'原始审计链和历史归档保留在旧入口；独立站新建导入记录，历史结果可重新归档，不重算旧审计链'}
    (root/'instances/history-import.json').write_text(json.dumps(document,ensure_ascii=False,indent=2),encoding='utf-8')
    return document


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--source',required=True,type=Path)
    print(json.dumps(split(parser.parse_args().source),ensure_ascii=False))
