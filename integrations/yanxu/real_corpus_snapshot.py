"""Export explicitly authorized literature using SQLite read-only transactions."""
import hashlib
import json
from pathlib import Path
import sqlite3
import uuid

ROOT=Path(__file__).resolve().parents[2]
SOURCE=Path('E:/AI/codex/agent-team/prototypes/knowledge-agent/data/knowledge.sqlite3')


def export_snapshot(source=SOURCE):
    with sqlite3.connect(source.resolve().as_uri()+'?mode=ro',uri=True) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        rows=db.execute('SELECT doc_id,title,origin,text,pages FROM docs WHERE title LIKE ? ORDER BY doc_id',('%数据资产%',)).fetchall()
        documents=[]
        for identifier,title,origin,text,pages in rows:
            if not text or not text.strip():continue
            documents.append({'id':identifier,'title':title,'origin':origin,'text':text,'pages':pages,
                              'kind':'literature','level':'fulltext','text_sha256':hashlib.sha256(text.encode()).hexdigest()})
    snapshot={'schema_version':'authorized-literature-snapshot-v1','source':str(source),
              'criteria':'docs.title contains 数据资产; nonempty docs.text; ordered by doc_id',
              'selected_count':len(rows),'readable_count':len(documents),'documents':documents,
              'qrels_status':'not_available; title localization only, not semantic accuracy'}
    raw=json.dumps(snapshot,ensure_ascii=False,sort_keys=True).encode()
    directory=ROOT/'work'/('data-assets-'+uuid.uuid4().hex)
    directory.mkdir(parents=True)
    path=directory/'corpus.json'
    with path.open('xb') as file:file.write(raw)
    return {'path':str(path),'sha256':hashlib.sha256(raw).hexdigest(),'documents':len(documents)}
