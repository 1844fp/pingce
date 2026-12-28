"""Standalone asynchronous interface, subject to the same authorization as replay."""
import uuid

from fastapi import Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from apps.api import agentops_queue as queue


class ReplayJob(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: uuid.UUID = Field(default_factory=uuid.uuid4)
    priority: int = Field(default=1, strict=True, ge=0, le=9)
    budget_seconds: int = Field(default=120, strict=True, ge=1, le=300)


def register(app):
    from apps.api.main import require_writing_metrics

    path = '/api/v1/agentops/jobs'

    @app.post(path, status_code=202)
    def submit(body: ReplayJob, x_project: str = Header(default='default')):
        require_writing_metrics()
        try:
            return queue.enqueue(x_project, str(body.request_id), body.priority, body.budget_seconds)
        except queue.QueueFull:
            raise HTTPException(429, '项目回放队列已满')
        except queue.Conflict:
            raise HTTPException(409, '同一回放请求的参数不一致')

    @app.get(path)
    def recent(x_project: str = Header(default='default')):
        require_writing_metrics()
        return queue.recent(x_project)

    @app.get(path + '/{request_id}')
    def detail(request_id: uuid.UUID, x_project: str = Header(default='default')):
        require_writing_metrics()
        result = queue.get(x_project, str(request_id))
        if result is None:
            raise HTTPException(404, '回放不存在')
        return result

    @app.post(path + '/{request_id}/cancel')
    def cancel(request_id: uuid.UUID, x_project: str = Header(default='default')):
        require_writing_metrics()
        queue.cancel(x_project, str(request_id))
        return detail(request_id, x_project)

