"""Refresh a redacted file-console snapshot from local authenticated Langfuse."""
import argparse,hashlib,json,sys,html,math,sqlite3
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

def numeric(value):
    return value if isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value) else None

def partition_scores(scores,trace_id,observation_id=None):
    return [s for s in scores if s.get('trace_id')==trace_id and s.get('observation_id')==observation_id]

def inbox_summary(db_path):
    if not Path(db_path).exists():return {'status':'NOT_AVAILABLE','spans':None}
    try:
        with sqlite3.connect('file:'+Path(db_path).as_posix()+'?mode=ro',uri=True) as db:
            rows=db.execute('SELECT body,export_status FROM events ORDER BY rowid DESC LIMIT 2000').fetchall()
        groups={}
        for raw,export_status in reversed(rows):
            e=json.loads(raw);key=(e['trace_id'],e['span_id'])
            row=groups.setdefault(key,{k:e.get(k) for k in ('trace_id','span_id','parent_span_id','session_id','agent_name','scope','stage','task','operation','evidence_mode')})
            row.setdefault('event_types',[]).append(e['event_type']);row['export_status']=export_status
        for row in groups.values():
            types=row.pop('event_types')
            row['state']='FAILED' if 'failed' in types else 'COMPLETED' if 'completed' in types and 'started' in types else 'INCOMPLETE'
            if row['operation'] in ('job_timeout_unknown','job_recover_unknown'):row['state']='UNKNOWN'
        return {'status':'OK','event_limit':2000,'spans':list(groups.values()),'session_support':'EVENT_ASSOCIATION_AVAILABLE','streaming_support':'NOT_SUPPORTED'}
    except Exception as exc:return {'status':'ERROR','error_class':type(exc).__name__,'spans':None}

def normalize_observation(row):
    result={k:row.get(k) for k in ('id','trace_id','project_id','parent_observation_id','start_time','end_time')}
    usage=row.get('usage_details') or {}
    if not isinstance(usage,dict):usage={}
    result['usage']={k:numeric(usage.get(k)) for k in ('input','output','cache','reasoning')}
    result['total_cost']=numeric(row.get('total_cost'))
    result['latency_seconds']=None
    try:
        def timestamp(value):return value if isinstance(value,datetime) else datetime.fromisoformat(value.replace('Z','+00:00'))
        elapsed=(timestamp(row['end_time'])-timestamp(row['start_time'])).total_seconds()
        if elapsed>=0:result['latency_seconds']=elapsed
    except (ValueError,TypeError,KeyError,AttributeError):pass
    return result

def fetch_project(client,site):
    result={'site':site,'checked_at':datetime.now(timezone.utc).isoformat(),'limit':50,'scope':'latest bounded snapshot; not all history'}
    try:
        request={'max_retries':0,'timeout_in_seconds':10}
        observations=client.api.observations.get_many(fields='core,time,usage,metrics',limit=50,request_options=request)
        scores=client.api.scores.get_many(limit=50,request_options=request)
        rows=[normalize_observation(x.model_dump()) for x in observations.data]
        clean=[]
        for score in scores.data:
            r=score.model_dump()
            clean.append({**{k:r.get(k) for k in ('id','trace_id','observation_id')},'name_hash':hashlib.sha256(str(r.get('name','')).encode()).hexdigest()[:16],'value':numeric(r.get('value'))})
        return {**result,'status':'OK','observations':rows,'scores':clean}
    except Exception as exc:
        return {**result,'status':'ERROR','error_class':type(exc).__name__,'observations':None,'scores':None}

def sync(console=False):
    import httpx
    from langfuse import Langfuse
    credentials=json.loads((ROOT/'infra/langfuse/.local/credentials.json').read_text(encoding='utf-8'))
    projects=[]
    for site in ('writing','data'):
        keys=credentials['projects'][site]
        with httpx.Client(timeout=10,trust_env=False,follow_redirects=False) as transport:
            client=Langfuse(public_key=keys['public_key'],secret_key=keys['secret_key'],base_url='http://127.0.0.1:3300',httpx_client=transport,tracing_enabled=False)
            try:projects.append(fetch_project(client,site))
            finally:
                try:client.shutdown()
                except Exception:pass
    report={'schema_version':'langfuse-console-v1','generated_at':datetime.now(timezone.utc).isoformat(),'projects':projects,'model_calls':0,'authentication_disabled':False,'writing_inbox':inbox_summary(ROOT/'instances/writing/monitoring-events.db')}
    version_report=ROOT/'reports/langfuse-versions-sync-20261125.json'
    pointer=ROOT/'reports/langfuse-versions-latest.json'
    if pointer.exists():version_report=Path(json.loads(pointer.read_text(encoding='utf-8'))['immutable_report'])
    if version_report.exists():report['version_sync']=json.loads(version_report.read_text(encoding='utf-8'))
    encoded=json.dumps(report,ensure_ascii=False,indent=2,default=str)
    lines=['# Langfuse 运行看板','',f'刷新时间：{report["generated_at"]}。这是文件快照，不是实时页面。','', '保持 Langfuse 认证；此看板无需登录，不包含凭据或正文。未知用 null，不把失败写成零。','']
    for p in projects:
        lines.append(f'- {p["site"]}：{p["status"]}；观测条数：{len(p["observations"]) if p["observations"] is not None else "未知"}；评分条数：{len(p["scores"]) if p["scores"] is not None else "未知"}（最多各50条）。')
    lines+=['','[执行树与指标看板](Langfuse运行看板.html)','[脱敏明细](Langfuse运行数据.json)','','刷新：在评测中台运行 `work/optional-evaluators-venv/Scripts/python.exe scripts/sync_langfuse_console.py --console`。']
    page=['<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>Langfuse运行看板</title><style>body{font:16px system-ui;margin:32px;background:#f4f6f9;color:#172438}table{border-collapse:collapse;width:100%;background:white}td,th{padding:10px;border:1px solid #ddd;text-align:left}code{word-break:break-all}details{margin:12px 0;background:white;padding:14px}h1{font-size:26px}</style><h1>评测运行看板</h1>',f'<p>刷新：{report["generated_at"]} · 文件快照 · 每站最多50观测/50评分 · 未知显示null · 保持服务认证</p>']
    escape=lambda value:html.escape(str(value))
    from scripts.bilibili_receipt_view import load_view,render
    bilibili=load_view(ROOT)
    if bilibili['status']=='SNAPSHOT':page.append(render(bilibili))
    pilot_pointer=ROOT/'reports/quality-pilot-live-latest.json'
    if pilot_pointer.exists():
        pilot=json.loads(Path(json.loads(pilot_pointer.read_text(encoding='utf-8'))['report']).read_text(encoding='utf-8'))
        page.append(f'<h2>真实质量试点</h2><p>实际提供方调用：{escape(pilot["actual_provider_calls"])}；准备步骤成功，后续请求被输入保护规则拦截，完整答辩阶段未完成；语义质量NEEDS_REVIEW。扩展请求0次，审批阻断未发送。峰值费用估算¥{escape(pilot["peak_estimate_cny"])}（非账单实扣）。推理tokens已含在输出中，不重复计费。</p>')
    if version_report.exists():
        version=json.loads(version_report.read_text(encoding='utf-8'))
        report['version_sync']=version
        page.append(f'<h2>评测版本副本</h2><p>来源：本机同步回执（非实时健康）。{escape(version["roles"])}角色 / {escape(version["item_count"])}任务；验证：{escape(version["verified"])}。仅评测rubric，不是业务提示词托管；空参考答案待复核。</p><p>数据集：{escape(version["dataset_name"])}<br>提示词：{escape(version["prompt_name"])}<br>重复新增：{escape(version["repeat"])}</p>')
    page.append('<h2>写作实际事件接收状态</h2><p>会话ID仅用于关联；流式事件未支持。INCOMPLETE和UNKNOWN不能当作成功。最多读取最近2000事件。</p><table><tr><th>角色 / 阶段 / 会话</th><th>操作</th><th>状态 / 导出</th><th>证据类型</th></tr>')
    for row in report['writing_inbox']['spans'] or []:
        page.append(f'<tr><td>{escape(row["agent_name"])} / {escape(row["stage"])} / {escape(row["session_id"] or "未关联")}</td><td>{escape(row["operation"])}</td><td>{escape(row["state"])} / {escape(row["export_status"])}</td><td>{escape(row["evidence_mode"])}</td></tr>')
    page.append('</table>')
    for p in projects:
        page.append(f'<h2>{p["site"]} · {p["status"]}</h2>')
        groups={}
        for row in p['observations'] or []:groups.setdefault(row['trace_id'],[]).append(row)
        for trace,rows in groups.items():
            trace_scores=partition_scores(p['scores'] or [],trace)
            page.append(f'<details><summary>追踪 {escape(trace)} · {len(rows)} 个观测</summary><p>追踪级评分（仅此处展示）：{escape(trace_scores)}</p><table><tr><th>节点 / 父节点</th><th>耗时（秒）</th><th>用量</th><th>费用</th><th>节点评分</th></tr>')
            for row in rows:
                scores=partition_scores(p['scores'] or [],trace,row['id'])
                page.append(f'<tr><td><code>{escape(row["id"])}</code><br>父：{escape(row["parent_observation_id"])}</td><td>{escape(row["latency_seconds"])}</td><td>{escape(row["usage"])}</td><td>{escape(row["total_cost"])}</td><td>{escape(scores)}</td></tr>')
            page.append('</table></details>')
    page.append('<p>空列表仅代表本次有限查询。合成诊断评分不代表真实模型质量；未自动刷新。</p></html>')
    rendered='\n'.join(page)
    (ROOT/'reports/Langfuse运行看板.html').write_text(rendered,encoding='utf-8')
    (ROOT/'reports/Langfuse运行数据.json').write_text(encoded,encoding='utf-8')
    (ROOT/'reports/Langfuse运行看板.md').write_text('\n'.join(lines),encoding='utf-8')
    if console:
        directory=Path('E:/Codex/总控台/manual')
        (directory/'Langfuse运行数据.json').write_text(encoded,encoding='utf-8')
        manual=directory/'Langfuse运行看板.md'
        previous=manual.read_text(encoding='utf-8') if manual.exists() else ''
        marker='## 写作质量试点与优化建议'
        preserved='\n\n'+marker+previous.split(marker,1)[1] if marker in previous else ''
        manual.write_text('\n'.join(lines)+preserved,encoding='utf-8')
        (directory/'Langfuse运行看板.html').write_text(rendered,encoding='utf-8')
        navigation=directory/'项目决策.md'
        old=navigation.read_text(encoding='utf-8')
        link='[Langfuse运行看板](Langfuse运行看板.md)'
        if link not in old:navigation.write_text(old+'\n- '+link+'\n',encoding='utf-8')
    print(json.dumps({'sites':[{ 'site':p['site'],'status':p['status']} for p in projects],'console_updated':console}))

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--console',action='store_true')
    sync(parser.parse_args().console)
