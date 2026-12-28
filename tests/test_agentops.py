import subprocess

import pytest
from fastapi.testclient import TestClient

from apps.api import agentops, main


def test_end_to_end_replay(monkeypatch):
    monkeypatch.setenv('EVAL_SERVICE_PROFILE', 'hub')
    client = TestClient(main.app)
    headers = {'X-Project': 'agentops-test'}
    response = client.post('/api/v1/agentops/replay', headers=headers)
    assert response.status_code == 201
    result = response.json()['body']
    assert result['status'] == 'NEEDS_REVIEW', result['stages']
    assert result['model_calls'] == 0 and result['release_approved'] is False
    assert result['transport'] == 'opencode-loopback-replay'
    assert result['comparison']['regressions'] == 0
    assert result['comparison']['candidate'] == 5
    assert all(s['matched'] == 9 for s in result['summary'].values())
    for row in result['replay']['rows']:
        assert row['events'].count('tool_execution_end') == 1
    assert client.get('/api/v1/agentops/reports', headers=headers).json()[0]['body'] == result
    assert client.get('/api/v1/agentops/reports', headers={'X-Project':'unrelated'}).json() == []
    monkeypatch.setattr(main, 'profile', lambda: 'data')
    assert client.get('/api/v1/agentops/reports').status_code == 404
    assert client.post('/api/v1/agentops/replay').status_code == 404


@pytest.mark.parametrize('patch', [{}, {'require_known_evidence': 1},
                                  {'require_known_evidence': True, 'extra': True}])
def test_patch_scope(patch):
    with pytest.raises(ValueError):
        agentops.compare(patch)


def test_budget_stops_partial_loop():
    result = subprocess.run(['node', str(agentops.RUNTIME / 'runtime.mts'), '1'],
                            capture_output=True, timeout=20)
    assert result.returncode and b'budget' in result.stderr


def test_missing_cohort():
    with pytest.raises(ValueError):
        agentops.score({'source_sha256': agentops.SOURCE, 'rows': []})


def test_subscription_scope_and_redaction(monkeypatch, tmp_path):
    import json
    import uuid
    monkeypatch.setattr(agentops, 'ROOT', tmp_path)
    monkeypatch.setattr(main, 'profile', lambda: 'writing')
    directory = tmp_path / 'reports'
    directory.mkdir()
    rid = str(uuid.uuid4())
    path = directory / f'agentops-gpt-{rid}.json'
    data = dict(id=rid, mode='subscription-gpt', source=agentops.SOURCE, completed=True,
                release_approved=False, created='2026-12-14', model='gpt-test', total_tokens=6,
                calls=[dict(stage=s, model='gpt-test', usage=dict(input_tokens=1, output_tokens=1))
                       for s in ('pi', 'langgraph', 'opencode')], explanation='private',
                baseline={'R7':0,'R10':0}, candidate={'R7':3,'R10':3})
    path.write_text(json.dumps(data))
    client = TestClient(main.app)
    url = '/api/v1/agentops/subscription'
    result = client.get(url)
    assert result.json()[0]['tokens'] == 6 and 'private' not in result.text
    assert client.get(url, headers={'X-Project':'other'}).json() == []
    path.write_text(json.dumps({**data, 'total_tokens':7}))
    assert client.get(url).json() == []


def test_method_rule_guards():
    subprocess.run(['node', '--input-type=module', '-e', """
        import {normalizeMethod} from './normalization.mts';
        import assert from 'node:assert/strict';
        const normalize = value => normalizeMethod(value,['A','B'],'unique_allowed_intersection');
        assert.equal(normalize('A、B'),'A、B');
        assert.equal(normalize('AB'),'AB');
        assert.equal(normalize('A'),'A');
        assert.equal(normalize('X、B'),'B');
        assert.equal(normalize('B、X'),'B');
        assert.throws(()=>normalizeMethod('A',['A'],'unknown'));
    """], cwd=agentops.RUNTIME, check=True, timeout=10)


def test_plan_repairs_reject_ambiguous_fragments_and_keep_unresolved_ids():
    subprocess.run(['node', '--input-type=module', '-e', """
        import {locate,repairPlan} from './plan-repair.mts';
        import assert from 'node:assert/strict';
        const policy={minimum:10,coverage:0.5,requireUnique:true,dropMetadataOnly:true};
        const part='abcdefghij';
        assert.equal(locate(part+' '+part,part+'?',policy),undefined);
        assert.equal(locate('abcd','abcd?',policy),undefined);
        assert.equal(locate(part,part,policy),undefined);
        assert.equal(locate(part,part+'?',policy).part,part);
        const original={fields:[],methods:[],chapters:[
          {evidenceIds:['profile']},{evidenceIds:['profile','unknown']},
          {evidenceIds:['profile','evidence:1']}]};
        const input={sources:[{id:'evidence:1'}]};
        const {plan,changes}=repairPlan(original,input,policy);
        assert.equal(changes.length,1);
        assert.deepEqual(plan.chapters.slice(0,2),original.chapters.slice(0,2));
        assert.deepEqual(plan.chapters[2].evidenceIds,['evidence:1']);
        assert.equal(original.chapters[2].evidenceIds.length,2);
        assert.throws(()=>repairPlan(original,input,{...policy,requireUnique:false}));
    """], cwd=agentops.RUNTIME, check=True, timeout=10)


def test_plan_replay_requires_same_candidate_and_site(monkeypatch, tmp_path):
    import json
    import uuid
    monkeypatch.setattr(agentops, 'ROOT', tmp_path)
    monkeypatch.setattr(main, 'profile', lambda: 'writing')
    directory = tmp_path / 'reports'
    directory.mkdir()
    run_id, check_id = str(uuid.uuid4()), str(uuid.uuid4())
    stage = dict(baseline='rejected', baseline_again='rejected', quotes_only='rejected',
                 candidate='accepted', unknown_id='章节引用未知证据')
    record = dict(source=agentops.SOURCE, status='NEEDS_REVIEW', completed=True, release_approved=False,
                  candidate_sha256='a'*64, frozen={'source':'b'*64}, changes=[{'private':'value'}],
                  policy={'minimum':10}, versions={'R7':stage,'R10':stage})
    run = dict(record,id=run_id, mode='--subscription', model_calls=1, created='2026-12-14',
               model_input='generic-only', receipt={'usage':dict(input_tokens=1, output_tokens=2, total_tokens=3)})
    check = dict(record,id=check_id, mode='--verify', model_calls=0, prior=run_id)
    (directory/f'writing-plan-{run_id}.json').write_text(json.dumps(run))
    path = directory/f'writing-plan-{check_id}.json'
    client = TestClient(main.app)
    url = '/api/v1/agentops/plans'
    assert client.get(url).json() == []
    path.write_text(json.dumps(check))
    assert client.get(url).json()[0]['tokens'] == 3
    assert 'private' not in client.get(url).text
    assert client.get(url, headers={'X-Project':'other'}).json() == []
    path.write_text(json.dumps(dict(check,candidate_sha256='b'*64)))
    assert client.get(url).json() == []
    path.write_text(json.dumps(check))
    monkeypatch.setattr(main, 'profile', lambda: 'data')
    assert client.get(url).json() == []


def test_cancel_is_project_scoped_and_releases_slot(monkeypatch):
    original = agentops.run

    def stop(event):
        assert agentops.replay('other', 'next') is None
        assert not agentops.cancel('other', 'id')
        assert agentops.cancel('writing', 'id')
        return original(event)

    monkeypatch.setattr(agentops, 'run', stop)
    result = agentops.replay('writing', 'id')
    assert result['status'] == 'CANCELLED' and not result['stages']
    assert not agentops.cancel('writing', 'id')


def test_failed_runtime_blocks_repair(monkeypatch):
    def fail(*args):
        raise subprocess.TimeoutExpired('node', 40)
    monkeypatch.setattr(agentops, 'execute', fail)
    report = agentops.run()
    assert report['status'] == 'ERROR' and not report['release_approved']
    assert report['stages'][-1]['error_type'] == 'TARGET_ERROR'
    assert 'comparison' not in report
