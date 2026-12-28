"""Run or recheck the complete fixed evaluation roster of one local site."""
import argparse
import json
import os
from pathlib import Path
import sys
import time
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from apps.api.capabilities import SUITES
from scripts.check_gate import check

PORTS = {'writing': 8767, 'data': 8768}
SCHEMA = 'site-release-gate-v1'


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def roster(site):
    return {suite: adapter for suite, _, adapter, _ in SUITES
            if (suite == 'data' or suite.startswith('data-')) == (site == 'data')}


def templates(site):
    folder = ROOT / 'benchmarks' / ('data_platform' if site == 'data' else 'yanxu')
    defaults = {'checks': [], 'tags': [], 'forbidden_actions': [], 'evaluation': 'exact',
                'process_contract': None, 'data_contract': None}
    expected = {}
    for suite, _, _, filename in SUITES:
        if suite in roster(site):
            template = json.loads((folder / filename).read_text(encoding='utf-8-sig'))
            # The browser template includes an editorial note outside the API case schema.
            template['cases'] = [defaults | {key: value for key, value in case.items()
                                             if key != 'review_rubric'}
                                 for case in template['cases']]
            expected[suite] = template
    return expected


def preflight(api, site):
    caps = api('capabilities')
    if caps.get('service_profile') != site:
        raise ValueError('站点身份与指定范围不一致')
    counts = {item['suite']: item['configured_cases'] for item in caps['suites']}
    if set(counts) != set(roster(site)) or len(counts) != len(caps['suites']):
        raise ValueError('服务套件清单与本地发布范围不一致')
    if any(type(count) is not int or count <= 0 for count in counts.values()):
        raise ValueError('服务套件样本数无效')
    return counts, caps['evaluator_hash']


def run_suite(api, suite, count, timeout, record):
    prepared = api('preparations', {'suite': suite})
    if prepared['suite'] != suite or prepared['case_count'] != count:
        raise ValueError('冻结组合与套件不一致')
    record.update(dataset_id=prepared['dataset_id'], target_id=prepared['baseline_target_id'])
    seconds = 60 if suite == 'browser' else 55 if suite in (
        'data-evidence', 'data-orchestration', 'data-supervision') else 25
    run = api('runs', {'name': '整站发布门禁 · ' + suite, 'dataset_id': record['dataset_id'],
                       'target_id': record['target_id'], 'timeout_seconds': seconds,
                       'max_calls': count}, str(uuid4()))
    rid = str(UUID(run['id']))
    record['run_id'] = rid
    deadline = time.monotonic() + timeout
    while run['status'] in ('QUEUED', 'RUNNING'):
        if time.monotonic() >= deadline:
            api(f'runs/{rid}/cancel', {})
            raise TimeoutError('套件未在时限内完成，已请求取消')
        time.sleep(.3)
        run = api(f'runs/{rid}')


def verify(api, record, adapter, expected, evaluator_hash):
    rid = str(UUID(record['run_id']))
    report = api(f'runs/{rid}/report')
    run = report['run']
    spec = run['spec']
    if (run['id'] != rid or spec['dataset_id'] != record['dataset_id']
            or spec['target_id'] != record['target_id'] or spec['target']['adapter'] != adapter
            or spec['target']['mode'] != 'correct' or spec['evaluator_hash'] != evaluator_hash
            or spec.get('repetitions') != 1 or spec['dataset'].get('cases') != expected['cases']
            or spec['dataset'].get('snapshot') != expected['snapshot']
            or spec['dataset'].get('source_run_id')):
        raise ValueError('运行证据与冻结组合或当前评分器不一致')
    allowed, reason = check(report, record['target_id'])
    summary = run['summary']
    record.update(allowed=allowed, reason=reason, gate=summary['gate'],
                  completed=summary['completed'], total=summary['total'])


def evaluate(api, site, project, timeout, previous=None):
    result = {'schema_version': SCHEMA, 'site': site, 'project': project, 'allowed': False, 'suites': []}
    try:
        counts, evaluator_hash = preflight(api, site)
        expected = templates(site)
        if counts != {suite: len(value['cases']) for suite, value in expected.items()}:
            raise ValueError('服务样本数与本地模板不一致')
        result['evaluator_hash'] = evaluator_hash
        saved = {}
        if previous is not None:
            if (previous.get('schema_version'), previous.get('site'), previous.get('project'),
                    previous.get('evaluator_hash')) != (SCHEMA, site, project, evaluator_hash):
                raise ValueError('复核记录的站点、项目或评分器版本不匹配')
            saved = {row['suite']: row for row in previous['suites']}
            if set(saved) != set(counts) or len(saved) != len(previous['suites']):
                raise ValueError('复核记录缺少完整套件')
        for suite, adapter in roster(site).items():
            row = {'suite': suite, 'configured_cases': counts[suite], 'allowed': False}
            result['suites'].append(row)
            try:
                if previous is None:
                    run_suite(api, suite, counts[suite], timeout, row)
                else:
                    row.update({key: saved[suite][key] for key in ('run_id','dataset_id','target_id')})
                verify(api, row, adapter, expected[suite], evaluator_hash)
            except Exception as exc:
                row['error'] = type(exc).__name__
                row['reason'] = str(exc) if isinstance(exc, (ValueError, TimeoutError)) else '无法取得完整套件证据'
    except Exception as exc:
        result['error'] = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
    result['allowed'] = (len(result['suites']) == len(roster(site))
                         and all(row['allowed'] for row in result['suites']))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--site', choices=PORTS, required=True)
    parser.add_argument('--url')
    parser.add_argument('--project', default='default')
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--recheck', type=Path)
    parser.add_argument('--timeout', type=float, default=240)
    args = parser.parse_args()
    origin = args.url or f'http://127.0.0.1:{PORTS[args.site]}'
    parsed = urlsplit(origin)
    if (parsed.scheme != 'http' or parsed.hostname not in ('localhost', '127.0.0.1')
            or parsed.username is not None or parsed.password is not None or parsed.path not in ('', '/')
            or parsed.query or parsed.fragment or parsed.port is None):
        parser.error('仅允许带端口的本机 HTTP 站点地址')
    destination = args.report.resolve()
    if not destination.is_relative_to(ROOT) or (args.recheck and args.recheck.resolve() == destination):
        parser.error('报告须位于项目根内，且不能覆盖复核输入')
    if destination.exists():
        parser.error('报告路径已存在，请指定新路径')
    if not 0 < args.timeout <= 3600:
        parser.error('timeout 须在 0 到 3600 秒之间')
    opener = build_opener(ProxyHandler({}), NoRedirect())
    headers = {'X-Project': args.project, 'Content-Type': 'application/json'}
    if token := os.getenv('EVAL_CLIENT_TOKEN'):
        headers['Authorization'] = 'Bearer ' + token

    def api(path, body=None, key=None):
        request = Request(origin.rstrip('/') + '/api/v1/' + path,
                          data=json.dumps(body).encode() if body is not None else None,
                          headers=headers | ({'Idempotency-Key': key} if key else {}))
        with opener.open(request, timeout=15) as response:
            return json.load(response)

    previous = json.loads(args.recheck.read_text(encoding='utf-8')) if args.recheck else None
    result = evaluate(api, args.site, args.project, args.timeout, previous)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open('x', encoding='utf-8') as report:
        json.dump(result, report, ensure_ascii=False, indent=2)
    print(json.dumps({'report': str(destination), 'allowed': result['allowed'],
                      'passed': sum(row['allowed'] for row in result['suites'])}, ensure_ascii=False))
    if result.get('error') or any(row.get('error') for row in result['suites']):
        return 2
    return 0 if result['allowed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
