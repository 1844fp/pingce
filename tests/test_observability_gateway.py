from integrations.observability.gateway import normalize_response


def test_missing_evidence_stays_unknown_and_no_content():
    row=normalize_response({'choices':[{'message':{'content':'private'}}]})
    assert all(v is None for v in row['usage'].values())
    assert row['agent_name'] is None and 'private' not in str(row)


def test_nested_tokens_not_double_counted_and_decimal_cost():
    row=normalize_response({'usage':{'prompt_tokens':100,'completion_tokens':50,'prompt_tokens_details':{'cached_tokens':80},'completion_tokens_details':{'reasoning_tokens':20}}},
        {'trace_id':'t'}, {'x-litellm-response-cost':'0.000000000000000123'})
    assert row['usage']['total_tokens']==150
    assert row['usage']['cache_tokens']==80
    assert row['usage']['cost']=='1.23E-16'


def test_bad_counts_and_cost_unknown():
    row=normalize_response({'usage':{'input_tokens':True,'output_tokens':2,'output_tokens_details':{'reasoning_tokens':8}}},headers={'x-litellm-response-cost':'NaN'})
    assert row['usage']['input_tokens'] is None
    assert row['usage']['reasoning_tokens'] is None
    assert row['usage']['cost'] is None
