from scripts.verify_writing_fullflow import verify


def test_stage_matrix_cannot_claim_full_generated_workflow():
    report=verify()
    assert {x['stage'] for x in report['matrix']}==set(report['required_stages'])
    assert report['fullflow_complete'] is False
    assert report['gate']!='PASS'
    assert report['model_calls']==0
    assert report['source_manifest']
    assert report['issues']
    assert all(not x['quality_validated'] for x in report['matrix'])
    simulation=report['simulation']
    assert all(x['status']=='SIMULATED_COMPLETED' for x in simulation['stages'])
    assert [x['final_version'] for x in simulation['stages'] if x['stage'] in ('proposal','draft')]==['V3','V3']
    assert simulation['fullflow_simulation_complete']
    assert all(x['zip_structure_valid'] for x in simulation['exports'])
    assert simulation['external_model_calls']==0
