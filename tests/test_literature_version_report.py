import hashlib,json
import pytest
from scripts.summarize_literature_versions import verify_corpus,make_report

def test_snapshot_tamper_and_missing_metrics(tmp_path):
    p=tmp_path/'corpus.json'
    data={'documents':[{'id':'d','text':'真实片段','text_sha256':hashlib.sha256('真实片段'.encode()).hexdigest()}]}
    p.write_text(json.dumps(data),encoding='utf-8')
    assert verify_corpus(p)['verified_text_hashes']==1
    report=make_report(p,{})
    assert report['unmeasured']['token_cost']['new'] is None
    data['documents'][0]['text']='改动'
    p.write_text(json.dumps(data),encoding='utf-8')
    with pytest.raises(ValueError,match='hash mismatch'):verify_corpus(p)
