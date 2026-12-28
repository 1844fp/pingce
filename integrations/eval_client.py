"""Local evaluation SDK. Use with EvalClient.local(...) as client. No automatic retries."""
from contextlib import contextmanager
import hashlib
import json
import time
from urllib.parse import quote

import httpx


class EvalClient:
    def __init__(self, client):
        self.client = client

    @classmethod
    @contextmanager
    def local(cls, port, project, token=None):
        if type(port) is not int or not 1 <= port <= 65535 or not project.strip():
            raise ValueError("invalid project or local port")
        headers = {"X-Project":project}
        if token:
            headers["Authorization"] = "Bearer " + token
        with httpx.Client(base_url=f"http://127.0.0.1:{port}/api/v1/", headers=headers,
                          trust_env=False, timeout=10, follow_redirects=False) as client:
            yield cls(client)

    def observe(self, dataset_id, case_id, inputs, response, *, revision, trace_id, duration_ms, tokens=None):
        raw = json.dumps(inputs, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        sample = dict(dataset_id=dataset_id, case_id=case_id,
                      input_sha256=hashlib.sha256(raw.encode()).hexdigest(), response=response,
                      revision=revision, trace_id=trace_id, duration_ms=duration_ms, tokens=tokens)
        return self.client.post("live/samples", json=sample).raise_for_status().json()

    def evaluate(self, dataset_id, target_id, key, *, name="Regression", max_calls=100, repetitions=1):
        plan = dict(dataset_id=dataset_id, target_id=target_id, name=name,
                    max_calls=max_calls, repetitions=repetitions)
        return self.client.post("runs", json=plan, headers={"Idempotency-Key":key}).raise_for_status().json()

    def wait(self, run_id, timeout=60):
        deadline = time.monotonic() + timeout
        while (remaining := deadline - time.monotonic()) > 0:
            result = self.client.get("runs/" + quote(run_id, safe=""), timeout=min(10, remaining)).raise_for_status().json()
            if result["status"] in {"COMPLETED", "CANCELLED", "ERROR"}:
                return result
            time.sleep(min(.25, remaining))
        raise TimeoutError("Wait expired, run was not cancelled")

    def summary(self):
        return self.client.get("live/summary").raise_for_status().json()

