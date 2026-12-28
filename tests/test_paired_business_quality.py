from scripts.report_paired_business_quality import assess,render

def test_missing_is_not_zero_or_pass():
    result=assess({},[])
    assert result['draft_sections'] is None
    assert result['unlocatable_citations'] is None
    assert result['business_quality_gate'] is None
    assert result['release_approval'] is False
    assert all(r['artifact']=='缺失' for r in result['stages'])

def test_gate_blockers_and_invalid_citations_remain_visible():
    result=assess({'outputs':{'draft':{'sections':[{'body':'甲[1]乙[2]丙[3]'}],'writingProcess':{'qualityGate':{'status':'blocked','blockers':['x']}}}},'evidence':[{'number':1,'text':'原文','level':'fulltext'},{'number':2,'text':'题录','level':'metadata'}],'versions':[{}]},[{'type':'stage_completed','stage':'draft'}])
    assert result['draft_sections']==1
    assert result['unlocatable_citations']==2
    assert result['business_quality_gate']=={'status':'blocked','blocker_count':1}
    assert result['semantic_quality']=='NEEDS_REVIEW'
    assert '甲' not in render({'arms':{'R7':result}})

def test_empty_draft_is_missing_even_when_stage_completed():
    result=assess({'outputs':{'draft':{'sections':[]}}},[{'type':'stage_completed','stage':'draft'}])
    assert result['draft_sections'] is None
    assert result['release_approval'] is False
