import json
import subprocess
import pytest
from scripts import writing_change_ci as ci


@pytest.mark.parametrize('paths',[[],['unclassified.cfg'],['../src/runtime.mjs'],['/src/core.mjs']])
def test_unknown_path_fails_closed(paths):
    with pytest.raises(ValueError):
        ci.select(paths)


def test_change_selection_preserves_union():
    selection=ci.select(['src/knowledge-search.mjs','web/home.js'])
    assert set(selection)==ci.COMMON|ci.SUITES['retrieval']|ci.SUITES['workflow']|ci.SUITES['telemetry']|ci.SUITES['interface']


def test_real_git_range_and_unknown_file_block_before_running(tmp_path,monkeypatch):
    site=tmp_path/'site'
    site.mkdir()
    def git(*args):
        return subprocess.check_output(['git','-C',str(site),*args]).decode().strip()
    git('init','-q')
    git('config','user.name','Local CI Fixture')
    git('config','user.email','fixture@example.invalid')
    git('commit','--allow-empty','-qm','base')
    base=git('rev-parse','HEAD')
    (site/'new-layout.cfg').write_text('fixture')
    git('add','new-layout.cfg')
    git('commit','-qm','change')
    head=git('rev-parse','HEAD')
    monkeypatch.setattr(ci,'SITE',site)
    report=tmp_path/'receipt.json'
    result=ci.run(base,head,report)
    assert result==json.loads(report.read_bytes())
    assert result['reason']=='unclassified_changed_path:new-layout.cfg'
    assert result['deployment_authorized'] is False
    assert 'exit_code' not in result
    (site/'new-layout.cfg').write_text('drift')
    assert 'dirty' in ci.run(base,head,tmp_path/'dirty.json')['reason']
    git('restore','new-layout.cfg')
    marker=site/'deploy/linux/fixture.txt'
    marker.parent.mkdir(parents=True)
    marker.write_text('fixture')
    git('add','deploy/linux/fixture.txt')
    git('commit','-qm','release files changed')
    accepted=ci.run(head,git('rev-parse','HEAD'),tmp_path/'offline.json')
    assert accepted['status']=='OFFLINE_CHECKS_PASSED'
    assert accepted['exit_code']==0 and accepted['deployment_authorized'] is False
