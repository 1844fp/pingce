"""Explicit localhost-only no-model OTel write/read smoke. Default: offline preflight."""
import argparse
import json
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from apps.api.langfuse_bridge import _configuration, config_status


def smoke(execute=False):
    state = config_status()
    result = {"configuration": state, "status": "NOT_EXECUTED", "model_calls": 0,
              "content_export": False, "readback_verified": False}
    site, config = _configuration()
    url = urlparse(config["BASE_URL"])
    # Numeric loopback only: avoid DNS rebinding and external configured endpoints.
    if url.hostname not in ("127.0.0.1", "::1") or url.path not in ("", "/"):
        return {**result, "status": "BLOCKED_NON_LOOPBACK_OR_MISSING_URL"}
    if state["status"] != "READY_UNVERIFIED":
        return {**result, "status": "BLOCKED_CONFIGURATION"}
    if not execute:
        return result
    client = None
    transport = None
    try:
        import httpx
        from langfuse import Langfuse
        transport = httpx.Client(follow_redirects=False, timeout=5, trust_env=False)
        client = Langfuse(public_key=config["PUBLIC_KEY"], secret_key=config["SECRET_KEY"],
                          base_url=config["BASE_URL"], httpx_client=transport, timeout=5)
        marker = "local-smoke-" + uuid.uuid4().hex
        with client.start_as_current_observation(as_type="span", name=marker,
                                                metadata={"site": site, "smoke": True}) as span:
            trace_id, observation_id = span.trace_id, span.id
        client.flush()
        for _ in range(5):
            response = client.api.observations.get_many(trace_id=trace_id, fields="core", limit=10,
                                                        request_options={"max_retries": 0, "timeout_in_seconds": 5})
            if any(item.id == observation_id for item in response.data):
                return {**result, "status": "LIVE_WRITE_READ_VERIFIED", "readback_verified": True,
                        "trace_id": trace_id, "observation_id": observation_id}
            time.sleep(1)
        return {**result, "status": "SUBMITTED_READBACK_PENDING", "trace_id": trace_id}
    except Exception as exc:
        return {**result, "status": "ERROR", "error_class": type(exc).__name__}
    finally:
        if client is not None:
            try:
                client.shutdown()
            except Exception:
                pass  # Cleanup cannot override readback or expose secret details.
        if transport is not None:
            try:
                transport.close()
            except Exception:
                pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    print(json.dumps(smoke(args.execute), ensure_ascii=False, indent=2))
