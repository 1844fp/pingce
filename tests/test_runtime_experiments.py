from scripts.run_writing_runtime_experiments import run_experiments,save_report
import hashlib
import json

def test_real_experiments_archive_with_integrity():
    report=run_experiments()
    assert report['gate']=='NEEDS_REVIEW',report
    assert all(r['status']=='COMPLETED' for r in report['experiments'].values())
    assert report['model_calls']==0
    path=save_report(report)
    assert json.loads(path.read_text(encoding='utf-8'))==report
    assert path.with_suffix('.sha256').read_text()==hashlib.sha256(path.read_bytes()).hexdigest()
    assert save_report(report)!=path
