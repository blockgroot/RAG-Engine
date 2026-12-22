"""The question guard is fire-and-forget: a slow guard must not queue without bound."""

from __future__ import annotations

import threading

from app.guard import live


class _Guard:
    def __init__(self, gate):
        self.gate, self.scored = gate, 0

    def score(self, texts):
        self.gate.wait(5)
        self.scored += 1
        return [0.0]


def test_past_the_cap_a_question_goes_unscored_and_every_slot_comes_back(monkeypatch):
    gate = threading.Event()
    guard = _Guard(gate)
    monkeypatch.setattr(live, "build_injection_guard", lambda s: guard)
    monkeypatch.setattr(live, "_MAX_WAITING", 3)
    monkeypatch.setattr(live, "_waiting", threading.BoundedSemaphore(3))
    settings = type("S", (), {"threshold": 0.9, "mode": "shadow"})()

    for _ in range(5):
        live.watch_question("q", settings)
    gate.set()
    live._POOL.submit(lambda: None).result(5)  # let the queued ones finish
    for _ in range(50):
        if guard.scored == 3:
            break
        threading.Event().wait(0.05)
    assert guard.scored == 3                    # two were skipped, never queued
    assert all(live._waiting.acquire(blocking=False) for _ in range(3))  # all released
