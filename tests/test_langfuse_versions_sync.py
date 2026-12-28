from scripts.sync_langfuse_versions import payload,digest,sync
from types import SimpleNamespace
import pytest

def test_safe_catalog_payload_and_deterministic_hash():
    items,prompt=payload()
    assert len(items)==17 and len({x['agent_id'] for x in items})==10
    assert all(x['quality_status']=='NEEDS_REVIEW' for x in items)
    assert digest(items)==digest(payload()[0])
    assert '评测提示词' in prompt

def test_conflicting_dataset_fails_before_writes():
    class Fake:
        def get_dataset(self,name):return SimpleNamespace(metadata={'content_sha256':'bad'},items=[])
    with pytest.raises(ValueError,match='hash conflict'):sync(Fake())

@pytest.mark.parametrize('mode',['extra','missing','input','expected','prompt','version','network'])
def test_remote_negative_controls(mode):
    items,prompt=payload();name='evaluation-rubric-'+digest(items)
    rows=[SimpleNamespace(id=digest({'dataset':name,'input':i}),input=i,expected_output=None) for i in items]
    if mode=='extra':rows.append(SimpleNamespace(id='extra',input={},expected_output=None))
    if mode=='missing':rows.pop()
    if mode=='input':rows[0].input={'tampered':True}
    if mode=='expected':rows[0].expected_output='forbidden'
    class Fake:
        def get_dataset(self,name):
            if mode=='network':raise ConnectionError('offline')
            return SimpleNamespace(metadata={'content_sha256':digest(items)},items=rows)
        def get_prompt(self,*args,**kwargs):return SimpleNamespace(prompt='changed' if mode=='prompt' else prompt,version=2 if mode=='version' else 1)
    with pytest.raises((ValueError,ConnectionError)):sync(Fake())
