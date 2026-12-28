from fastapi.testclient import TestClient
from apps.api.main import app,save_resource


def test_immutable_review_overlay_with_conflicts_and_partial_coverage():
    client=TestClient(app)
    rows=[dict(chapter_key='a'*32,part=i,round='V1') for i in range(1,5)]
    grid=save_resource('paper-grid','test',dict(coordinates=rows,evidence_mode='synthetic'),'default')
    route='/api/v1/writing-metrics/chapter-grids/'+grid['id']+'/reviews'
    for row,decision in zip(rows,['passed','partial','failed']):
        payload=dict(row,decision=decision,artifact_sha256='1'*64,evidence_sha256='2'*64)
        first=client.post(route,json=payload)
        assert first.status_code==201, first.text
        assert client.post(route,json=payload).json()==first.json()
        assert client.post(route,json=dict(payload,evidence_sha256='f'*64)).status_code==409
    assert client.post(route,json=dict(payload,part=5)).status_code==422
    assert client.post(route,json=dict(payload,artifact_sha256='x')).status_code==422
    result=client.get(route).json()
    assert [result[k] for k in ('declared_passed','partial','failed','unreviewed')]==[1,1,1,1]
    assert result['release_approved'] is False and result['independently_verified'] is False
    assert client.get(route.removesuffix('/reviews')).json()['body']==grid['body']
    assert client.get(route,headers={'X-Project':'other'}).status_code==404
