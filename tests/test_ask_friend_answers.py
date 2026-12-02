"""Saving a colleague's Ask a friend answer for everyone: the asker suggests the
colleague's own words, only that colleague can agree (web session or their own
Slack account), only the admin (company) or the space's owner (space) approves,
and only then is it indexed, as a ``handbook`` document every tool's search admits.
Declined and rejected answers lose their text."""

from __future__ import annotations

import hashlib
import math
import uuid

import pytest
from fastapi.testclient import TestClient

from app.api import ask_friend as ask_friend_api
from app.askfriend import answers, slack_link
from app.askfriend.reply_pick import answering as real_answering   # before the fixture stubs it
from app.auth import create_admin, create_session_token
from app.db import get_connection
from app.memory.conversations import claim_ask_friend, set_ask_friend_status
from .ask_friend_support import add_turn, make_conversation, make_org, make_user, turn_meta
from .conftest import requires_db

pytestmark = requires_db

QUESTION = "Who signs off on vendor contracts above 5 lakh?"


class _Embedder:
    """Bag of words: the same text scores 1.0, unrelated text near 0."""

    def embed(self, texts):
        out = []
        for text in texts:
            v = [0.0] * 1024
            for word in text.lower().split():
                v[int(hashlib.md5(word.encode()).hexdigest(), 16) % 1024] += 1.0
            norm = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / norm for x in v])
        return out


@pytest.fixture(autouse=True)
def _env(monkeypatch, store):  # store: schema applied
    monkeypatch.setenv("AUTH_JWT_SECRET", "test-jwt-secret-do-not-use-in-prod")
    monkeypatch.setattr("app.ingestion.pipeline.build_embedding_provider", lambda: _Embedder())
    monkeypatch.setattr("app.ingestion.pipeline.build_injection_guard", lambda: None)
    monkeypatch.setattr("app.embeddings.build_embedding_provider", lambda *a, **k: _Embedder())
    monkeypatch.setattr(answers, "_ask_on_slack", lambda answer, asker_name: None)
    # Every message answers unless a test says otherwise (the model is not called).
    monkeypatch.setattr(answers.reply_pick, "answering", lambda question, messages, **k: messages)
    monkeypatch.setattr(answers, "_tell_reviewers", lambda answer: None)


@pytest.fixture
def client():
    from app.api.main import create_app

    return TestClient(create_app())


def _sent_turn(org, asker, friend, question=QUESTION, workspace_id=None, **record):
    cid = make_conversation(org, asker, workspace_id)
    add_turn(cid, org, question, "I couldn't find that.", meta={"source": "x", "ask_friend": True})
    assert claim_ask_friend(conversation_id=cid, org_id=org, user_id=asker, turn_index=0,
                            entry={"to_name": "Priya", "to_user_id": friend, "via": "slack",
                                   "status": "sending", "at": "2026-12-01T10:00:00+00:00"})
    set_ask_friend_status(conversation_id=cid, org_id=org, user_id=asker, turn_index=0, status="sent",
                          **{"dm": "T1:D9", "to_slack": "U_PRIYA", "after": "100.0", **record})
    return cid


@pytest.fixture
def world(org_cleanup):
    org = make_org()
    org_cleanup.append(org)
    admin = create_admin(f"a-{uuid.uuid4().hex[:8]}@example.com", org)   # the asker, also the admin
    friend = make_user(org, name="Priya")
    cid = _sent_turn(org, admin.id, friend)
    with get_connection() as conn:
        email = conn.execute("SELECT email FROM users WHERE id = %s", (friend,)).fetchone()[0]
    from app.auth.users import get_user_by_email

    return {"org": org, "admin": admin, "friend": friend, "cid": cid,
            "asker_c": {"session": create_session_token(admin)},
            "friend_c": {"session": create_session_token(get_user_by_email(email))}}


def _suggest(client, w, text="Finance head Ravi, then the CFO above 20 lakh."):
    r = client.post("/ask-friend/answer", cookies=w["asker_c"],
                    json={"conversation_id": w["cid"], "turn_index": 0, "answer": text})
    assert r.status_code == 200, r.text
    return r.json()["answer"]["id"]


def _handbook_docs(org):
    with get_connection() as conn:
        return conn.execute("SELECT source_external_id, title FROM documents WHERE org_id = %s "
                            "AND source_provider = 'handbook'", (org,)).fetchall()


# -- the whole path ----------------------------------------------------------------------

def test_suggest_agree_approve_indexes_it_and_every_tool_finds_it(client, world):
    aid = _suggest(client, world)
    assert turn_meta(world["cid"])["ask_friend_sent"]["answer_id"] == aid
    assert _handbook_docs(world["org"]) == []                       # nothing before the colleague agrees

    r = client.post(f"/ask-friend/answers/{aid}/decide", json={"share": True}, cookies=world["friend_c"])
    assert r.json() == {"status": "awaiting_review"}
    assert _handbook_docs(world["org"]) == []                       # nor before the admin approves

    listed = client.get("/admin/answers", cookies=world["asker_c"]).json()["answers"]
    assert [a["status"] for a in listed] == ["awaiting_review"]
    r = client.post(f"/admin/answers/{aid}/approve", json={}, cookies=world["asker_c"])
    assert r.json()["status"] == "approved"
    assert _handbook_docs(world["org"]) == [(aid, QUESTION)]

    # A Notion-pinned search (any tool's agent) still finds the company answer.
    from app.vectorstore import build_vector_store

    vector = _Embedder().embed([QUESTION])[0]
    hits = build_vector_store().query(world["org"], vector, top_k=3, source_provider="notion")
    assert hits and hits[0].source_provider == "handbook" and "Ravi" in hits[0].content
    assert "Priya" not in hits[0].content and "Ask a friend" not in hits[0].content   # answered directly


def test_admin_edit_is_kept_and_marked(client, world):
    aid = _suggest(client, world)
    client.post(f"/ask-friend/answers/{aid}/decide", json={"share": True}, cookies=world["friend_c"])
    client.post(f"/admin/answers/{aid}/approve", json={"answer": "Ravi (finance head)."}, cookies=world["asker_c"])
    live = client.get("/admin/answers", cookies=world["asker_c"]).json()["answers"][0]
    assert live["answer"] == "Ravi (finance head)." and live["edited"] is True


def test_remove_takes_it_out_of_the_index(client, world):
    aid = _suggest(client, world)
    client.post(f"/ask-friend/answers/{aid}/decide", json={"share": True}, cookies=world["friend_c"])
    client.post(f"/admin/answers/{aid}/approve", json={}, cookies=world["asker_c"])
    assert client.delete(f"/admin/answers/{aid}", cookies=world["asker_c"]).json() == {"status": "removed"}
    assert _handbook_docs(world["org"]) == []
    assert answers.get(world["org"], aid).answer == ""             # its text goes with it


def test_a_close_answer_can_be_replaced(client, world):
    first = _suggest(client, world)
    client.post(f"/ask-friend/answers/{first}/decide", json={"share": True}, cookies=world["friend_c"])
    client.post(f"/admin/answers/{first}/approve", json={}, cookies=world["asker_c"])
    # Someone else asks the same thing later and gets a newer answer.
    world["cid"] = _sent_turn(world["org"], world["admin"].id, world["friend"])
    second = _suggest(client, world, "Ravi up to 20 lakh; above that the CFO, Meera.")
    client.post(f"/ask-friend/answers/{second}/decide", json={"share": True}, cookies=world["friend_c"])
    waiting = next(a for a in client.get("/admin/answers", cookies=world["asker_c"]).json()["answers"]
                   if a["id"] == second)
    assert waiting["similar"] == {"id": first, "question": QUESTION}
    r = client.post(f"/admin/answers/{second}/approve", json={"replace": True}, cookies=world["asker_c"])
    assert r.json() == {"status": "approved", "replaced": True}
    assert [d[0] for d in _handbook_docs(world["org"])] == [second]


# -- who may do what ------------------------------------------------------------------

def test_one_suggestion_per_turn_and_only_for_a_sent_note(client, world):
    _suggest(client, world)
    r = client.post("/ask-friend/answer", cookies=world["asker_c"],
                    json={"conversation_id": world["cid"], "turn_index": 0, "answer": "again"})
    assert r.status_code == 409
    cid = make_conversation(world["org"], world["admin"].id)
    add_turn(cid, world["org"], "q?", "no", meta={"source": "x", "ask_friend": True})   # never sent
    r = client.post("/ask-friend/answer", cookies=world["asker_c"],
                    json={"conversation_id": cid, "turn_index": 0, "answer": "x"})
    assert r.status_code == 404


def test_someone_elses_turn_cannot_be_suggested(client, world):
    r = client.post("/ask-friend/answer", cookies=world["friend_c"],
                    json={"conversation_id": world["cid"], "turn_index": 0, "answer": "x"})
    assert r.status_code == 404


def test_only_the_colleague_decides_on_the_web(client, world):
    aid = _suggest(client, world)
    r = client.post(f"/ask-friend/answers/{aid}/decide", json={"share": True}, cookies=world["asker_c"])
    assert r.status_code == 409
    stranger = {"session": create_session_token(create_admin(f"s-{uuid.uuid4().hex[:6]}@example.com", world["org"]))}
    assert client.get(f"/ask-friend/answers/{aid}", cookies=stranger).status_code == 404
    view = client.get(f"/ask-friend/answers/{aid}", cookies=world["friend_c"]).json()
    assert view["mine_to_decide"] is True and view["status"] == "awaiting_friend"


def test_declining_drops_the_text(client, world):
    aid = _suggest(client, world)
    client.post(f"/ask-friend/answers/{aid}/decide", json={"share": False}, cookies=world["friend_c"])
    row = answers.get(world["org"], aid)
    assert row.status == "declined" and row.answer == ""
    assert client.get("/admin/answers", cookies=world["asker_c"]).json()["answers"] == []


def test_an_expired_ask_cannot_be_shared(client, world):
    aid = _suggest(client, world)
    with get_connection() as conn:
        conn.execute("UPDATE ask_friend_answers SET created_at = now() - interval '15 days' WHERE id = %s", (aid,))
    r = client.post(f"/ask-friend/answers/{aid}/decide", json={"share": True}, cookies=world["friend_c"])
    assert r.status_code == 409
    assert client.get(f"/ask-friend/answers/{aid}", cookies=world["friend_c"]).json()["status"] == "expired"


def test_a_member_cannot_approve(client, world):
    aid = _suggest(client, world)
    client.post(f"/ask-friend/answers/{aid}/decide", json={"share": True}, cookies=world["friend_c"])
    assert client.post(f"/admin/answers/{aid}/approve", json={}, cookies=world["friend_c"]).status_code == 403
    assert client.get("/admin/answers", cookies=world["friend_c"]).status_code == 403


def test_a_space_answer_is_its_owners_and_never_the_company_pages(client, world):
    from app.workspaces.store import create_workspace

    ws = create_workspace(world["org"], f"s-{uuid.uuid4().hex[:6]}", world["admin"].id)
    with get_connection() as conn:
        conn.execute("INSERT INTO workspace_members (workspace_id, user_id, role) VALUES (%s, %s, 'member')",
                     (ws, world["friend"]))
    world["cid"] = _sent_turn(world["org"], world["admin"].id, world["friend"], workspace_id=ws)
    r = client.post("/ask-friend/answer", cookies=world["asker_c"],
                    json={"conversation_id": world["cid"], "turn_index": 0, "answer": "Ravi.", "workspace_id": ws})
    aid = r.json()["answer"]["id"]
    client.post(f"/ask-friend/answers/{aid}/decide", json={"share": True}, cookies=world["friend_c"])
    assert client.post(f"/admin/answers/{aid}/approve", json={}, cookies=world["asker_c"]).status_code == 404
    assert client.post(f"/workspaces/{ws}/answers/{aid}/approve", json={},
                       cookies=world["friend_c"]).status_code == 403          # a member, not the owner
    assert client.post(f"/workspaces/{ws}/answers/{aid}/approve", json={},
                       cookies=world["asker_c"]).json()["status"] == "approved"
    with get_connection() as conn:
        row = conn.execute("SELECT workspace_id::text FROM documents WHERE source_external_id = %s", (aid,)).fetchone()
    assert row[0] == ws


# -- the Slack Share button -----------------------------------------------------------

def _click(world, monkeypatch, aid, slack_user, action=answers.SHARE):
    said = []
    monkeypatch.setattr("app.api.slack_events._org_for_team", lambda team: (world["org"], None))
    monkeypatch.setattr("app.api.slack_act._respond", lambda url, text, replace=True: said.append(text))
    ask_friend_api.slack_decide({"team": {"id": "T1"}, "user": {"id": slack_user},
                                 "response_url": "https://hooks.slack.com/x"},
                                {"action_id": action, "value": aid})
    return said


def test_only_the_colleagues_slack_account_can_share(client, world, monkeypatch):
    aid = _suggest(client, world)
    assert "already decided" in _click(world, monkeypatch, aid, "U_SOMEONE_ELSE")[0]
    assert answers.get(world["org"], aid).status == "awaiting_friend"
    assert "admin to review" in _click(world, monkeypatch, aid, "U_PRIYA")[0]
    assert answers.get(world["org"], aid).status == "awaiting_review"


def test_slack_decline(client, world, monkeypatch):
    aid = _suggest(client, world)
    assert "won't be shared" in _click(world, monkeypatch, aid, "U_PRIYA", answers.DECLINE)[0]
    assert answers.get(world["org"], aid).answer == ""


def test_interactivity_routes_the_share_button(monkeypatch):
    import hashlib as h
    import hmac
    import json
    import time
    from urllib.parse import urlencode

    from app.api import slack_act

    monkeypatch.setenv("SLACK_SIGNING_SECRET", "sec")
    got = []
    monkeypatch.setattr(slack_act.ask_friend_api, "slack_decide", lambda payload, act: got.append(act["value"]))
    from app.api.main import create_app

    payload = {"type": "block_actions", "team": {"id": "T1"}, "user": {"id": "U1"},
               "actions": [{"action_id": answers.SHARE, "value": "abc"}]}
    raw = urlencode({"payload": json.dumps(payload)}).encode()
    ts = str(int(time.time()))
    sig = "v0=" + hmac.new(b"sec", b"v0:" + ts.encode() + b":" + raw, h.sha256).hexdigest()
    r = TestClient(create_app()).post("/slack/interactivity", content=raw, headers={
        "X-Slack-Request-Timestamp": ts, "X-Slack-Signature": sig,
        "Content-Type": "application/x-www-form-urlencoded"})
    assert r.status_code == 200 and got == ["abc"]


# -- reading the reply ----------------------------------------------------------------

def test_colleague_reply_keeps_only_their_messages_in_order(monkeypatch):
    monkeypatch.setattr(answers, "messages_after", lambda token, channel, oldest: [
        {"user": "U_PRIYA", "ts": "103.0", "text": "then the CFO."},
        {"user": "U_ME", "ts": "102.0", "text": "thanks!"},
        {"user": "U_PRIYA", "ts": "101.0", "text": "Ravi signs,"},
        {"user": "U_PRIYA", "ts": "104.0", "text": "edited", "subtype": "message_changed"},
        {"bot_id": "B1", "user": "U_PRIYA", "ts": "105.0", "text": "bot"},
    ])
    monkeypatch.setattr(answers, "thread_messages", lambda token, channel, ts: [])
    assert answers.colleague_reply("xoxp", "T1:D9", "U_PRIYA", "100.0", QUESTION) == "Ravi signs,\n\nthen the CFO."


def test_colleague_reply_includes_thread_replies(monkeypatch):
    """A reply in a thread under the note, or under a later message, is read too."""
    monkeypatch.setattr(answers, "messages_after", lambda token, channel, oldest: [
        {"user": "U_ME", "ts": "102.0", "text": "any idea?", "reply_count": 1},
    ])
    threads = {
        "100.0": [{"user": "U_ME", "ts": "100.0", "text": "the note"},
                  {"user": "U_PRIYA", "ts": "101.0", "text": "Ravi signs,", "thread_ts": "100.0"}],
        "102.0": [{"user": "U_ME", "ts": "102.0", "text": "any idea?"},
                  {"user": "U_PRIYA", "ts": "103.0", "text": "then the CFO.", "thread_ts": "102.0"}],
    }
    asked = []
    monkeypatch.setattr(answers, "thread_messages",
                        lambda token, channel, ts: asked.append(ts) or threads.get(ts, []))
    assert answers.colleague_reply("xoxp", "T1:D9", "U_PRIYA", "100.0", QUESTION) == "Ravi signs,\n\nthen the CFO."
    assert asked == ["100.0", "102.0"]


def test_a_missing_thread_does_not_stop_the_read(monkeypatch):
    from app.core.exceptions import SourceError

    monkeypatch.setattr(answers, "messages_after",
                        lambda token, channel, oldest: [{"user": "U_PRIYA", "ts": "101.0", "text": "Ravi."}])

    def gone(token, channel, ts):
        raise SourceError("thread_not_found")
    monkeypatch.setattr(answers, "thread_messages", gone)
    assert answers.colleague_reply("xoxp", "T1:D9", "U_PRIYA", "100.0", QUESTION) == "Ravi."


def test_prepare_fills_the_box_from_the_slack_reply(client, world, monkeypatch):
    with get_connection() as conn:
        conn.execute("UPDATE conversation_turns SET meta = jsonb_set(meta, '{ask_friend_sent,replied_at}', "
                     "'\"2026-12-01T11:00:00+00:00\"') WHERE conversation_id = %s", (world["cid"],))
    monkeypatch.setattr(slack_link, "user_token", lambda org, user: ("xoxp", "T1", "U_ME"))
    monkeypatch.setattr(answers, "messages_after",
                        lambda token, channel, oldest: [{"user": "U_PRIYA", "ts": "101.0", "text": "Ravi."}])
    monkeypatch.setattr(answers, "thread_messages", lambda token, channel, ts: [])
    r = client.post("/ask-friend/answer/prepare", cookies=world["asker_c"],
                    json={"conversation_id": world["cid"], "turn_index": 0})
    assert r.json() == {"text": "Ravi.", "question": QUESTION, "to_name": "Priya", "files": []}


def test_prepare_reads_slack_even_when_no_reply_was_noticed(client, world, monkeypatch):
    """A reply sent before the app could see DMs is never recorded, but it is in the DM."""
    monkeypatch.setattr(slack_link, "user_token", lambda org, user: ("xoxp", "T1", "U_ME"))
    monkeypatch.setattr(answers, "messages_after",
                        lambda token, channel, oldest: [{"user": "U_PRIYA", "ts": "101.0", "text": "Ravi."}])
    monkeypatch.setattr(answers, "thread_messages", lambda token, channel, ts: [])
    r = client.post("/ask-friend/answer/prepare", cookies=world["asker_c"],
                    json={"conversation_id": world["cid"], "turn_index": 0})
    assert r.json()["text"] == "Ravi."


def test_bell_tells_the_colleague_and_the_admin(client, world):
    aid = _suggest(client, world)
    mine = client.get("/notifications", cookies=world["friend_c"]).json()["items"]
    assert any(i["kind"] == "answer" and i["href"] == f"/answers/{aid}" for i in mine)
    client.post(f"/ask-friend/answers/{aid}/decide", json={"share": True}, cookies=world["friend_c"])
    admin = client.get("/notifications", cookies=world["asker_c"]).json()["items"]
    assert any(i["kind"] == "answer" and i["href"] == "/admin/answers" for i in admin)


def test_the_minute_poll_carries_share_asks_and_reviews(client, world):
    """An admin or colleague with Handbook already open sees them without reloading."""
    aid = _suggest(client, world)
    mine = client.get("/ask-friend/replies", cookies=world["friend_c"]).json()["items"]
    assert [i["href"] for i in mine] == [f"/answers/{aid}"]
    client.post(f"/ask-friend/answers/{aid}/decide", json={"share": True}, cookies=world["friend_c"])
    admin = client.get("/ask-friend/replies", cookies=world["asker_c"]).json()["items"]
    assert any(i["kind"] == "answer" and i["href"] == "/admin/answers" for i in admin)
    assert client.get("/ask-friend/replies", cookies=world["friend_c"]).json()["items"] == []


# -- offered to the colleague the moment they reply -------------------------------------

@pytest.fixture
def slack_reads(monkeypatch):
    """The DM as Slack would return it; the test appends the colleague's lines."""
    dm = [{"user": "U_PRIYA", "ts": "101.0", "text": "Ravi signs."}]
    monkeypatch.setattr(answers, "messages_after", lambda token, channel, oldest: list(dm))
    monkeypatch.setattr(answers, "thread_messages", lambda token, channel, ts: [])
    monkeypatch.setattr(slack_link, "user_token", lambda org, user: ("xoxp", "T1", "U_ME"))
    asked = []
    monkeypatch.setattr(answers, "_ask_on_slack", lambda answer, name: asked.append(answer.id))
    return {"dm": dm, "asked": asked}


def test_a_reply_offers_the_colleague_at_once(client, world, slack_reads):
    answers.offer_from_reply(world["org"], world["cid"], world["admin"].id, 0, "xoxp")
    offered = turn_meta(world["cid"])["ask_friend_sent"]["answer_id"]
    row = answers.get(world["org"], offered)
    assert row.status == "awaiting_friend" and row.from_reply and row.answer == "Ravi signs."
    assert slack_reads["asked"] == [offered]                               # the bot DMs Share / Don't share
    view = client.get(f"/ask-friend/answers/{offered}", cookies=world["friend_c"]).json()
    assert view["mine_to_decide"] and view["audience"] == "everyone in the company"
    # They add a line before deciding: what they share is the whole reply.
    slack_reads["dm"].append({"user": "U_PRIYA", "ts": "102.0", "text": "Above 20 lakh, the CFO too."})
    client.post(f"/ask-friend/answers/{offered}/decide", json={"share": True}, cookies=world["friend_c"])
    row = answers.get(world["org"], offered)
    assert row.status == "awaiting_review" and row.answer == "Ravi signs.\n\nAbove 20 lakh, the CFO too."
    assert _handbook_docs(world["org"]) == []                              # still waits for the admin
    client.post(f"/admin/answers/{offered}/approve", json={}, cookies=world["asker_c"])
    assert [d[0] for d in _handbook_docs(world["org"])] == [offered]


def test_an_offer_is_made_once_and_the_asker_then_sees_it(client, world, slack_reads):
    answers.offer_from_reply(world["org"], world["cid"], world["admin"].id, 0, "xoxp")
    answers.offer_from_reply(world["org"], world["cid"], world["admin"].id, 0, "xoxp")
    assert len(slack_reads["asked"]) == 1
    r = client.post("/ask-friend/answer", cookies=world["asker_c"],
                    json={"conversation_id": world["cid"], "turn_index": 0, "answer": "x"})
    assert r.status_code == 409


def test_no_reply_text_no_offer(world, slack_reads):
    slack_reads["dm"].clear()
    answers.offer_from_reply(world["org"], world["cid"], world["admin"].id, 0, "xoxp")
    assert "answer_id" not in turn_meta(world["cid"])["ask_friend_sent"] and slack_reads["asked"] == []


def test_a_space_offer_names_the_space(world, slack_reads):
    from app.workspaces.store import create_workspace

    ws = create_workspace(world["org"], "Finance", world["admin"].id)
    cid = _sent_turn(world["org"], world["admin"].id, world["friend"], workspace_id=ws)
    answers.offer_from_reply(world["org"], cid, world["admin"].id, 0, "xoxp")
    row = answers.get(world["org"], turn_meta(cid)["ask_friend_sent"]["answer_id"])
    assert row.workspace_id == ws
    text = answers.share_blocks(row, "Sana")[0]["text"]["text"]
    assert "everyone in the Finance space" in text and "The space's owner reviews it first" in text
    assert "?" not in text.split("”")[-1]          # one choice: the buttons, not a question too


# -- files in the reply ------------------------------------------------------------------

_PDF_REF = {"id": "F1", "name": "vendor-policy.txt", "size": 60,
            "url_private_download": "https://files.slack.com/files-pri/T1-F1/download/vendor-policy.txt"}


def test_file_refs_are_slack_files_only_and_bounded():
    from app.askfriend import answer_files

    messages = [{"files": [_PDF_REF, {"id": "F2", "name": "x.txt", "url_private": "https://evil.example/x"}]},
                {"files": [{**_PDF_REF, "id": f"F{i}"} for i in range(3, 8)]}]
    refs = answer_files.refs_from(messages)
    assert len(refs) == answer_files.MAX_FILES and all(r["url"].startswith("https://files.slack.com/") for r in refs)


def test_reading_files_says_why_one_could_not_be_read(monkeypatch):
    from app.askfriend import answer_files
    from app.core.exceptions import SourceError

    def download(token, url, max_bytes):
        if "broken" in url:
            raise SourceError("missing_scope")
        return b"Vendor contracts above 5 lakh: Ravi signs."
    monkeypatch.setattr(answer_files, "download_file", download)
    files = answer_files.read("xoxp", [
        {"id": "1", "name": "policy.txt", "url": "https://files.slack.com/a", "size": 10},
        {"id": "2", "name": "photo.png", "url": "https://files.slack.com/b", "size": 10},
        {"id": "3", "name": "notes.txt", "url": "https://files.slack.com/broken", "size": 10},
    ])
    assert files[0]["text"] == "Vendor contracts above 5 lakh: Ravi signs."
    assert "can't read this kind" in files[1]["error"] and "connect Slack again" in files[2]["error"]
    assert "Ravi signs" in answer_files.indexed_text(files) and "photo" not in answer_files.indexed_text(files)


def test_download_refuses_anything_but_slacks_file_host():
    from app.core.exceptions import SourceError
    from app.sources.slack_utils import download_file

    with pytest.raises(SourceError):
        download_file("xoxp", "https://evil.example/file", max_bytes=10)


@pytest.fixture
def file_reply(monkeypatch, slack_reads):
    """The colleague answered with a file only; Slack hands over its bytes."""
    from app.askfriend import answer_files

    slack_reads["dm"][:] = [{"user": "U_PRIYA", "ts": "101.0", "text": "", "subtype": "file_share",
                             "files": [_PDF_REF]}]
    downloads = []
    monkeypatch.setattr(answer_files, "download_file",
                        lambda token, url, max_bytes: downloads.append(token) or
                        b"Vendor contracts above 5 lakh are signed by Ravi Kumar.")
    return downloads


def test_a_file_only_reply_is_offered_named_read_on_share_and_indexed_on_approval(client, world, file_reply):
    answers.offer_from_reply(world["org"], world["cid"], world["admin"].id, 0, "xoxp")
    aid = turn_meta(world["cid"])["ask_friend_sent"]["answer_id"]
    row = answers.get(world["org"], aid)
    assert row.answer == "" and [f["name"] for f in row.files] == ["vendor-policy.txt"]
    assert file_reply == []                                            # not downloaded before Share
    blocks = answers.share_blocks(row, "Sana")
    assert any("vendor-policy.txt" in str(b) for b in blocks)

    client.post(f"/ask-friend/answers/{aid}/decide", json={"share": True}, cookies=world["friend_c"])
    assert file_reply == ["xoxp"]                                      # read with the asker's token
    review = client.get("/admin/answers", cookies=world["asker_c"]).json()["answers"][0]
    assert review["files"][0]["chars"] > 0 and "Ravi Kumar" in review["files"][0]["preview"]

    assert client.post(f"/admin/answers/{aid}/approve", json={}, cookies=world["asker_c"]).json()["status"] == "approved"
    with get_connection(org_id=world["org"]) as conn:   # chunks are row-secured per company
        text = " ".join(r[0] for r in conn.execute(
            "SELECT c.content FROM chunks c JOIN documents d ON d.id = c.document_id "
            "WHERE d.org_id = %s AND d.source_external_id = %s", (world["org"], aid)).fetchall())
    assert "Attached file: vendor-policy.txt" in text and "Ravi Kumar" in text


def test_the_approver_can_leave_the_files_out(client, world, file_reply):
    answers.offer_from_reply(world["org"], world["cid"], world["admin"].id, 0, "xoxp")
    aid = turn_meta(world["cid"])["ask_friend_sent"]["answer_id"]
    client.post(f"/ask-friend/answers/{aid}/decide", json={"share": True}, cookies=world["friend_c"])
    # A file-only answer with the file left out has nothing to index.
    r = client.post(f"/admin/answers/{aid}/approve", json={"files": False}, cookies=world["asker_c"])
    assert r.status_code == 422
    r = client.post(f"/admin/answers/{aid}/approve", json={"files": False, "answer": "Ravi Kumar signs."},
                    cookies=world["asker_c"])
    assert r.json()["status"] == "approved" and answers.get(world["org"], aid).files is None


def test_declining_drops_the_files_unread(client, world, file_reply):
    answers.offer_from_reply(world["org"], world["cid"], world["admin"].id, 0, "xoxp")
    aid = turn_meta(world["cid"])["ask_friend_sent"]["answer_id"]
    client.post(f"/ask-friend/answers/{aid}/decide", json={"share": False}, cookies=world["friend_c"])
    assert answers.get(world["org"], aid).files is None and file_reply == []


# -- only the messages that answer; reviewers told at once; who gets the credit -----------

def test_only_the_answering_messages_are_offered(world, slack_reads, monkeypatch):
    slack_reads["dm"][:] = [{"user": "U_PRIYA", "ts": "101.0", "text": "Cool"},
                            {"user": "U_PRIYA", "ts": "102.0", "text": "Ravi signs."}]
    monkeypatch.setattr(answers.reply_pick, "answering",
                        lambda q, messages, **k: [m for m in messages if m["text"] != "Cool"])
    answers.offer_from_reply(world["org"], world["cid"], world["admin"].id, 0, "xoxp")
    row = answers.get(world["org"], turn_meta(world["cid"])["ask_friend_sent"]["answer_id"])
    assert row.answer == "Ravi signs."


def test_no_answering_message_no_offer_until_one_comes(world, slack_reads, monkeypatch):
    from app.memory.conversations import ask_friend_watches, record_ask_friend_reply

    slack_reads["dm"][:] = [{"user": "U_PRIYA", "ts": "101.0", "text": "Cool"}]
    monkeypatch.setattr(answers.reply_pick, "answering",
                        lambda q, messages, **k: [m for m in messages if m["text"] != "Cool"])
    record_ask_friend_reply(conversation_id=world["cid"], org_id=world["org"], user_id=world["admin"].id,
                            turn_index=0, link=None)
    answers.offer_from_reply(world["org"], world["cid"], world["admin"].id, 0, "xoxp")
    assert slack_reads["asked"] == []
    assert ask_friend_watches(world["org"], "T1:D9")          # replied, but still watched for the answer
    slack_reads["dm"].append({"user": "U_PRIYA", "ts": "102.0", "text": "Ravi signs."})
    answers.offer_from_reply(world["org"], world["cid"], world["admin"].id, 0, "xoxp")
    assert len(slack_reads["asked"]) == 1
    assert ask_friend_watches(world["org"], "T1:D9") == []    # offered: the watch ends


class _Picker:
    def __init__(self, reply):
        self.reply = reply

    def generate(self, prompt, *, max_tokens=None):
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def test_the_picker_keeps_words_and_falls_back_to_all():
    msgs = [{"text": "Cool"}, {"text": "Ravi signs."}, {"text": "lol"}]
    assert real_answering("q", msgs, llm=_Picker('Sure: {"answer": [2, 9, true]}')) == [msgs[1]]
    assert real_answering("q", msgs, llm=_Picker('{"answer": []}')) == []
    assert real_answering("q", msgs, llm=_Picker("no json")) == msgs
    assert real_answering("q", msgs, llm=_Picker(RuntimeError("down"))) == msgs


def test_sharing_tells_the_reviewers_declining_does_not(client, world, slack_reads, monkeypatch):
    told = []
    monkeypatch.setattr(answers, "_tell_reviewers", lambda answer: told.append(answer.id))
    answers.offer_from_reply(world["org"], world["cid"], world["admin"].id, 0, "xoxp")
    aid = turn_meta(world["cid"])["ask_friend_sent"]["answer_id"]
    client.post(f"/ask-friend/answers/{aid}/decide", json={"share": True}, cookies=world["friend_c"])
    assert told == [aid]
    assert answers._reviewer_emails(answers.get(world["org"], aid)) == [world["admin"].email]


def test_an_answer_from_saved_answers_only_credits_them():
    import json as _json

    from app.api.chat import _done_event

    def done(cited):
        sse = _done_event(None, "q", {"grounded": True, "source": "notion", "agent": "notion", "cited": cited})
        return _json.loads(sse.split("data: ", 1)[1])

    assert done([{"provider": "handbook"}])["agent"] == "handbook"
    assert done([{"provider": "handbook"}, {"provider": "notion"}])["agent"] == "notion"


# -- an email note answered in Handbook ---------------------------------------------------

def _email_turn(org, asker, friend, workspace_id=None):
    cid = make_conversation(org, asker, workspace_id)
    add_turn(cid, org, QUESTION, "I couldn't find that.", meta={"source": "x", "ask_friend": True})
    from datetime import datetime, timezone

    assert claim_ask_friend(conversation_id=cid, org_id=org, user_id=asker, turn_index=0,
                            entry={"to_name": "Priya", "to_user_id": friend, "via": "email", "status": "sending",
                                   "at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    set_ask_friend_status(conversation_id=cid, org_id=org, user_id=asker, turn_index=0, status="sent")
    return cid


def test_an_email_note_answered_in_handbook_reaches_the_asker(client, world):
    cid = _email_turn(world["org"], world["admin"].id, world["friend"])
    page = client.get(f"/ask-friend/reply/{cid}/0", cookies=world["friend_c"]).json()
    assert page["question"] == QUESTION and not page["answered"]
    r = client.post(f"/ask-friend/reply/{cid}/0", json={"answer": "Ravi signs.", "share": False},
                    cookies=world["friend_c"])
    assert r.json() == {"answered": True, "shared": False}
    record = turn_meta(cid)["ask_friend_sent"]
    assert record["reply_text"] == "Ravi signs." and record["replied_at"] and "answer_id" not in record
    bell = client.get("/ask-friend/replies", cookies=world["asker_c"]).json()["items"]
    assert any(i["title"] == "Priya answered your question" for i in bell)
    again = client.post(f"/ask-friend/reply/{cid}/0", json={"answer": "x", "share": False},
                        cookies=world["friend_c"])
    assert again.status_code == 409                                   # once per note


def test_sharing_on_the_answer_page_goes_straight_to_review(client, world, monkeypatch):
    told = []
    monkeypatch.setattr(answers, "_tell_reviewers", lambda answer: told.append(answer.id))
    cid = _email_turn(world["org"], world["admin"].id, world["friend"])
    r = client.post(f"/ask-friend/reply/{cid}/0", json={"answer": "Ravi signs.", "share": True},
                    cookies=world["friend_c"])
    assert r.json()["shared"] is True
    aid = turn_meta(cid)["ask_friend_sent"]["answer_id"]
    row = answers.get(world["org"], aid)
    assert row.status == "awaiting_review" and row.answer == "Ravi signs." and told == [aid]
    client.post(f"/admin/answers/{aid}/approve", json={}, cookies=world["asker_c"])
    assert [d[0] for d in _handbook_docs(world["org"])] == [aid]


def test_only_the_colleague_and_only_an_email_note(client, world):
    cid = _email_turn(world["org"], world["admin"].id, world["friend"])
    assert client.get(f"/ask-friend/reply/{cid}/0", cookies=world["asker_c"]).status_code == 404
    assert client.post(f"/ask-friend/reply/{cid}/0", json={"answer": "x", "share": True},
                       cookies=world["asker_c"]).status_code == 404
    assert client.get(f"/ask-friend/reply/{world['cid']}/0", cookies=world["friend_c"]).status_code == 404  # Slack
    assert client.get("/ask-friend/reply/not-an-id/0", cookies=world["friend_c"]).status_code == 404


def test_the_email_links_the_answer_page(monkeypatch):
    from app.askfriend import deliver, service

    monkeypatch.setenv("FRONTEND_URL", "https://hb.example.com/")
    link = service._answer_link("c1", 2)
    assert link == "https://hb.example.com/reply/c1/2"
    assert link in deliver.email_text("Sana", "Hi", "Who signs?", link)
    assert "Answer in Handbook" in deliver.email_html("Sana", "Hi", "Who signs?", link)
    monkeypatch.delenv("FRONTEND_URL")
    assert service._answer_link("c1", 2) is None
    assert "Just reply" in deliver.email_text("Sana", "Hi", "Who signs?", None)
