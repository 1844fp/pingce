from concurrent.futures import ThreadPoolExecutor
from time import time
import pytest
from scripts.paper_revision_sandbox import initialize, reserve, run_revision, settle


def test_two_rounds_and_no_third_dispatch(tmp_path):
    path = tmp_path/'revisions.db'
    initialize(path, 100, int(time())+60)
    calls = []
    def revise(digit, issues):
        def execute():
            calls.append(digit)
            return dict(actual=10, artifact=digit*64, issues=issues)
        return execute
    assert run_revision(path,'one','r1','0'*64,20,revise('1',['cite']))['granted']
    assert run_revision(path,'one','r2','1'*64,20,revise('2',['cite']))['settlement']['stopped']=='unresolved_issue_repeated'
    assert not run_revision(path,'one','r3','2'*64,20,revise('3',[]))['granted']
    assert calls == ['1','2']
    for request, initial, new, issue in [('a','0','1','x'),('b','1','2','y')]:
        assert run_revision(path,'two',request,initial*64,10,revise(new,[issue]))['granted']
    assert reserve(path,'two','c','2'*64,10)['reason']=='revision_limit'
    assert run_revision(path,'three','d','1'*64,10,revise('1',['x']))['settlement']['stopped']=='unchanged_manuscript'


def test_reservations_concurrency_restart_and_deadline(tmp_path):
    path = tmp_path/'revisions.db'
    expiry = int(time()) + 60
    initialize(path,10,expiry)
    with ThreadPoolExecutor(4) as pool:
        decisions=list(pool.map(lambda n:reserve(path,str(n),str(n),'0'*64,10),range(4)))
    assert sum(d['granted'] for d in decisions)==1
    winner=next(d for d in decisions if d['granted'])
    chapter=winner['chapter']
    initialize(path,10,expiry)
    assert reserve(path,chapter,chapter,'0'*64,10)['reason']=='already_reserved'
    assert reserve(path,chapter,'new','0'*64,10)['reason']=='awaiting_reconciliation'
    assert reserve(path,'other','later','0'*64,1,now=expiry)['reason']=='deadline'
    result=settle(path,chapter,5,'1'*64,[])
    assert settle(path,chapter,5,'1'*64,[])==result
    with pytest.raises(ValueError,match='settlement conflict'):
        settle(path,chapter,4,'1'*64,[])
    assert reserve(path,chapter,'done','1'*64,1)['reason']=='issues_closed'
