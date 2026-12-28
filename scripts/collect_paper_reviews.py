"""Coordinator-only intake of two independently completed blind forms."""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import re
import sqlite3
from contextlib import closing

from scripts.prepare_paper_blind_review import RUBRIC


def checksum(data):
    return hashlib.sha256(data).hexdigest()


def collect(pack, forms, *, model_review=False):
    private = pack / '仅协调人'
    mapping = (private / '解盲映射.json').read_bytes()
    entries = json.loads(mapping)
    if len(entries) != 4 or len(set(e['code'] for e in entries)) != 4:
        raise ValueError('映射须含四个唯一匿名编号')
    answers = []
    originals = []
    dimensions = dict(RUBRIC)
    for reviewer, form in enumerate(forms, 1):
        docs = {e['code']: e for e in entries if e['reviewer'] == reviewer}
        if len(docs) != 2 or len({e['source_sha256'] for e in docs.values()}) != 2:
            raise ValueError('每位评审须对应两份不同稿件')
        for code, entry in docs.items():
            copies = list((pack / f'评审员{reviewer}').glob(f'*-{code}.txt'))
            if len(copies) != 1 or checksum(copies[0].read_bytes()) != entry['copy_sha256']:
                raise ValueError('匿名稿件指纹不符')
        raw = form.read_bytes()
        reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig'), newline=''))
        fields = ['匿名稿号','维度','核对内容','判定','稿件段号或表行','原始依据及页表','理由与建议','严重问题']
        if reader.fieldnames != fields:
            raise ValueError('答卷列与原模板不一致')
        scored = {}
        for row in reader:
            if None in row or any(v is None for v in row.values()):
                raise ValueError('答卷列数异常')
            code, dim = row['匿名稿号'], row['维度']
            if code not in docs or dimensions.get(dim) != row['核对内容']:
                raise ValueError('匿名稿号或评审维度不符')
            key = (docs[code]['source_sha256'], dim)
            decision = row['判定'].strip()
            if key in scored or decision not in {'满足','部分满足','不满足','材料不足'}:
                raise ValueError('重复、空白或无效判定')
            if not row['理由与建议'].strip() or row['严重问题'].strip() not in {'有','无','待核'}:
                raise ValueError('缺少理由或严重问题标记')
            if decision != '材料不足' and not re.search(r'(?:P\d+|T\d+行\d+)', row['稿件段号或表行'], re.I):
                raise ValueError('缺少可定位的段号或表行')
            if dim in {'数字与口径','证据与引用'} and decision != '材料不足' and not row['原始依据及页表'].strip():
                raise ValueError('缺少原始依据')
            scored[key] = (decision,row['严重问题'].strip())
        if len(scored) != len(docs)*len(dimensions):
            raise ValueError('答卷项目缺失')
        answers.append(scored)
        originals.append(raw)
    left,right = answers
    if left.keys() != right.keys():
        raise ValueError('两份答卷对应的原稿不一致')
    comparable = [k for k in left if '材料不足' not in (left[k][0],right[k][0])]
    agree = sum(left[k][0] == right[k][0] for k in comparable)
    pending = [dict(source_sha256=k[0],dimension=k[1],first=list(left[k]),second=list(right[k]))
               for k in sorted(left) if k not in comparable or left[k]!=right[k] or '无'!=left[k][1]]
    result = dict(items=len(left),comparable=len(comparable),agreed=agree,
                  agreement=agree/len(comparable) if comparable else None,
                  insufficient=len(left)-len(comparable),requires_review=pending,
                  form_sha256=list(map(checksum,originals)), release_approved=False)
    if model_review:
        result.update(evidence_mode='dual_model_blind_review', human_reviews=0)
    database = '模型盲审收件.db' if model_review else '盲审收件.db'
    with closing(sqlite3.connect(private/database)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE IF NOT EXISTS intake(pack TEXT PRIMARY KEY, first BLOB, second BLOB, result TEXT)')
        key = checksum(mapping)
        prior = db.execute('SELECT first,second,result FROM intake WHERE pack=?',(key,)).fetchone()
        if prior:
            if list(prior[:2]) != originals:
                raise ValueError('原始答卷已锁定，请保留改卷另行复核')
            return json.loads(prior[2])
        db.execute('INSERT INTO intake VALUES(?,?,?,?)',(key,*originals,json.dumps(result,ensure_ascii=False)))
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pack',type=Path)
    parser.add_argument('forms',nargs=2,type=Path,metavar='CSV')
    parser.add_argument('--model-review',action='store_true',help='独立存入模型评审库')
    args = parser.parse_args()
    print(json.dumps(collect(args.pack,args.forms,model_review=args.model_review),ensure_ascii=False,indent=2))
