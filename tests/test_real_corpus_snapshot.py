import sqlite3
import json
from integrations.yanxu import real_corpus_snapshot as module


def test_readonly_snapshot_filters_without_mutation(tmp_path,monkeypatch):
    dbpath=tmp_path/'source.db'
    with sqlite3.connect(dbpath) as db:
        db.execute('create table docs(doc_id,title,origin,text,pages)')
        db.executemany('insert into docs values(?,?,?,?,?)',[('a','数据资产研究','test','text','[]'),('b','其他','test','text','[]')])
    before=dbpath.read_bytes();monkeypatch.setattr(module,'ROOT',tmp_path)
    result=module.export_snapshot(dbpath)
    assert result['documents']==1 and dbpath.read_bytes()==before
    assert json.loads(open(result['path'],encoding='utf-8').read())['documents'][0]['id']=='a'
