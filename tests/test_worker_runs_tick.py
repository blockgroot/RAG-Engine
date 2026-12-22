"""The standalone worker runs the tick's jobs itself.

Drive watch renewal, backfills and expiry purges live only in
``run_external_tick``. Nothing else calls it, so if the worker loop stopped,
Drive pushes would lapse within a week and expired chats would never be deleted.
"""

from __future__ import annotations

import pytest

from app.jobs import worker


class _Stop(BaseException):
    """Ends the loop the way Ctrl+C does: not an ``Exception``, so never swallowed."""


def test_the_worker_loop_runs_the_external_tick(monkeypatch):
    calls = []
    monkeypatch.setattr(worker.queue, "requeue_interrupted_running", lambda: 0)
    monkeypatch.setattr(worker.queue, "reap_stuck", lambda: 0)
    monkeypatch.setattr(
        "app.jobs.scheduler_queue.requeue_interrupted_running", lambda **_: 0
    )
    for name in (
        "start_cooled_down_pushes",
        "run_maintenance",
        "run_sync_tick",
        "run_facts_tick",
        "run_scheduler_tick",
    ):
        monkeypatch.setattr(worker, name, lambda *a, **k: 0)
    monkeypatch.setattr(worker, "run_external_tick", lambda: calls.append("tick"))

    def _stop():
        raise _Stop

    monkeypatch.setattr(worker, "run_once", _stop)

    with pytest.raises(_Stop):
        worker.run_forever()

    assert calls == ["tick"]


def test_one_failed_pass_does_not_end_the_worker(monkeypatch):
    """A database blip in the reaper is logged and the loop goes on."""
    monkeypatch.setattr(worker.queue, "requeue_interrupted_running", lambda: 0)
    monkeypatch.setattr("app.jobs.scheduler_queue.requeue_interrupted_running", lambda **_: 0)
    for name in ("run_external_tick", "run_slack_replay", "start_cooled_down_pushes",
                 "run_maintenance", "run_sync_tick", "run_facts_tick", "run_scheduler_tick"):
        monkeypatch.setattr(worker, name, lambda *a, **k: 0)
    reaps = []

    def reap():
        reaps.append(1)
        if len(reaps) == 1:
            raise RuntimeError("database blip")

    def stop_after_recovery():
        if len(reaps) >= 2:
            raise _Stop
        return None

    monkeypatch.setattr(worker.queue, "reap_stuck", reap)
    monkeypatch.setattr(worker, "run_once", stop_after_recovery)
    with pytest.raises(_Stop):
        worker.run_forever(reap_interval=0, poll_interval=0)
    assert len(reaps) == 2
