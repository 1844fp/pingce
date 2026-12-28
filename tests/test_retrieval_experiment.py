from integrations.yanxu.retrieval_experiment import run_experiment


def test_real_retrieval_and_fixed_references():
    result=run_experiment()
    assert len(result['raw_hits'])==3
    assert result['raw_hits'][2]['versions']=={'baseline':[],'candidate':[]}
    assert result['source_manifest']['agentic-rag.mjs']
    corpus={d['id']:d for d in result['input']['corpus']}
    for row in result['raw_hits']:
        for hits in row['versions'].values():
            for hit in hits:
                assert hit['quote']==corpus[hit['sourceId']]['text'][hit['start']:hit['end']]
                assert hit['score']>0
    for report in result['reports'].values():
        metrics=report['strata']['real_retrieval_synthetic_corpus']['metrics']
        assert metrics['recall_at_k']['status']=='MEASURED'
        assert metrics['ndcg_at_k']['status']=='MEASURED'
    assert not result['real_quality_validated']
