import json,sqlite3
from scripts.sync_langfuse_console import inbox_summary

def test_started_is_incomplete_and_failed_not_success(tmp_path):
    path=tmp_path/'events.db'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE events(body TEXT,export_status TEXT)')
        for span,kind in [('a','started'),('b','started'),('b','failed')]:
            db.execute('INSERT INTO events VALUES(?,?)',(json.dumps({'trace_id':'t','span_id':span,'event_type':kind}), 'PENDING'))
    rows=inbox_summary(path)['spans']
    assert rows[0]['state']=='INCOMPLETE'
    assert rows[1]['state']=='FAILED'
