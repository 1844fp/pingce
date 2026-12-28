"""Configured offline coverage plus current evaluator execution evidence; never production claims."""
from pathlib import Path
import json
from apps.api.profiles import profile
ROOT=Path(__file__).resolve().parents[2]
SUITES=[('modules','证据审查与定点修改','yanxu-local','module-cases.v1.json'),('workflow','真实编排','yanxu-workflow','workflow-cases.v1.json'),
        ('lifecycle','零命中与恢复','yanxu-lifecycle','lifecycle-cases.v1.json'),('boundaries','选题与取消边界','yanxu-boundaries','boundaries-cases.v1.json'),
        ('knowledge','图谱来源边界','yanxu-knowledge','knowledge-cases.v1.json'),('browser','网页操作旅程','yanxu-browser','browser-cases.v1.json'),
        ('data','财务规则与数据质量v2','data-platform-local','cases.v2.json'),
        ('data-http','隔离双组织原生 HTTP','datahub-http','cases.http-v1.json'),
        ('data-workbench','部门问数、主题导入与账期','datahub-http','cases.workbench-v1.json'),
        ('data-warehouse','工作台审批与临时 PostgreSQL 发布','datahub-http','cases.warehouse-v1.json'),
        ('data-quality','财务、采购、风控与报告','datahub-http','cases.quality-v1.json'),
        ('data-evidence','公开年报、混合检索与多页报告','datahub-http','cases.evidence-v1.json'),
        ('data-orchestration','Agent、MCP 与运行恢复','datahub-http','cases.orchestration-v1.json'),
        ('data-followup','预算、专项回测与进程恢复','datahub-http','cases.followup-v1.json'),
        ('data-supervision','本机简报监督运行','datahub-http','cases.supervision-v1.json')]


def inspect(project):
    from apps.api.main import runs,evaluator_hash,Dataset,Target,target_body,writing_template
    records=runs(project);current_hash=evaluator_hash();items=[]
    for suite,label,adapter,filename in SUITES + [('agents','逐 Agent 合成诊断','yanxu-agent-offline',None),('observed-workflow','真实编排依赖观测','yanxu-workflow',None)]:
        is_data=suite=='data' or suite.startswith('data-')
        if profile()!='hub' and is_data!=(profile()=='data'):continue
        try:
            if filename is None:
                template=writing_template(suite)
            else:
                path=ROOT/'benchmarks'/('data_platform' if is_data else 'yanxu')/filename
                template=json.loads(path.read_text(encoding='utf-8'))
            wanted=Dataset.model_validate(template).model_dump()
        except Exception:
            items.append({'suite':suite,'label':label,'configured_cases':0,'configuration_status':'unavailable',
                          'source_status':'unavailable','evidence_status':'source_unavailable','source_error':'套件配置不可用',
                          'executed_cases':0,'diagnostic_verified_cases':0,'real_quality_validated':False,
                          'current_evidence':None,'historical_runs':0,'scope':'配置不可读取，未验证'})
            continue
        history=[run for run in records if run['spec']['target']['adapter']==adapter and run['spec']['target']['mode']=='correct'
                 and run['spec']['dataset'].get('snapshot')==wanted['snapshot'] and run['spec']['dataset']['cases']==wanted['cases']
                 and not run['spec']['dataset'].get('source_run_id')]
        current=[];source_status='not_checked'
        for candidate in history:
            old=candidate['spec']['target']
            try:
                rebuilt=target_body(Target.model_validate({k:v for k,v in old.items() if k in Target.model_fields}))
                source_status='available'
            except Exception:
                if source_status!='available':source_status='unavailable'
                continue
            if candidate['spec'].get('evaluator_hash')==current_hash and old.get('manifest') and old.get('manifest')==rebuilt.get('manifest'):
                current.append(candidate)
        latest=current[0] if current else None
        evidence_status='current' if latest else 'source_unavailable' if source_status=='unavailable' else 'stale' if history else 'no_execution'
        diagnostic=0
        if latest and suite=='agents':
            from apps.api.agent_diagnostics import classify
            cases={c['id']:c for c in wanted['cases']}
            diagnostic=len({r['case_id'] for r in latest.get('results',[]) if r['case_id'] in cases and classify(cases[r['case_id']],r)=='VERIFIED'})
        items.append({'suite':suite,'label':label,'configured_cases':len(template['cases']),
            'source_status':source_status,'executed_cases':len({r['case_id'] for r in latest.get('results',[])}) if latest else 0,
            'evidence_status':evidence_status,'configuration_status':'available',
            'source_error':'目标源不可读取，不能核验旧成绩' if source_status=='unavailable' else None,
            'diagnostic_verified_cases':diagnostic,'real_quality_validated':False,
            'current_evidence':None if not latest else {'run_id':latest['id'],'status':latest['status'],'gate':latest['summary']['gate'],'completed':latest['summary']['completed'],'total':latest['summary']['total']},
            'historical_runs':len(history),'scope':'隔离原生 HTTP 与合成身份/快照' if adapter=='datahub-http' else '原模块/合成依赖或快照；不证明模型或生产业务能力'})
    return {'schema_version':'evaluation-capabilities-v1','service_profile':profile(),'evaluator_hash':current_hash,'suites':items,
            'unvalidated':['真实模型生成/人工校准' if profile()!='data' else '生产身份、组织权限矩阵与生产快照',
                           '全业务工具独立审计与OTel','PostgreSQL多Worker与生产部署'],
            'limits':'配置场景数不等于业务覆盖率；仅列当前评分器摘要的执行证据，历史成绩不冒充新版验收'}
