"""Render a synthetic DataHub export with local Word and check actual PDF pages."""
import base64
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from integrations.data_platform.http_adapter import BUSINESS, execute, get_manifest


def main():
    fallback = BUSINESS / 'work/ci-clean-runtime'
    sys.path.append(str(fallback))
    from pypdf import PdfReader

    powershell = shutil.which('powershell.exe')
    if not powershell:
        raise RuntimeError('Windows PowerShell with Microsoft Word is required')
    manifest = get_manifest()
    capture = execute({'input':{'operation':'word_layout_capture'}},
                      {'target':{'manifest':manifest},'timeout_seconds':25})
    output = capture['output']
    reports = ROOT / 'instances/data/reports'
    reports.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix='word-pagination-',dir=reports))
    source, rendered = folder/'finance.docx', folder/'word-rendered.pdf'
    source.write_bytes(base64.b64decode(output['docx'],validate=True))
    run = subprocess.run([powershell,'-NoProfile','-NonInteractive','-STA','-File',
                          str(ROOT/'scripts/render_word_pagination.ps1'),
                          '-InputFile',str(source),'-OutputFile',str(rendered)],
                         capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=60)
    if run.returncode:
        raise RuntimeError(run.stderr.strip() or 'Word rendering process failed')
    engine = json.loads(run.stdout)
    pages = [''.join((page.extract_text() or '').split()) for page in PdfReader(rendered).pages]
    matches = []
    for index,(period,batch) in enumerate(sorted(output['batches'].items())):
        amount = f'{101+index}.01'
        locations = [number for number,page in enumerate(pages,1)
                     if period+'·CNY' in page and '收入：'+amount in page and batch in page]
        matches.append({'period':period,'revenue':amount,'batch_id':batch,'pages':locations})
    passed = len(pages)==engine['pages'] and len(pages)>1 and all(len(row['pages'])==1 for row in matches)
    result = {'passed':passed,'renderer':{'name':'Microsoft Word',**engine},'pdf_pages':len(pages),
              'matched_periods':sum(len(row['pages'])==1 for row in matches),'matches':matches,
              'docx_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),
              'pdf_sha256':hashlib.sha256(rendered.read_bytes()).hexdigest(),
              'snapshot_sha256':capture['trace'][0]['snapshot_sha256'],
              'source_manifest':manifest}
    (folder/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'folder':str(folder),'passed':passed,'pages':len(pages),
                      'matched_periods':result['matched_periods']},ensure_ascii=False))
    return 0 if passed else 1


if __name__=='__main__':
    raise SystemExit(main())
