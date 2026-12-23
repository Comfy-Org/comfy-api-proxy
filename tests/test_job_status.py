"""Job status is read from two ComfyUI endpoints that change together.

ComfyUI moves a finishing prompt from its queue to its history under one lock,
but the proxy reads them in two requests. These tests play ComfyUI's answers in
a fixed order, so the interleaving does not depend on timing.
"""

from __future__ import annotations

import json
from typing import Any

from comfy_api_proxy.app import Proxy

JOB_ID = "00000000-0000-4000-8000-000000000001"
EMPTY_QUEUE: dict[str, Any] = {"queue_running": [], "queue_pending": []}
SUCCEEDED = {JOB_ID: {"status": {"status_str": "success", "messages": []}, "outputs": {}}}
FAILED = {
    JOB_ID: {
        "status": {
            "status_str": "error",
            "messages": [
                [
                    "execution_error",
                    {"node_id": "3", "node_type": "KSampler", "exception_message": "out of memory"},
                ]
            ],
        },
        "outputs": {},
    }
}


async def _poll(answers: list[tuple[str, Any]]) -> dict[str, Any]:
    """GET the job while ComfyUI gives exactly these answers, in this order."""
    remaining = list(answers)

    async def get_json(path: str) -> tuple[int, Any]:
        expected, body = remaining.pop(0)
        assert path == expected
        return 200, body

    class _Request:
        scheme = "http"
        host = "127.0.0.1:8189"
        headers: dict[str, str] = {}
        match_info = {"id": JOB_ID}

    proxy = Proxy("http://comfy")
    proxy._get_json = get_json  # type: ignore[method-assign]
    proxy._remember_job(JOB_ID, workflow={}, metadata=None, priority=None)
    response = await proxy.get_job(_Request())  # type: ignore[arg-type]
    assert not remaining, f"ComfyUI was not asked for: {remaining}"
    return json.loads(response.body)


async def test_job_finishing_between_history_and_queue_reads_is_not_expired():
    # Still running when history is read, already finished when the queue is.
    job = await _poll(
        [(f"/history/{JOB_ID}", {}), ("/queue", EMPTY_QUEUE), (f"/history/{JOB_ID}", SUCCEEDED)]
    )
    assert job["status"] == "succeeded"


async def test_job_failing_between_history_and_queue_reads_keeps_its_error():
    job = await _poll(
        [(f"/history/{JOB_ID}", {}), ("/queue", EMPTY_QUEUE), (f"/history/{JOB_ID}", FAILED)]
    )
    assert job["status"] == "failed"
    assert job["error"]["node_id"] == "3"
    assert job["error"]["message"] == "out of memory"


async def test_job_gone_from_comfyui_is_still_expired():
    # ComfyUI restarted or evicted it: it is in neither, however often we look.
    job = await _poll(
        [(f"/history/{JOB_ID}", {}), ("/queue", EMPTY_QUEUE), (f"/history/{JOB_ID}", {})]
    )
    assert job["status"] == "expired"


async def test_running_job_is_not_looked_up_again():
    queue = {"queue_running": [[0, JOB_ID]], "queue_pending": []}
    job = await _poll([(f"/history/{JOB_ID}", {}), ("/queue", queue)])
    assert job["status"] == "running"
