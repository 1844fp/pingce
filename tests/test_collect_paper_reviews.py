import csv
import json
import pytest
from scripts.collect_paper_reviews import collect, checksum, RUBRIC


def test_blank_rejected_and_pair_locked(tmp_path):
    private = tmp_path/'仅协调人'
    private.mkdir()
    entries, forms = [], []
    for reviewer in (1,2):
        folder = tmp_path/f'评审员{reviewer}'
        folder.mkdir()
        form = folder/'form.csv'
        forms.append(form)
        with form.open('w',encoding='utf-8',newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow('匿名稿号 维度 核对内容 判定 稿件段号或表行 原始依据及页表 理由与建议 严重问题'.split())
            for source in ('x','y'):
                code = f'{reviewer}{source}'
                copy = folder/f'1-{code}.txt'
                copy.write_bytes(source.encode())
                entries.append(dict(reviewer=reviewer,code=code,source_sha256=checksum(source.encode()),
                                    copy_sha256=checksum(copy.read_bytes())))
                for dim, prompt in RUBRIC:
                    writer.writerow([code,dim,prompt,'满足','P01','示例页1','合成单测','无'])
    (private/'解盲映射.json').write_text(json.dumps(entries),encoding='utf-8')
    original = forms[1].read_bytes()
    forms[1].write_bytes(original.replace('满足'.encode(),b'',1))
    with pytest.raises(ValueError,match='判定'):
        collect(tmp_path,forms)
    assert not (private/'盲审收件.db').exists()
    forms[1].write_bytes(original.replace('满足'.encode(),'材料不足'.encode(),1))
    result = collect(tmp_path,forms)
    assert result['agreed']==result['comparable']==9 and result['insufficient']==1
    assert collect(tmp_path,forms)==result
    forms[1].write_bytes(original)
    with pytest.raises(ValueError,match='锁定'):
        collect(tmp_path,forms)
    models = collect(tmp_path,forms,model_review=True)
    assert models['human_reviews'] == 0 and models['agreed'] == 10
    assert models['evidence_mode'] == 'dual_model_blind_review'
    assert not models['release_approved']
    with pytest.raises(ValueError,match='锁定'):
        collect(tmp_path,forms)
