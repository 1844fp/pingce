import pytest
from integrations.observability.evaluators import status
from scripts.verify_ragas_native import verify


def test_native_ragas_id_recall_no_network():
    if status()['ragas']['status']=='NOT_INSTALLED':pytest.skip('Ragas isolated environment required')
    report=verify()
    assert report['passed'],report
    assert [c['result']['score'] for c in report['cases']]==[1.0,0.5,0.0,None]
