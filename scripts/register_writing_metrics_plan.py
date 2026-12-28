"""Register the user-requested metric plan without inventing measured values."""
import importlib.util
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
CONSOLE=Path('E:/Codex/总控台')
PLAN=ROOT/'docs/writing-metrics-plan-20261119.md'
NAMES=['任务完成率','工具调用准确率','Recall@K','MRR / NDCG','回答准确率','P95延迟','单任务Token成本','用户采纳率','人工耗时节省率','异常率']

def main():
    if not PLAN.is_file():raise RuntimeError('Plan must exist before registration')
    metrics=ROOT/'docs/writing-metrics-status-20261119.json'
    metrics.write_text(json.dumps({'schema':'writing-metrics-status-v1','date':'2026-11-19',
        'source':'用户提供的10项指标图片','plan':str(PLAN),
        'metrics':[{'id':i+1,'name':name,'value':None,'sample_count':None,'status':'待采集与验证'} for i,name in enumerate(NAMES)],
        'model_calls':0,'note':'方案登记不代表指标已实现或达标'},ensure_ascii=False,indent=2),encoding='utf-8')
    spec=importlib.util.spec_from_file_location('file_console',CONSOLE/'file_console.py')
    module=importlib.util.module_from_spec(spec)
    import sys
    sys.path.insert(0,str(CONSOLE))
    spec.loader.exec_module(module)
    title='写作平台十项指标评测方案 2026-11-19'
    state=json.loads((CONSOLE/'state/台账.json').read_text(encoding='utf-8'))
    task=next((t for t in state['tasks'] if t['title']==title),None)
    if task is None:
        task=module.command(CONSOLE,'create',{'title':title,'owner':'evaluation:evaluation-manager',
            'inputs':str(PLAN),'acceptance':'十项指标口径、证据、门禁、分工及实施步骤完整；未实测值保持null','dependencies':[]})
    if task['status']=='待执行':
        task=module.command(CONSOLE,'transition',{'id':task['id'],'version':task['version'],'status':'执行中','evidence':'依据用户图片完成指标方案整理'})
    if task['status']=='执行中':
        task=module.command(CONSOLE,'transition',{'id':task['id'],'version':task['version'],'status':'待验收',
            'evidence':'方案已提交，真实指标未采集，不声明业务验收通过','artifacts':[str(PLAN),str(metrics)]})
    summary=CONSOLE/'manual/写作平台十项评测指标-20261119.md'
    summary.write_text('# 写作平台十项指标\n\n方案：[完整方案](<'+str(PLAN)+'>)\n\n指标状态：[机器可读状态](<'+str(metrics)+'>)\n\n任务：'+task['id']+'；状态：'+task['status']+'。\n\n'+ '\n'.join('- '+n+'：待采集与验证，未填写成绩。' for n in NAMES)+'\n\n未调用真实模型。指标实现与真实验收仍待执行。\n',encoding='utf-8')
    index=CONSOLE/'manual/项目决策.md'
    link='\n\n- [2026-11-19 写作平台十项评测指标](写作平台十项评测指标-20261119.md)\n'
    content=index.read_text(encoding='utf-8') if index.exists() else '# 项目决策\n'
    if '写作平台十项评测指标-20261119.md' not in content:index.write_text(content+link,encoding='utf-8')
    module.generate(CONSOLE)
    receipt={'task':task,'console_entry':str(summary),'metrics':str(metrics)}
    (ROOT/'docs/writing-metrics-console-receipt-20261119.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'task_id':task['id'],'status':task['status'],'console_entry':str(summary)},ensure_ascii=False))

if __name__=='__main__':main()
