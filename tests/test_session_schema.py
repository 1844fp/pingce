import pytest
from apps.api.writing_event_receiver import Event

def test_session_compatibility_and_restriction():
    e=dict(schema_version=1,site='writing',event_type='started',span_kind='tool',operation='job_execute',source_revision='rev',evidence_mode='controlled_offline',occurred_at='2026-11-25T00:00:00Z',sequence=1,event_id='1'*32,run_id='2'*32,trace_id='2'*32,span_id='3'*32)
    assert Event.model_validate(e).session_id is None
    assert Event.model_validate({**e,'session_id':'4'*32}).session_id=='4'*32
    with pytest.raises(ValueError):Event.model_validate({**e,'session_id':'private-title'})
