"""Offline Chinese business-artifact review; no provider access or release approval."""
import argparse
import hashlib
import json
import re
from pathlib import Path

STAGES=('topic','references','proposal','draft','revise','integrity','defense')

def assess(project, events):
    outputs=project.get('outputs') or {}
    stages=[]
    for name in STAGES:
        completed=any(e.get('type')=='stage_completed' and e.get('stage')==name for e in events)
        stages.append({'stage':name,'execution':'已完成记录' if completed else '缺少完成记录',
                       'artifact':'存在' if outputs.get(name) else '缺失'})
    draft=outputs.get('draft') or {}
    sections=draft.get('sections')
    valid=isinstance(sections,list) and bool(sections) and all(isinstance(s,dict) and isinstance(s.get('body'),str) for s in sections)
    gate=(draft.get('writingProcess') or {}).get('qualityGate')
    evidence={str(e.get('number')):e for e in project.get('evidence',[]) if isinstance(e,dict)}
    refs=[]
    if valid:
        for s in sections:
            for number in re.findall(r'\[(\d+)\]',s['body']):
                source=evidence.get(number)
                refs.append({'reference':number,'locatable':bool(source and source.get('text') and not source.get('stale') and source.get('level')!='metadata' and source.get('kind') not in ('requirements','plan'))})
    return {'stages':stages,'draft_sections':len(sections) if valid else None,
            'draft_nonwhitespace_characters':sum(len(re.sub(r'\s','',s['body'])) for s in sections) if valid else None,
            'citation_occurrences':len(refs) if valid else None,
            'unlocatable_citations':sum(not r['locatable'] for r in refs) if valid else None,
            'business_quality_gate':{'status':gate.get('status'),'blocker_count':len(gate.get('blockers',[]))} if isinstance(gate,dict) else None,
            'revision_versions':len(project['versions']) if isinstance(project.get('versions'),list) else None,
            'semantic_quality':'NEEDS_REVIEW','release_approval':False,
            'limits':['引用编号可定位不代表原文支持论断。','字数为非空白字符数，不等于业务分词单位。','退修版本数不代表退修有效；阶段完成记录不代表质量通过。']}

def render(result):
    lines=['# 配对写作产物质量复核','', '仅离线核对产物，语义质量待人工复核；不批准发布。','']
    for arm,data in result['arms'].items():
        lines.extend([f'## {arm}','', '| 阶段 | 执行记录 | 产物 |','|---|---|---|'])
        lines.extend(f"| {r['stage']} | {r['execution']} | {r['artifact']} |" for r in data['stages'])
        for key,label in [('draft_sections','正文节数'),('draft_nonwhitespace_characters','非空白字符'),('unlocatable_citations','不可定位引用次数'),('revision_versions','已存退修版本数')]:
            lines.append(f"\n{label}：{data[key] if data[key] is not None else '缺失，待核验'}")
        lines.append('\n业务质量门禁：'+json.dumps(data['business_quality_gate'],ensure_ascii=False))
        lines.extend('\n'+x for x in data['limits'])
    return '\n'.join(lines)+'\n'

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--folder',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();root=Path(__file__).resolve().parents[1]
    if not args.folder.resolve().is_relative_to(root) or not args.output.resolve().is_relative_to(root):raise ValueError('project paths only')
    result={'arms':{}}
    for arm in ('R7','R10'):
        folder=args.folder/arm;project=folder/'project.json';events=folder/'events.jsonl'
        data=assess(json.loads(project.read_bytes()) if project.exists() else {},[json.loads(x) for x in events.read_bytes().splitlines() if x] if events.exists() else [])
        data['project_sha256']=hashlib.sha256(project.read_bytes()).hexdigest() if project.exists() else None
        result['arms'][arm]=data
    with args.output.open('x',encoding='utf8') as file:file.write(render(result))

if __name__=='__main__':main()
