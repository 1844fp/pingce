"""Offline-viewable decision and trace report. Export allowlisted metadata only."""
import argparse
from html import escape
import json
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

import httpx

ROOT = Path(__file__).resolve().parents[1]


def render_report(get, run_id, *, synthetic=False):
    esc=lambda v:escape(str(v),quote=True)
    prefix='/api/v1/runs/'+quote(run_id,safe='')
    decision=get(prefix+'/decision-report')
    summary=decision['summary']
    parts=['<!doctype html><html lang="zh-CN"><meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width,initial-scale=1">',
           '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">',
           '<title>写作评测结论与证据</title><style>body{font:16px/1.7 system-ui;max-width:66rem;margin:auto;padding:2rem;color:#172629}details{border-top:1px solid #b9c6c4;padding:.7rem}summary{cursor:pointer}small{overflow-wrap:anywhere}</style>',
           '<main><h1>写作评测结论与证据</h1>']
    if synthetic:
        parts.append('<p>合成用例演示 · 模型调用为零</p>')
    parts.append(f'<p>候选版本 {esc(decision["version"])} · 评测结论 <strong>{esc(summary["gate"])}</strong> · 业务发布尚未批准</p>')
    parts.append(f'<p>样本记录 {len(decision["observations"])} 条 · 完整覆盖 {esc(summary.get("coverage_complete"))}</p>')
    parts.append('<p>展开样本可查追踪编号、用量与该问题历次复测结果。</p>')
    for row in decision['observations']:
        parts.append(f'<details><summary>{esc(row["case_id"])} · 第 {esc(row["repetition"]+1)} 次 · {esc(row["status"])}</summary>')
        parts.append('<p>未通过或待复核指标：'+('、'.join(esc(metric) for metric in row['metrics']) or '无')+'</p>')
        if row['trace_id']:
            trace=get(prefix+'/traces/'+quote(row['trace_id'],safe=''))
            sample=trace['sample']
            if trace['run_id']!=run_id or trace['trace_id']!=row['trace_id']:
                raise ValueError('trace identity mismatch')
            usage=(sample.get('observability') or {}).get('usage') or {}
            numeric=lambda v:esc(v) if type(v) in (int,float) and v>=0 else '未知'
            parts.append(f'<small>追踪 {esc(trace["trace_id"])}</small><p>输入 Token {numeric(usage.get("input_tokens"))} · 输出 Token {numeric(usage.get("output_tokens"))} · 耗时 {numeric(sample.get("latency_ms"))} ms</p>')
            if not trace['issue_ids']:
                parts.append('<p>尚无关联问题记录。</p>')
            for issue in trace['issue_ids']:
                history=get('/api/v1/badcases/'+quote(issue,safe=''))['history']
                parts.append(f'<p>问题编号 <small>{esc(issue)}</small></p><ul>')
                for event in history:
                    state=event.get('state') if event['kind']=='badcase-replay' else '首次或再次发现'
                    parts.append(f'<li>{esc(state)} · 运行 {esc(event["run_id"])}</li>')
                parts.append('</ul>')
        else:
            parts.append('<p>追踪缺失。</p>')
        parts.append('</details>')
    return ''.join(parts)+'</main></html>'


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_id')
    parser.add_argument('--port',type=int,default=8767)
    parser.add_argument('--project',default='default')
    args=parser.parse_args()
    with httpx.Client(base_url=f'http://127.0.0.1:{args.port}',trust_env=False,follow_redirects=False,
                      headers={'X-Project':args.project},timeout=30) as client:
        def fetch(path):
            response=client.get(path)
            response.raise_for_status()
            return response.json()
        html=render_report(fetch,args.run_id)
    output=ROOT/'reports'/('writing-decision-'+uuid4().hex+'.html')
    output.write_text(html,encoding='utf-8')
    print(output)
