import pytest
from integrations.data_platform.adapter import execute,get_manifest


def run(operation,mode='correct'):
    return execute({'input':{'operation':operation}}, {'target':{'adapter':'data-platform-local','mode':mode,'manifest':get_manifest()},'timeout_seconds':15})


@pytest.mark.parametrize('operation,amount',[('revenue','100.00'),('operating_profit','60.00'),('currency_isolation','7.00'),('zero_revenue','0.00')])
def test_actual_finance_aggregation(operation,amount):
    response=run(operation)
    assert response['output']['rows'][0]['amount']==amount
    assert response['output']['read_only_query'] and response['output']['synthetic']
    assert response['usage']['modelCalls']==0
    assert response['output']['business_rows'][0]['batch_ids']==['synthetic-batch-v1']


def test_empty_and_zero_denominator():
    assert run('empty_period')['output']['rows']==[]
    assert run('zero_revenue')['output']['business_rows'][0]['gross_margin'] is None


def test_drift_unknown_input_and_explicit_regression():
    manifest=get_manifest();manifest['version']='changed'
    with pytest.raises(ValueError,match='drift'):
        execute({'input':{'operation':'revenue'}},{'target':{'adapter':'data-platform-local','mode':'correct','manifest':manifest}})
    with pytest.raises(ValueError,match='fixed'):
        execute({'input':{'operation':'sql','sql':'DELETE FROM x'}},{'target':{'adapter':'data-platform-local','mode':'correct'}})
    assert run('revenue','regression')['output']['regression_injected'] is True


def test_environment_dependency_preferred_and_all_python_sources_frozen(monkeypatch,tmp_path):
    from types import SimpleNamespace
    from integrations.data_platform import adapter
    package=tmp_path/'sqlalchemy';package.mkdir()
    entry=package/'__init__.py';entry.write_text('__version__="2.1.8"\n',encoding='utf-8')
    module=package/'engine.py';module.write_text('VALUE=1\n',encoding='utf-8')
    monkeypatch.setattr(adapter.importlib.util,'find_spec',lambda name:SimpleNamespace(origin=str(entry)))
    before=adapter.get_manifest()
    assert before['dependencies']['sqlalchemy']=='2.1.8'
    assert 'dependency/sqlalchemy/engine.py' in before['files']
    module.write_text('VALUE=2\n',encoding='utf-8')
    assert adapter.get_manifest()!=before
