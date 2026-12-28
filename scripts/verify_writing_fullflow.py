"""Audit stage coverage using actual workflow entries, not fabricated completion."""
import json
from pathlib import Path
import subprocess
import sys
import uuid
import base64
import io
import zipfile
ROOT=Path(__file__).resolve().parents[1]


def verify():
    process=subprocess.run(['node',str(ROOT/'integrations/yanxu/fullflow_probe.mjs')],cwd=ROOT,
        capture_output=True,text=True,encoding='utf-8',timeout=90,check=True)
    report=json.loads(process.stdout)
    simulation=subprocess.run(['node',str(ROOT/'integrations/yanxu/fullflow_simulation.mjs')],cwd=ROOT,
        capture_output=True,text=True,encoding='utf-8',timeout=90,check=True)
    report['simulation']=json.loads(simulation.stdout)
    for artifact in report['simulation']['exports']:
        if 'base64' not in artifact:continue
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(artifact.pop('base64')))) as package:
            expected='word/document.xml' if artifact['format']=='docx' else 'ppt/presentation.xml'
            artifact['zip_structure_valid']=package.testzip() is None and expected in package.namelist() and '[Content_Types].xml' in package.namelist()
    report['existing_four_scenarios_are_fullflow']=False
    report['required_stages']=['topic','references','proposal','draft','revise','integrity','defense','export']
    report['issues']=[{'stage':r['stage'],'reason':r.get('error',{}).get('code') if r.get('error') else r['outcome']}
        for r in report['matrix'] if r['outcome']!='COMPLETED_OFFLINE']
    return report


if __name__=='__main__':
    report=verify();directory=ROOT/'reports'/('writing-fullflow-'+uuid.uuid4().hex);directory.mkdir()
    (directory/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'report':str(directory/'report.json'),'fullflow_complete':report['fullflow_complete'],'gate':report['gate'],'stages':[(x['stage'],x['outcome'],x.get('error')) for x in report['matrix']]},ensure_ascii=False))
