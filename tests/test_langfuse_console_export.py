"""Offline contracts for the authenticated, redacted Langfuse console export."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts.sync_langfuse_console import fetch_project, normalize_observation


def client_for(rows=(), scores=()):
    def response(items):
        return SimpleNamespace(data=[SimpleNamespace(model_dump=lambda r=r: r) for r in items], cursor='another-page')
    return SimpleNamespace(api=SimpleNamespace(
        observations=SimpleNamespace(get_many=Mock(return_value=response(rows))),
        scores=SimpleNamespace(get_many=Mock(return_value=response(scores)))))


def test_export_removes_content_and_sensitive_metadata():
    secret = 'NEVER-EXPORT-PRIVATE-CONTENT'
    client = client_for([{
        'id': 'o1', 'trace_id': 't1', 'project_id': 'p1',
        'input': secret, 'output': secret, 'metadata': {'key': secret},
        'name': secret, 'model': secret, 'usage_details': {'input': 12, 'output': 3},
    }], [{'id': 's1', 'trace_id': 't1', 'observation_id': 'o1',
          'name': secret, 'value': 0.8, 'comment': secret, 'metadata': secret}])
    result = fetch_project(client, 'writing')
    assert result['status'] == 'OK'
    assert secret not in json.dumps(result)
    assert set(result['scores'][0]) == {'id', 'trace_id', 'observation_id', 'name_hash', 'value'}
    assert result['observations'][0]['usage'] == {'input': 12, 'output': 3, 'cache': None, 'reasoning': None}
    assert result['observations'][0]['total_cost'] is None


def test_latest_snapshot_is_bounded_and_does_not_follow_cursor():
    client = client_for()
    result = fetch_project(client, 'data')
    assert result['limit'] == 50
    for endpoint in (client.api.observations, client.api.scores):
        endpoint.get_many.assert_called_once()
        args = endpoint.get_many.call_args.kwargs
        assert args['limit'] == 50
        assert args['request_options'] == {'max_retries': 0, 'timeout_in_seconds': 10}
        assert 'cursor' not in args
    assert client.api.observations.get_many.call_args.kwargs['fields'] == 'core,time,usage,metrics'


@pytest.mark.parametrize('endpoint', ['observations', 'scores'])
def test_service_failure_is_unknown_and_does_not_leak_exception(endpoint):
    client = client_for([{'id': 'partial'}])
    getattr(client.api, endpoint).get_many.side_effect = RuntimeError('private-key-and-body')
    result = fetch_project(client, 'writing')
    assert result['status'] == 'ERROR'
    assert result['observations'] is None and result['scores'] is None
    assert result['error_class'] == 'RuntimeError'
    assert 'private-key-and-body' not in json.dumps(result)


def test_project_clients_are_isolated_and_no_cached_cross_site_results():
    writing = fetch_project(client_for([{'id': 'w', 'project_id': 'writing-project'}]), 'writing')
    data = fetch_project(client_for([{'id': 'd', 'project_id': 'data-project'}]), 'data')
    assert writing['site'] == 'writing' and data['site'] == 'data'
    assert [r['project_id'] for r in writing['observations']] == ['writing-project']
    assert [r['project_id'] for r in data['observations']] == ['data-project']


@pytest.mark.parametrize('value', [None, '12', True, float('nan'), float('inf'), float('-inf')])
def test_unknown_or_nonfinite_usage_and_cost_are_null(value):
    row = normalize_observation({'usage_details': {'input': value}, 'total_cost': value})
    assert row['usage']['input'] is None
    assert row['total_cost'] is None


@pytest.mark.parametrize('usage', [None, [], ['invalid'], 'invalid'])
def test_malformed_usage_cannot_break_other_observation_fields(usage):
    row = normalize_observation({'id': 'o1', 'usage_details': usage})
    assert row['id'] == 'o1'
    assert all(v is None for v in row['usage'].values())


def test_latency_from_timestamp_is_seconds_not_native_ambiguous_value():
    row = normalize_observation({'start_time': '2026-11-24T00:00:00Z',
                                 'end_time': '2026-11-24T00:00:01.250Z', 'latency': 1250})
    assert row['latency_seconds'] == 1.25
    assert normalize_observation({})['latency_seconds'] is None
    assert normalize_observation({'start_time': 'invalid', 'end_time': 'invalid'})['latency_seconds'] is None


def test_explicit_zero_is_preserved_without_double_counting_subsets():
    row = normalize_observation({'usage_details': {'input': 10, 'output': 5, 'cache': 4, 'reasoning': 2}, 'total_cost': 0})
    assert row['usage'] == {'input': 10, 'output': 5, 'cache': 4, 'reasoning': 2}
    assert row['total_cost'] == 0
    assert 'total_tokens' not in row
