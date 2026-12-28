"""Immutable caller-declared review per coordinate in a collected grid."""
from collections import Counter
import hashlib
import json
from typing import Annotated, Literal
from pydantic import Field
from apps.api.paper_metrics import Contract

Digest = Annotated[str, Field(pattern='^[a-f0-9]{64}$')]


class ChapterReview(Contract):
    chapter_key: Annotated[str,Field(pattern='^[a-f0-9]{32}$')]
    part: Annotated[int,Field(ge=1,strict=True)]
    round: Literal['V1','R1','V2','R2','V3']
    decision: Literal['passed','partial','failed']
    artifact_sha256: Digest
    evidence_sha256: Digest


def coordinate(row):
    return row['chapter_key'],row['part'],row['round']


def review_id(project,grid_id,row):
    data=json.dumps([project,grid_id,*coordinate(row)],separators=(',',':')).encode()
    return hashlib.sha256(data).hexdigest()


def review_summary(grid,reviews):
    counts=Counter(review['decision'] for review in reviews)
    return {'planned':len(grid['coordinates']),'declared_passed':counts['passed'],
            'partial':counts['partial'],'failed':counts['failed'],
            'unreviewed':len(grid['coordinates'])-len(reviews),
            'reviews':reviews,'independently_verified':False,'release_approved':False}
