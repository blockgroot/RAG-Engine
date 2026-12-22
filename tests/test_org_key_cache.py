"""The company's model row is copied to Redis with its key still encrypted:
a hit skips the database, a write clears the copy, and a Redis fault falls back
to the database without failing the call."""

from __future__ import annotations

import json

import pytest

from app.llm import org_model

CIPHER = "gAAAA-ciphertext"
PLAIN = "sk-plain-secret"
ROW = ("gpt-x", "GPT X (company)", CIPHER, {"preset": "openai", "models": ["gpt-x"]}, 1700000000)


class FakeRedis:
    def __init__(self, fail: bool = False):
        self.data: dict[str, str] = {}
        self.ttl: dict[str, int] = {}
        self.fail = fail
        self.calls = 0

    def _maybe_fail(self):
        self.calls += 1
        if self.fail:
            raise ConnectionError("redis down")

    def get(self, key):
        self._maybe_fail()
        return self.data.get(key)

    def set(self, key, value, ex=None):
        self._maybe_fail()
        self.data[key] = value
        self.ttl[key] = ex

    def delete(self, key):
        self._maybe_fail()
        self.data.pop(key, None)


@pytest.fixture
def env(monkeypatch):
    redis = FakeRedis()
    reads: list[str] = []
    rows = {"org-a": ROW, "org-b": None}
    monkeypatch.setattr(org_model, "_redis", lambda: (redis, 300) if redis is not None else (None, 0))
    monkeypatch.setattr(org_model, "_read_row", lambda org: reads.append(org) or rows[org])
    monkeypatch.setattr(org_model, "decrypt", lambda c: PLAIN if c == CIPHER else "?")
    monkeypatch.setattr(org_model, "_redis_paused_until", 0.0)
    return redis, reads, rows


def test_miss_reads_db_then_hits_redis_and_stores_only_ciphertext(env):
    redis, reads, _rows = env
    for _ in range(40):  # one question's worth of model calls
        org = org_model.get_org_model("org-a")
    assert reads == ["org-a"]
    assert org.api_key == PLAIN and org.models == ("gpt-x",)

    stored = redis.data["llmkey:org-a"]
    assert PLAIN not in stored and CIPHER in stored
    assert redis.ttl["llmkey:org-a"] == 300


def test_no_model_is_cached_too(env):
    redis, reads, _rows = env
    assert not org_model.has_own_model("org-b")
    assert not org_model.has_own_model("org-b")
    assert org_model.get_org_model("org-b") is None
    assert reads == ["org-b"]
    assert json.loads(redis.data["llmkey:org-b"]) == {"row": None}


def test_forget_makes_the_next_call_read_the_db(env):
    redis, reads, rows = env
    org_model.get_org_model("org-a")
    rows["org-a"] = None  # the admin deleted it
    org_model.forget_org_model("org-a")
    assert org_model.get_org_model("org-a") is None
    assert reads == ["org-a", "org-a"]


def test_redis_fault_falls_back_to_db_and_pauses_redis(monkeypatch):
    redis = FakeRedis(fail=True)

    class Settings:
        redis_url = "redis://x"
        ttl_seconds = 300

    import app.config.settings as settings

    monkeypatch.setattr(settings.OrgKeyCacheSettings, "from_env", classmethod(lambda cls: Settings))
    monkeypatch.setattr(org_model, "_redis_clients", {"redis://x": redis})
    monkeypatch.setattr(org_model, "_redis_paused_until", 0.0)
    monkeypatch.setattr(org_model, "_read_row", lambda org: ROW)
    monkeypatch.setattr(org_model, "decrypt", lambda c: PLAIN)

    assert org_model.get_org_model("org-a").api_key == PLAIN
    assert org_model.get_org_model("org-a").api_key == PLAIN
    assert redis.calls == 1  # paused after the first fault: one timeout, not one per call


def test_new_key_gets_a_new_version(env):
    _redis, _reads, rows = env
    first = org_model.get_org_model("org-a").version
    rows["org-a"] = ROW[:2] + ("gAAAA-other",) + ROW[3:]  # same created_at, new ciphertext
    org_model.forget_org_model("org-a")
    assert org_model.get_org_model("org-a").version != first


def test_writes_through_credentials_clear_the_copy(monkeypatch):
    from app.auth import credentials

    forgotten: list[str] = []
    monkeypatch.setattr(org_model, "forget_org_model", forgotten.append)
    credentials._forget_cached("org-a", "llm")
    credentials._forget_cached("org-a", "notion")
    assert forgotten == ["org-a"]
