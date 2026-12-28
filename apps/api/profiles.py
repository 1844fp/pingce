"""Server-owned application profiles; separate sites never trust a client-selected domain."""
import os
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
WRITING={'yanxu-agent-offline','yanxu-local','yanxu-workflow','yanxu-lifecycle','yanxu-boundaries','yanxu-knowledge','yanxu-browser'}


def profile():
    value=os.getenv('EVAL_SERVICE_PROFILE','hub')
    if value not in ('hub','writing','data'):raise RuntimeError('Unknown evaluation service profile')
    return value


def default_database():
    return ROOT/'evaluation.db' if profile()=='hub' else ROOT/'instances'/profile()/'evaluation.db'


def default_artifacts():
    return ROOT/'data/artifacts' if profile()=='hub' else ROOT/'instances'/profile()/'data/artifacts'


def dataset_allowed(body):
    if profile()=='hub':return True
    required={'yanxu-writing-v1','yanxu-agent-v1'} if profile()=='writing' else {'data-platform-v1','data-platform-v2','data-platform-http-v1'}
    return bool(body.get('cases')) and all(c.get('evaluation','exact') in required for c in body['cases'])


def target_allowed(body):
    if profile()=='hub':return True
    return body.get('adapter')=='http' or body.get('adapter') in (WRITING if profile()=='writing' else {'data-platform-local','datahub-http'})


def run_allowed(spec):return dataset_allowed(spec.get('dataset',{})) and target_allowed(spec.get('target',{}))


def bind_database(db):
    db.execute('INSERT OR IGNORE INTO instance_identity VALUES(1,?)',(profile(),))
    owner=db.execute('SELECT profile FROM instance_identity WHERE singleton=1').fetchone()[0]
    if owner!=profile():raise RuntimeError('数据库属于另一个评测站点，拒绝共用运行库')
