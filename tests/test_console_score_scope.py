from scripts.sync_langfuse_console import partition_scores


def test_trace_score_not_duplicated_into_nodes_or_other_trace():
    scores=[{'trace_id':'t','observation_id':None,'value':1},
            {'trace_id':'t','observation_id':'a','value':2},
            {'trace_id':'other','observation_id':'a','value':3}]
    assert [s['value'] for s in partition_scores(scores,'t')]==[1]
    assert [s['value'] for s in partition_scores(scores,'t','a')]==[2]
    assert partition_scores(scores,'t','b')==[]
