"""Export only receipt metadata to local Langfuse and verify the resulting tree."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time
import uuid

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from apps.api.agentops import subscription_reports
from run import local_langfuse_environment


def receipts(run_id):
    summary = next((item for item in subscription_reports() if item['id'] == run_id), None)
    if not summary:
        raise ValueError('No completed run with verified receipt totals')
    source = ROOT / 'reports' / f'agentops-gpt-{run_id}.json'
    raw = source.read_bytes()
    return json.loads(raw)['calls'], hashlib.sha256(raw).hexdigest()


def verify_local(run_id):
    """Reconstruct the measured intervals locally, without contacting a collector."""
    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    calls, digest = receipts(run_id)
    provider = TracerProvider()
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = provider.get_tracer('agentops.receipts')
    begin = min(c['started'] for c in calls)
    end = max(c['started'] + c['duration_ms'] for c in calls)
    root = tracer.start_span('agentops.receipt-replay', start_time=begin * 1_000_000)
    context = trace.set_span_in_context(root)
    expected = {}
    for call in calls:
        usage = call['usage']
        tokens = usage['input_tokens'] + usage['output_tokens']
        start = call['started']
        expected[call['stage']] = (tokens, call['duration_ms'])
        span = tracer.start_span(call['stage'], context=context, start_time=start * 1_000_000,
                                 attributes={'tokens': tokens})
        span.end(end_time=(start + call['duration_ms']) * 1_000_000)
    root.end(end_time=end * 1_000_000)
    spans = exporter.get_finished_spans()
    provider.shutdown()
    children = [s for s in spans if s.parent == root.get_span_context()]
    actual = {s.name: (s.attributes['tokens'], (s.end_time - s.start_time) // 1_000_000) for s in children}
    if len(spans) != 4 or len(children) != 3 or actual != expected:
        raise ValueError('Local trace mismatch')
    return {'status': 'VERIFIED_LOCAL', 'source_sha256': digest,
            'trace_id': format(root.get_span_context().trace_id, '032x'),
            'root_id': format(root.get_span_context().span_id, '016x'),
            'children': [{'stage': s.name, 'id': format(s.context.span_id, '016x'),
                          'parent': format(s.parent.span_id, '016x'),
                          'tokens': actual[s.name][0], 'duration_ms': actual[s.name][1]} for s in children]}


def verify(run_id):
    from langfuse import Langfuse

    calls, digest = receipts(run_id)
    config = local_langfuse_environment('writing')
    prefix = 'EVAL_WRITING_LANGFUSE_'
    url = config[prefix + 'BASE_URL']
    if url != 'http://127.0.0.1:3300':
        raise ValueError('Unexpected service address')
    with httpx.Client(timeout=5, trust_env=False, follow_redirects=False) as transport:
        transport.get(url + '/api/public/health').raise_for_status()
        client = Langfuse(public_key=config[prefix + 'PUBLIC_KEY'],
                          secret_key=config[prefix + 'SECRET_KEY'], base_url=url,
                          httpx_client=transport, timeout=5)
        try:
            expected = {}
            with client.start_as_current_observation(as_type='span', name='agentops.receipt-replay',
                    metadata={'run_id': run_id, 'input_scope': 'synthetic', 'release_approved': False}) as root:
                for call in calls:
                    with client.start_as_current_observation(as_type='span', name='agentops.' + call['stage'],
                            metadata={'original_ms': call['duration_ms']}) as child:
                        count = call['usage']['input_tokens'] + call['usage']['output_tokens']
                        child.score(name='receipt-tokens', value=count, data_type='NUMERIC')
                        expected[child.id] = count
            client.flush()
            query = dict(trace_id=root.trace_id, limit=20,
                         request_options={'max_retries': 0, 'timeout_in_seconds': 5})
            for _ in range(12):
                observations = client.api.observations.get_many(fields='core', **query).data
                scores = client.api.scores.get_many(name='receipt-tokens', **query).data
                children = {row.id for row in observations if row.parent_observation_id == root.id}
                if (any(row.id == root.id for row in observations) and children == set(expected)
                        and {s.observation_id: s.value for s in scores} == expected):
                    return {'status': 'VERIFIED', 'trace_id': root.trace_id, 'children': len(children),
                            'source_sha256': digest}
                time.sleep(1)
            return {'status': 'UNCONFIRMED', 'trace_id': root.trace_id}
        finally:
            client.shutdown()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('run_id', type=uuid.UUID)
    parser.add_argument('--local-only', action='store_true')
    args = parser.parse_args()
    run_id = str(args.run_id)
    try:
        result = verify_local(run_id) if args.local_only else verify(run_id)
    except Exception as exc:
        result = {'status': 'ERROR', 'error_class': type(exc).__name__}
    result.update(run_id=run_id, mode='receipt-replay', model_calls=0,
                  destination='local-otel' if args.local_only else 'langfuse')
    path = ROOT / 'reports' / f'agentops-trace-{uuid.uuid4()}.json'
    with path.open('x', encoding='utf8') as output:
        json.dump(result, output, indent=2)
    print(path.name, result)
    sys.exit(0 if result['status'] in ('VERIFIED', 'VERIFIED_LOCAL') else 1)
