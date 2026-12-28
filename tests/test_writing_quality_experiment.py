from integrations.yanxu.writing_quality_experiment import run_experiment


def test_real_modules_controlled_repair_and_regressions():
    report=run_experiment()
    variants={v['id']:v for v in report['variants']}
    assert not variants['original']['accepted']
    assert variants['controlled_repair']['accepted']
    assert variants['controlled_repair']['comparison']['transition']=='IMPROVED'
    assert variants['original']['comparison']['transition']=='UNCHANGED'
    assert not variants['number_regression']['accepted']
    assert not variants['citation_regression']['accepted']
    assert variants['citation_regression']['comparison']['transition']=='REGRESSED'
    assert report['location_preserved']
    assert report['model_calls']==0
    assert report['material_origin']=='synthetic'
    assert report['semantic_quality']=='NEEDS_REVIEW'
    assert report['source_manifest'] and report['material_hash']
