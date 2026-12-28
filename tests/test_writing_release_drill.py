import pytest

from scripts.rehearse_writing_release import activate, rehearse, sha


def test_drill_rejects_release_and_restores_separate_canary(tmp_path):
    work = tmp_path / 'drill'
    report = rehearse(work)
    assert report['gate']['gate'] == 'FAIL'
    assert 'real_evidence_required' in report['gate']['failures']
    assert report['restored_baseline']
    assert (work / 'release-lane.txt').read_bytes() == (work / 'baseline/release.txt').read_bytes()
    assert (work / 'recovery-lane.txt').read_bytes() == (work / 'baseline/release.txt').read_bytes()
    assert report['recovery_lane'][0]['sha256'] == sha(work / 'candidate/release.txt')


def test_wrong_version_blocks_switch(tmp_path):
    before, after = tmp_path / 'active', tmp_path / 'candidate'
    before.write_bytes(b'old')
    after.write_bytes(b'new')
    with pytest.raises(ValueError, match='version_binding'):
        activate(before, after, 'different digest', sha(before))
    assert before.read_bytes() == b'old'
