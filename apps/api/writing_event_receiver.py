"""Loopback-only authenticated writing event inbox. Never calls a model."""
import hashlib,hmac,json,os,sqlite3
from pathlib import Path
from typing import Annotated, Literal
from datetime import datetime
from fastapi import FastAPI,HTTPException,Request
from pydantic import BaseModel,ConfigDict,Field,model_validator

ROOT=Path(__file__).resolve().parents[2]
class Usage(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    input:int|None=Field(default=None,ge=0)
    output:int|None=Field(default=None,ge=0)
    cache:int|None=Field(default=None,ge=0)
    reasoning:int|None=Field(default=None,ge=0)
    total:int|None=Field(default=None,ge=0)

Slug = Annotated[str, Field(min_length=1, max_length=80, pattern='^[a-zA-Z0-9_.-]+$')]
Stage = Literal['topic','references','proposal','draft','defense','revise','integrity']

class Admission(BaseModel):
    model_config = ConfigDict(extra='forbid')
    stage: Stage
    role: Slug
    task: Slug
    expected_artifact: Literal['stage_output']
    scope: Literal['section','stage']
    due_at: None
    budget_version: None

class Metering(BaseModel):
    model_config = ConfigDict(extra='forbid')
    source: Literal['provider_response']
    provider: Slug | None
    model: str | None = Field(max_length=96,pattern='^[a-zA-Z0-9_.-]+$')
    request_id_sha256: str | None = Field(pattern='^[a-f0-9]{64}$')

class ChapterCoordinate(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    stage: Literal['proposal','draft']
    plan_id: str = Field(pattern='^[a-f0-9]{32}$')
    chapter_key: str = Field(pattern='^[a-f0-9]{32}$')
    chapter_index: int = Field(ge=1)

Round = Literal['V1','R1','V2','R2','V3']

class ChapterPlan(ChapterCoordinate):
    parts: int = Field(ge=0)
    rounds: list[Round] = Field(min_length=1,max_length=5)

    @model_validator(mode='after')
    def known_schedule(self):
        if self.rounds not in (['V1'], ['V1','R1','V2','R2','V3']):
            raise ValueError('unexpected chapter round schedule')
        return self

class ChapterStep(ChapterCoordinate):
    part: int = Field(ge=1)
    round: Round
    activity: Literal['write','review','repair']

class Governance(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    call_sha256: str = Field(pattern='^[a-f0-9]{64}$')
    policy_version: Slug | None = None
    duration_ms: int | None = Field(default=None, ge=0)

    @model_validator(mode='after')
    def validate_optional_fields(self):
        for field in ('policy_version', 'duration_ms'):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError('governance field must be omitted or have a value')
        return self

class Event(BaseModel):
    model_config=ConfigDict(extra='forbid')
    schema_version:Literal[1]
    site:Literal['writing']
    event_type:Literal['started','completed','failed']
    span_kind:Literal['workflow','model','tool','retrieval','handoff']
    agent_name:str|None=Field(default=None,min_length=1,max_length=80,pattern='^[a-zA-Z0-9_.-]+$')
    scope:Literal['stage','unscoped','unassigned']|None=None
    task:str|None=Field(default=None,max_length=80,pattern='^[a-zA-Z0-9_.-]+$')
    stage:Literal['topic','references','proposal','draft','defense','revise','integrity']|None=None
    operation:Literal['perform_stage','call_model','workflow_tools_before','workflow_tools_after','crossref_search','assign_agent','project_context','knowledge_search_project','evidence_batch','citation_status','quality_status','data_profile','empirical_validate','artifact_status','job_submit','job_status','resume_stage','cancel_request','cancel_confirmed','job_execute','job_artifact','job_timeout_unknown','job_recover_unknown','task_admit','task_acceptance','task_stopped','writing_plan']
    source_revision:str=Field(min_length=1,max_length=128)
    evidence_mode:Literal['business','controlled_offline']
    occurred_at:datetime
    sequence:int=Field(ge=1)
    event_id:str=Field(pattern='^[0-9a-f]{32}$')
    run_id:str=Field(pattern='^[0-9a-f]{32}$')
    trace_id:str=Field(pattern='^[0-9a-f]{32}$')
    span_id:str=Field(pattern='^[0-9a-f]{32}$')
    parent_span_id:str|None=Field(default=None,pattern='^[0-9a-f]{32}$')
    session_id:str|None=Field(default=None,min_length=32,max_length=32,pattern='^[0-9a-f]{32}$')
    usage:Usage|None=None
    error_code:Literal['operation_failed']|None=None
    task_id:str|None=Field(default=None,pattern='^[a-f0-9]{32}$')
    admission:Admission|None=None
    acceptance:Literal['saved_needs_review']|None=None
    stop_reason:Literal['cancelled','disconnected','execution_failed']|None=None
    metering:Metering|None=None
    writing_plan:ChapterPlan|None=None
    writing_step:ChapterStep|None=None
    governance:Governance|None=None

    @model_validator(mode='after')
    def validate_observation(self):
        if 'governance' in self.model_fields_set and (
            self.governance is None or self.span_kind != 'model' or
            self.operation != 'call_model' or self.event_type not in ('completed','failed')
        ):
            raise ValueError('unexpected call governance')
        for operation, field in [('task_admit','admission'),('task_acceptance','acceptance'),('task_stopped','stop_reason'),('writing_plan','writing_plan')]:
            value = getattr(self, field)
            if self.operation == operation:
                if self.span_kind != 'workflow' or not self.task_id or (self.event_type == 'completed' and value is None):
                    raise ValueError('task lifecycle missing evidence')
            elif value is not None:
                raise ValueError('unexpected task detail')
        if self.metering and (self.span_kind != 'model' or self.operation != 'call_model'):
            raise ValueError('unexpected model metering')
        if self.writing_step and (not self.task_id or self.span_kind not in ('model','tool','retrieval')):
            raise ValueError('unexpected chapter observation')
        coordinate = self.writing_plan or self.writing_step
        if coordinate and self.stage and coordinate.stage != self.stage:
            raise ValueError('chapter stage conflict')
        return self

    def stored_body(self):
        # Keep historical v1 digests stable on replay, including their default fields.
        new_fields = {'task_id','admission','acceptance','stop_reason','metering','writing_plan','writing_step','governance'}
        body = self.model_dump(mode='json', exclude=new_fields-self.model_fields_set)
        if self.governance is not None:
            body['governance'] = self.governance.model_dump(mode='json', exclude_unset=True)
        return body

def create_app(db_path,token):
    app=FastAPI()
    def connect():
        con=sqlite3.connect(str(db_path),timeout=5)
        con.execute('CREATE TABLE IF NOT EXISTS events(event_id TEXT PRIMARY KEY, body TEXT NOT NULL, sha TEXT NOT NULL, export_status TEXT NOT NULL DEFAULT "PENDING")')
        con.execute("CREATE INDEX IF NOT EXISTS events_trace ON events(json_extract(body,'$.trace_id'))")
        return con
    @app.post('/v1/events')
    async def receive(request:Request):
        if not token or not hmac.compare_digest(request.headers.get('authorization',''),'Bearer '+token):raise HTTPException(401,'unauthorized')
        body=bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body)>1048576:raise HTTPException(413,'batch too large')
        try:
            payload=json.loads(body)
            if set(payload)!= {'events'} or not isinstance(payload['events'],list) or not 1<=len(payload['events'])<=512:raise ValueError()
            events=[Event.model_validate(row) for row in payload['events']]
            if any(e.occurred_at.tzinfo is None or e.run_id!=e.trace_id for e in events):raise ValueError()
        except Exception:raise HTTPException(422,'invalid event batch')
        added=duplicates=0
        with connect() as con:
            con.execute('BEGIN IMMEDIATE')
            for event in events:
                raw=json.dumps(event.stored_body(),sort_keys=True,separators=(',',':'))
                digest=hashlib.sha256(raw.encode()).hexdigest()
                old=con.execute('SELECT sha FROM events WHERE event_id=?',(event.event_id,)).fetchone()
                if old:
                    if old[0]!=digest:raise HTTPException(409,'event id conflict')
                    duplicates+=1
                else:
                    histories=con.execute("SELECT body FROM events WHERE json_extract(body,'$.trace_id')=?", (event.trace_id,)).fetchall()
                    for (historical,) in histories:
                        prior=json.loads(historical)
                        if prior['trace_id']==event.trace_id and prior.get('session_id')!=event.session_id:raise HTTPException(409,'trace session conflict')
                        if prior['trace_id']==event.trace_id and prior['span_id']==event.span_id:
                            current=event.model_dump(mode='json')
                            identity=('run_id','parent_span_id','operation','span_kind','agent_name','scope','task','stage','source_revision','evidence_mode','session_id','task_id','writing_step')
                            if any(prior.get(k)!=current.get(k) for k in identity):raise HTTPException(409,'span identity conflict')
                            old_time=datetime.fromisoformat(prior['occurred_at'].replace('Z','+00:00'))
                            if prior['event_type']=='started' and event.event_type!='started' and (event.occurred_at<old_time or event.sequence<=prior['sequence']):raise HTTPException(409,'invalid lifecycle order')
                            if event.event_type=='started' and prior['event_type']!='started' and (event.occurred_at>old_time or event.sequence>=prior['sequence']):raise HTTPException(409,'invalid lifecycle order')
                            if prior['event_type']==event.event_type or (prior['event_type'] in ('completed','failed') and event.event_type in ('completed','failed')):
                                raise HTTPException(409,'duplicate span lifecycle event')
                    con.execute('INSERT INTO events(event_id,body,sha) VALUES(?,?,?)',(event.event_id,raw,digest));added+=1
        return {'accepted':added,'duplicates':duplicates,'export_status':'PENDING'}
    return app

def main():
    import uvicorn
    path=ROOT/'instances/writing/monitoring-events.db';path.parent.mkdir(parents=True,exist_ok=True)
    token=os.environ.get('YANXU_WRITING_MONITOR_TOKEN','')
    if not token:raise SystemExit('monitor token required')
    uvicorn.run(create_app(path,token),host='127.0.0.1',port=8769,access_log=False)

if __name__=='__main__':main()
