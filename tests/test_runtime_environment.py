from types import SimpleNamespace
import pytest
import run

def test_default_selection_and_missing_environment(monkeypatch):
    monkeypatch.setattr(run.subprocess,'run',lambda *a,**k:SimpleNamespace(returncode=0))
    assert run.select_python()==str(run.Path(run.sys.executable).resolve())
    with pytest.raises(ValueError,match='does not exist'):run.select_python('missing-python.exe')

def test_dependencies_fail_closed(monkeypatch):
    monkeypatch.setattr(run.subprocess,'run',lambda *a,**k:SimpleNamespace(returncode=1))
    with pytest.raises(ValueError,match='API dependencies'):run.select_python()
