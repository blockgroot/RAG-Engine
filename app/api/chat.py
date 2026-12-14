"""Chat routes: SSE answers, scoped conversations, and starter prompts.

The answering engine is ``chat_stream``; starters and suggestions are
``chat_starters``."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from ..agent.routing import (
    _connected_providers,
)
from ..config.settings import (
    RateLimitSettings,
)
from ..core.exceptions import AuthError
from ..llm import catalog, org_model
from ..memory import conversations as conversation_store
from ..security.rate_limit import limit_question
from ..workspaces import assert_member
from .chat_starters import (
    MAX_CHART_STARTERS,
    _combined_suggestions,
    _document_titles_for_scope,
    _github_repos_for_scope,
    _linear_titles_for_scope,
    _slack_channel_names_for_scope,
    _titles_for_scope_by_provider,
    chart_starters,
    upload_starters,
)
from .chat_stream import (
    AGENT_GITHUB,
    AGENT_GOOGLE,
    AGENT_LINEAR,
    AGENT_NOTION,
    AGENT_POLICY,
    AGENT_SLACK,
    MAX_QUESTION_CHARS,
    _conversation_belongs_to_scope,
    _in_a_slot,
    _is_uuid,
    _select_agent,
    _stream_answer,
    _upload_scope,
)
from .deps import (
    SessionClaims,
    get_session,
    viewer_for,
)
from .suggestions import (
    build_github_suggestions,
    build_linear_suggestions,
    build_policy_suggestions,
    build_slack_suggestions,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/chat", tags=["chat"])


@router.get("/usage")
def ai_usage(model: str | None = None, session: SessionClaims = Depends(get_session)):
    """How much of today's AI use is left on the key that answers ``model``,
    for the ring beside the model menu. Reads the limits; spends nothing."""
    from ..llm.own_model import selectable
    from ..security.rate_limit import usage

    if not selectable(session.org_id, session.user_id, model):
        model = None  # an id this person cannot pick: show the default's
    return usage(session.user_id, session.org_id, model)


@router.get("/uploads")
def uploads_status(session: SessionClaims = Depends(get_session)):
    """Whether file uploads are on (an object store is configured), so the
    chat hides its attach button instead of failing after the pick."""
    from ..attachments import store as attach_store

    return {"enabled": attach_store.uploads_enabled(), "message": attach_store.UPLOADS_OFF_MESSAGE}


@router.get("/models")
def list_models(session: SessionClaims = Depends(get_session)):
    """The models a member may pick, plus the default's identity.

    Session-gated: no free reconnaissance of the deployment's models. ``models``
    is empty when no selectable backend is configured, which hides the picker.
    """
    # Only models whose backend has credentials: otherwise the default would
    # answer under another model's label.
    from ..llm import build_llm_provider, own_model
    from ..llm.routed import COMPANY_PREFIX, handbook_model_on

    provider = build_llm_provider()
    backends = provider.configured_backends()
    # The default is labelled with the real model (from LLM_MODEL), not "Auto";
    # its VALUE stays ``catalog.AUTO``.
    from ..config.settings import LLMSettings

    default_model = LLMSettings.from_env().model
    # The default is already the first option; listing it again under its
    # catalog label would offer one model twice.
    models = [m for m in catalog.as_dicts(backends) if m["id"] != default_model]
    handbook = handbook_model_on()

    # "Use my own key everywhere": only their models; nothing else may answer.
    mine = own_model.own_in_use(session.org_id, session.user_id)
    if mine or not handbook:
        models = []  # Handbook's own models are not offered: only keys added here

    own = None if mine else org_model.get_org_model_summary(session.org_id)
    for model in own["models"] if own else []:
        models.append(
            {
                # The menu's "Company" section says whose key; the row is the
                # model as the provider names it, on one line. Prefixed: a
                # company model named like one of ours still runs on the
                # company's key (`routed.COMPANY_PREFIX`).
                "id": COMPANY_PREFIX + model,
                "label": model,
                "note": f"Configured by your admin ({own.get('preset_label') or 'custom'}).",
                "backend": "custom",
                # Not ours to judge: offered in Chart mode with a note.
                "charts": None,
            }
        )
    for model_id, model in zip(mine["ids"], mine["models"]) if mine else []:
        models.append(
            {
                "id": model_id,
                "label": model,  # shown in the "Your key" section
                "note": f"Your {mine.get('preset_label') or 'own'} key. No Handbook limits.",
                "backend": "own",
                "charts": None,
            }
        )
    # What the menu starts on: their own model when used everywhere, else the
    # company's first turned-on model, else Handbook's ("auto").
    company_first = own["models"][0] if own and own["models"] else None

    return {
        # False when Handbook's own model is not offered (off here, or their own
        # key is used everywhere): the menu has no "Default" option.
        "default_available": handbook and not mine,
        "preferred": (mine and mine["id"]) or (company_first and COMPANY_PREFIX + company_first)
        or catalog.AUTO,
        "default": catalog.AUTO,
        "default_label": getattr(catalog.get(default_model or ""), "label", None)
        or default_model or "Auto",
        # The default model builds charts; Chart mode always offers it.
        "default_charts": True,
        "models": models,
    }


def _known_conversation(conversation_id: str) -> None:
    """A malformed id (``/conversations/null``) is a 404, like one that isn't theirs."""
    if not _is_uuid(conversation_id):
        raise HTTPException(status_code=404, detail="No such conversation")


@router.get("/chart-starters")
def list_chart_starters(
    workspace_id: str | None = None,
    conversation_id: str | None = None,
    session: SessionClaims = Depends(get_session),
):
    """Chart mode's starter questions, from this scope's metrics and fields,
    led by the files this person uploaded to ``conversation_id``."""
    if workspace_id is not None:
        try:
            assert_member(workspace_id, session.org_id, session.user_id)
        except AuthError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
    from ..insights import attr_catalog, registry, scopes
    from ..insights import store as insights_store

    try:
        connected = _connected_providers(session.org_id, workspace_id)
    except Exception:  # noqa: BLE001 - starters are a convenience
        logger.warning("chart starters: could not list connections", exc_info=True)
        return {"questions": []}
    metrics = [
        m for p in sorted(connected) for m in registry.for_provider(p)
        if scopes.may_see_metric(m, role=session.role, workspace_id=workspace_id,
                                 org_id=session.org_id, user_id=session.user_id)
    ]
    try:
        fields = attr_catalog.by_metric(attr_catalog.discover_scope(
            org_id=session.org_id, workspace_id=workspace_id, viewer=viewer_for(session),
        ))
    except Exception:  # noqa: BLE001
        fields = None
    from_files: list[str] = []
    uploads = _upload_scope(conversation_id, session)
    if uploads is not None:
        from ..doctables.store import list_upload_tables

        try:
            from_files = upload_starters(
                list_upload_tables(org_id=session.org_id, uploads=uploads))
        except Exception:  # noqa: BLE001 - starters are a convenience
            logger.warning("chart starters: could not list uploaded tables", exc_info=True)
    viewer = viewer_for(session)
    try:
        recorded = insights_store.recorded_kinds(
            org_id=session.org_id, workspace_id=workspace_id, viewer=viewer)
    except Exception:  # noqa: BLE001 - starters are a convenience
        recorded = None
    try:
        from ..doctables.store import list_tables

        tables = list_tables(org_id=session.org_id, workspace_id=workspace_id,
                             viewer=viewer, limit=50)
    except Exception:  # noqa: BLE001
        tables = []
    questions = (from_files + chart_starters(metrics, fields, tables, recorded))[:MAX_CHART_STARTERS]
    return {"questions": questions}


@router.get("/suggestions")
def list_suggestions(
    agent: str | None = None,
    workspace_id: str | None = None,
    session: SessionClaims = Depends(get_session),
):
    """Starter questions from this scope's connected sources, for any member.

    Document chips come from ingested titles, Code chips from the stored repo
    list. No ``agent`` means every connected source, interleaved; ``agent``
    pins one source.
    """
    if workspace_id is not None:
        try:
            assert_member(workspace_id, session.org_id, session.user_id)
        except AuthError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    if not agent:
        return _combined_suggestions(session.org_id, workspace_id, session)

    requested = agent.strip().lower()
    # Chips are built from document titles, so they carry the same access
    # filter the answers do (see `_TITLE_ACCESS_SQL`).
    acl = viewer_for(session).acl()
    if requested == AGENT_GITHUB:
        repos = _github_repos_for_scope(session.org_id, workspace_id)
        return {"agent": AGENT_GITHUB, "questions": build_github_suggestions(repos)}

    if requested == AGENT_SLACK:
        channels = _slack_channel_names_for_scope(session.org_id, workspace_id)
        return {"agent": AGENT_SLACK, "questions": build_slack_suggestions(channels)}

    if requested == AGENT_LINEAR:
        titles = _linear_titles_for_scope(session.org_id, workspace_id, acl)
        return {"agent": AGENT_LINEAR, "questions": build_linear_suggestions(titles)}

    if requested == AGENT_NOTION:
        titles = _titles_for_scope_by_provider(session.org_id, workspace_id, "notion", acl)
        return {
            "agent": AGENT_NOTION,
            "questions": build_policy_suggestions(titles, workspace=workspace_id is not None),
        }

    if requested == AGENT_GOOGLE:
        titles = _titles_for_scope_by_provider(session.org_id, workspace_id, "google", acl)
        return {
            "agent": AGENT_GOOGLE,
            "questions": build_policy_suggestions(titles, workspace=workspace_id is not None),
        }

    titles = _document_titles_for_scope(session.org_id, workspace_id, acl)
    return {
        "agent": AGENT_POLICY,
        "questions": build_policy_suggestions(
            titles, workspace=workspace_id is not None
        ),
    }


@router.get("/conversations")
def list_conversations_route(
    workspace_id: str | None = None,
    session: SessionClaims = Depends(get_session),
):
    """This person's chats in this scope, all of them.

    Retention is the only limit: a display cap would strand a chat unreachable.
    """
    if workspace_id is not None:
        try:
            assert_member(workspace_id, session.org_id, session.user_id)
        except AuthError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    rows = conversation_store.list_conversations(
        org_id=session.org_id, user_id=session.user_id, workspace_id=workspace_id
    )
    return {
        "retention_days": conversation_store.DEFAULT_CONVERSATION_TTL_DAYS,
        "conversations": [
            {
                "id": r.id,
                "title": r.title,
                "turn_count": r.turn_count,
                "attachment_count": r.attachment_count,
                "created_at": r.created_at.isoformat(),
                "last_activity_at": r.last_activity_at.isoformat(),
                "pinned": r.pinned,
                "renamed": r.renamed,
            }
            for r in rows
        ],
    }


@router.get("/conversations/{conversation_id}")
def get_conversation_route(
    conversation_id: str,
    workspace_id: str | None = None,
    session: SessionClaims = Depends(get_session),
):
    """The full transcript.

    404 on nothing: not theirs and gone must look the same.
    """
    _known_conversation(conversation_id)
    turns = conversation_store.get_conversation_turns(
        conversation_id=conversation_id,
        org_id=session.org_id,
        user_id=session.user_id,
        workspace_id=workspace_id,
    )
    if not turns:
        raise HTTPException(status_code=404, detail="No such conversation")
    return {
        "conversation_id": conversation_id,
        "turns": [
            {
                "turn_index": t.turn_index,
                "question": t.question,
                "answer": t.answer,
                "created_at": t.created_at.isoformat(),
                "cited": t.cited,
                "chart": t.chart,
                "meta": t.meta,
            }
            for t in turns
        ],
    }


@router.delete("/conversations/{conversation_id}")
def delete_conversation_route(
    conversation_id: str,
    workspace_id: str | None = None,
    session: SessionClaims = Depends(get_session),
):
    """Delete a chat now; turns and attachments cascade."""
    _known_conversation(conversation_id)
    if not conversation_store.delete_conversation(
        conversation_id=conversation_id,
        org_id=session.org_id,
        user_id=session.user_id,
        workspace_id=workspace_id,
    ):
        raise HTTPException(status_code=404, detail="No such conversation")
    return {"deleted": True}


@router.patch("/conversations/{conversation_id}")
def update_conversation_route(
    conversation_id: str,
    body: dict,
    workspace_id: str | None = None,
    session: SessionClaims = Depends(get_session),
):
    """Rename (``title``; blank resets to the first question) or pin (``pinned``)."""
    _known_conversation(conversation_id)
    kwargs: dict = {}
    if "title" in body:
        if body["title"] is not None and not isinstance(body["title"], str):
            raise HTTPException(status_code=400, detail="title must be text")
        kwargs["title"] = body["title"]
    if "pinned" in body:
        if not isinstance(body["pinned"], bool):
            raise HTTPException(status_code=400, detail="pinned must be true or false")
        kwargs["pinned"] = body["pinned"]
    if not kwargs:
        raise HTTPException(status_code=400, detail="Nothing to change")
    if not conversation_store.update_conversation(
        conversation_id=conversation_id,
        org_id=session.org_id,
        user_id=session.user_id,
        workspace_id=workspace_id,
        **kwargs,
    ):
        raise HTTPException(status_code=404, detail="No such conversation")
    return {"updated": True}


@router.post("/conversations")
def create_conversation(
    body: dict | None = None,
    session: SessionClaims = Depends(get_session),
):
    workspace_id = (body or {}).get("workspace_id")
    if workspace_id is not None:
        try:
            assert_member(workspace_id, session.org_id, session.user_id)
        except AuthError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    if (body or {}).get("agent") == AGENT_GITHUB:
        raise HTTPException(
            status_code=400,
            detail="GitHub questions are answered standalone and do not use conversations.",
        )

    agent = _select_agent(workspace_id, (body or {}).get("agent"))
    if agent.pipeline.memory is None:
        raise HTTPException(status_code=503, detail="Conversation memory is not enabled")

    conversation_id = agent.pipeline.memory.create_conversation(
        session.org_id, workspace_id=workspace_id, user_id=session.user_id
    )
    return {"conversation_id": conversation_id}


@router.post("/stream")
def chat_stream(
    body: dict,
    session: SessionClaims = Depends(get_session),
):
    limit_question(session, body.get("model") if isinstance(body.get("model"), str) else None)

    question = (body.get("question") or "").strip()
    if not question:
        raise HTTPException(status_code=400, detail="A question is required")
    if len(question) > MAX_QUESTION_CHARS:
        raise HTTPException(
            status_code=400,
            detail=(
                f"That question is too long ({len(question)} characters, "
                f"limit {MAX_QUESTION_CHARS}). Ask it in a shorter form."
            ),
        )

    requested_agent = body.get("agent")
    # Validated before the stream starts: afterwards a raise is a truncated 200,
    # not a 400. The model string is untrusted input.
    model = body.get("model")
    from ..llm.own_model import selectable

    if not selectable(session.org_id, session.user_id, model):
        # Fails closed: an unknown id must never reach an outbound call.
        raise HTTPException(status_code=400, detail="Unknown model")

    workspace_id = body.get("workspace_id")
    if workspace_id is not None:
        try:
            assert_member(workspace_id, session.org_id, session.user_id)
        except AuthError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    conversation_id = body.get("conversation_id")
    if conversation_id is not None and not _conversation_belongs_to_scope(
        conversation_id, session.org_id, workspace_id, session.user_id
    ):
        raise HTTPException(status_code=404, detail="No such conversation for this organization")

    stream = _stream_answer(
        question,
        session.org_id,
        conversation_id,
        workspace_id=workspace_id,
        requested_agent=requested_agent,
        model=model,
        session=session,
        # Chat's Chart and Deep analysis toggles. Anything else is normal Ask.
        chart_mode=body.get("mode") == "chart",
        deep_mode=body.get("mode") in ("deep", "deep_extra"),
        extra_effort=body.get("mode") == "deep_extra",
    )
    stream = _in_a_slot(stream, RateLimitSettings.from_env(), session.user_id)
    return StreamingResponse(stream, media_type="text/event-stream")
