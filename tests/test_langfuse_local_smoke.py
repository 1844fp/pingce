from scripts import smoke_langfuse_local as module


def test_default_never_connects(monkeypatch):
    monkeypatch.setattr(module, 'config_status', lambda: {'status': 'READY_UNVERIFIED'})
    monkeypatch.setattr(module, '_configuration', lambda: ('writing', {'BASE_URL': 'http://127.0.0.1:3000'}))
    assert module.smoke()['status'] == 'NOT_EXECUTED'


def test_remote_refused_even_execute(monkeypatch):
    monkeypatch.setattr(module, 'config_status', lambda: {'status': 'READY_UNVERIFIED'})
    monkeypatch.setattr(module, '_configuration', lambda: ('writing', {'BASE_URL': 'https://example.com'}))
    assert module.smoke(True)['status'] == 'BLOCKED_NON_LOOPBACK_OR_MISSING_URL'
