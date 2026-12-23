"""Answering a chat question: the SSE stream, agent choice, retries, memory and
the per-person answering slot. The route that starts it is ``chat.chat_stream``."""

from __future__ import annotations

import asyncio
import contextvars
import dataclasses
import functools
import json
import logging
import queue
import threading
import time
import uuid
from collections.abc import AsyncIterator, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from ..agent.github_agent import GitHubAgent
from ..agent.orchestration import INSIGHTS_KEY, build_agent_graph, route_agent_key
from ..agent.rag_pipeline_agent import RagPipelineAgent
from ..agent.routing import (
    _ROUTING_POOL,
    EMBEDDED_PROVIDERS,
    NOT_CHART_GAPS,
    _connected_providers,
    choose_agent,
    named_providers,
    refusal_retry,
)
from ..config.settings import (
    AttachmentSettings,
    GraphSettings,
    MemorySettings,
    RagSettings,
    RateLimitSettings,
    RequestBudgetSettings,
)
from ..core.exceptions import LLMProviderError, ProviderError
from ..db.connection import get_connection
from ..feedback import record_gap
from ..graph import plan as graph_plan
from ..guard.live import ATTACHMENT_WARNING, is_flagged, watch_question
from ..insights.resolve import spec_to_dict
from ..livetools import (
    LiveRequest,
    current_live_request,
    reset_live_request,
    use_live_request,
)
from ..llm import org_model
from ..llm.openai_provider import start_call_cap
from ..llm.routed import answering_model, selected_model, use_model
from ..memory import conversations as conversation_store
from ..memory import personal as personal_memory
from ..rag import progress
from ..rag import reshape as reshape_answers
from ..rag.deep import reset_deep_read, use_deep_read
from ..rag import check_memo
from ..rag.check_memo import close_check_memo, open_check_memo
from ..rag.request_budget import watch_abandon
from ..security.ai_spend import charge_to
from ..security.rate_limit import give_back_place, take_place
from .deps import (
    SessionClaims,
    get_drive_agent,
    get_github_agent,
    get_insights_agent,
    get_linear_agent,
    get_notion_agent,
    get_policy_agent,
    get_slack_agent,
    get_workspace_agent,
    viewer_for,
)

logger = logging.getLogger(__name__)


def _is_own_model(org_id: str, model: str | None) -> bool:
    """True only for one of THIS org's offered model ids."""
    return org_model.offers(org_id, model)


AGENT_GITHUB = "github"


AGENT_POLICY = "policy"


AGENT_SLACK = "slack"


AGENT_LINEAR = "linear"


AGENT_NOTION = "notion"


AGENT_GOOGLE = "google"


MAX_QUESTION_CHARS = 4000


def _select_agent(
    workspace_id: str | None,
    requested_agent: str | None = None,
) -> RagPipelineAgent | GitHubAgent:
    """Resolve the concrete agent object for conversation creation."""
    key = route_agent_key(workspace_id, requested_agent)
    return _agent_getters()[key]()


def _agent_getters() -> dict[str, RagPipelineAgent | GitHubAgent]:
    """Build the shared routing table lazily so tests can monkeypatch getters."""
    return {
        AGENT_GITHUB: get_github_agent,
        AGENT_SLACK: get_slack_agent,
        AGENT_LINEAR: get_linear_agent,
        AGENT_NOTION: get_notion_agent,
        AGENT_GOOGLE: get_drive_agent,
        "insights": get_insights_agent,
        "workspace": get_workspace_agent,
        AGENT_POLICY: get_policy_agent,
    }


def _agent_graph():
    """Build the routing graph fresh so tests see monkeypatched getters."""
    return build_agent_graph(_agent_getters())


def _is_uuid(value) -> bool:
    try:
        uuid.UUID(str(value))
    except ValueError:
        return False
    return True


def _conversation_belongs_to_scope(
    conversation_id: str, org_id: str, workspace_id: str | None, user_id: str
) -> bool:
    """A client-supplied conversation id must match org, workspace AND owner.

    The owner check makes a conversation personal. A NULL ``user_id`` (rows from
    before the column) stays resumable in scope: no owner can be invented.
    A malformed id belongs to nothing (404 for the caller, never a database error).
    """
    if not _is_uuid(conversation_id):
        return False
    with get_connection() as conn:
        row = conn.execute(
            "SELECT 1 FROM conversations WHERE id = %s AND org_id = %s "
            "AND workspace_id IS NOT DISTINCT FROM %s "
            "AND (user_id IS NULL OR user_id = %s)",
            (conversation_id, org_id, workspace_id, user_id),
        ).fetchone()
    return row is not None


def _model_cannot(text: str) -> bool:
    """A provider's 400/404 naming the model or a request field: the model
    picked cannot do this, which another model can. Not a retry."""
    return (("error code: 400" in text or "error code: 404" in text or "error code: 422" in text)
            and any(w in text for w in ("tool", "function", "response_format", "json", "model",
                                         "not supported", "unsupported", "does not exist")))


def _user_facing_llm_error(exc: BaseException) -> str:
    """Map provider failures to a short, non-technical chat message."""
    text = str(exc).lower()
    cause = getattr(exc, "cause", None)
    if cause is not None:
        text = f"{text} {cause}".lower()
    if "429" in text or "rate limit" in text or "exhausted" in text:
        return (
            "I'm getting a lot of requests right now and couldn't finish that "
            "answer. Please wait a moment and try again."
        )
    if "timeout" in text:
        return "That took too long to answer. Please try again."
    if _model_cannot(text):
        return ("This model couldn't do that: it may not support this mode (charts or tools) "
                "or isn't available on its key. Pick another model in the model menu.")
    return "I couldn't reach the answer service just now. Please try again shortly."


def _deep_would_help(result, attached: list[tuple[str, str, bool]] | None = None) -> bool:
    """A normal-Ask answer that Deep analysis could make more complete.

    Only when there is more to read: a long upload, or gate-passing documents
    behind a refusal, a partial answer or a wide read. Not after a gate miss
    or a withheld document.
    """
    if result.access_restricted or getattr(result, "choices", None):
        return False   # an ask-back waits for the asker's pick, not a deeper read
    size = sum(len(text) for _, text, _ in attached or [])
    if size > AttachmentSettings.from_env().inline_char_budget:
        return True
    if result.top_score is None or result.top_score < RagSettings.from_env().similarity_threshold:
        return False
    if not result.grounded or getattr(result, "wide_read", False):
        return True
    # A partial answer ends with a "Not covered:" line (the partial rule in
    # app/rag/prompts.py): answered, but the rest may be deeper in the documents.
    return any(line.strip().startswith("Not covered:")
               for line in (getattr(result, "answer", "") or "").splitlines())


#: Shown instead of "I don't know" when the material is there but Ask read
#: too little. Still a refusal, and still a recorded gap.
DEEP_SUGGESTION = (
    "I found related material, but the parts I read don't answer this. "
    "Try Deep analysis to read it more fully, or Ask a friend who may know."
)


def _small_talk(result, decision, org_id: str, workspace_id: str | None, question: str, chart_mode: bool):
    """The result answered as conversation ("hi", "what can you do?"), or None.
    Only a refusal (at the gate, or by the answer prompt: "hi" can clear the gate
    against a loosely similar page), outside Chart mode, never one withheld for
    access: those keep their refusal (``rag.small_talk``)."""
    if (getattr(result, "grounded", True) or getattr(result, "access_restricted", False)
            or getattr(result, "live_withheld", False) or chart_mode
            or getattr(decision, "reason", None) in NOT_CHART_GAPS):
        return None
    from ..agent.routing import _connected_providers
    from ..rag.access_notice import _PROVIDER_LABELS
    from ..rag.small_talk import conversation_reply

    try:
        tools = sorted(_PROVIDER_LABELS.get(p, p) for p in _connected_providers(org_id, workspace_id))
    except Exception:  # noqa: BLE001 - the tool names only help the reply
        tools = []
    reply = conversation_reply(question, tools)
    if reply is None:
        return None
    names = {f.name for f in dataclasses.fields(result)}
    change = {"answer": reply, "source": "chat", "citations": [], "cited": []}
    return dataclasses.replace(result, **{k: v for k, v in change.items() if k in names})


def _save_small_talk(org_id: str, conversation_id: str | None, question: str,
                     refused: str, reply: str) -> None:
    """The pipeline saved the refusal; the chat keeps the reply instead."""
    if not conversation_id:
        return
    _drop_refusal_turn(org_id, conversation_id, question, refused)
    try:
        from ..memory import build_conversation_store

        build_conversation_store().append_turn(conversation_id, question, reply)
    except Exception:  # noqa: BLE001 - the reply is still shown; losing the save is not fatal
        logger.warning("could not save the small-talk turn", exc_info=True)


def _shown_answer(result, deep_hint: bool) -> str:
    return DEEP_SUGGESTION if deep_hint and not result.grounded else result.answer


_PROGRESS_END = object()


def _with_progress(body) -> Iterator[str]:
    """Run ``body`` in a worker and stream its progress lines meanwhile.

    The worker runs in a COPY of this context, so the selections set above reach it.
    """
    out: queue.Queue = queue.Queue()

    def run() -> None:
        progress.use_progress(lambda text: out.put(_sse_event("status", text)))
        try:
            for event in body():
                out.put(event)
        except BaseException as exc:  # noqa: BLE001 -- re-raised on the stream side
            out.put(exc)
        finally:
            out.put(_PROGRESS_END)

    # ponytail: a client that disconnects leaves the worker to finish its one
    # answer; add a cancel flag if abandoned answers ever cost real quota.
    threading.Thread(target=contextvars.copy_context().run, args=(run,), daemon=True).start()
    while (item := out.get()) is not _PROGRESS_END:
        if isinstance(item, BaseException):
            raise item
        yield item


def _sse_event(event: str, data: dict | str) -> str:
    payload = json.dumps(data)
    return f"event: {event}\ndata: {payload}\n\n"


# How often a waiting answer asks again for a shared place.
_PLACE_POLL_SECONDS = 0.25


_PERSON_BUSY = (
    "You already have {n} answers being written. Please wait for one to finish."
)


#: ``next()``'s default: the answer stream has no more events.
_STREAM_END = object()


#: A silent step sends an SSE comment this often (``frontend/lib/sse.ts`` waits
#: ``STREAM_IDLE_MS`` for any bytes before calling the line dead).
KEEPALIVE_SECONDS = 15


_KEEPALIVE = ": keepalive\n\n"


_ANSWER_POOL: ThreadPoolExecutor | None = None


def _answer_pool() -> ThreadPoolExecutor:
    """The threads answer steps run on, never asyncio's default pool.

    A step holds its thread for the whole model call. The default pool is small
    (CPUs + 4) and also runs ``take_place``, so answers waiting on the model could
    hold every thread and a new question could not even take its place. Sized to
    the shared cap: no more answers than that run in one process.
    """
    global _ANSWER_POOL
    if _ANSWER_POOL is None:
        size = max(1, RateLimitSettings.from_env().chat_max_concurrent)
        _ANSWER_POOL = ThreadPoolExecutor(max_workers=size, thread_name_prefix="answer-step")
    return _ANSWER_POOL


async def _in_a_slot(
    stream: Iterator[str], settings: RateLimitSettings, user_id: str
) -> AsyncIterator[str]:
    """Cap answers written at once: per person and for everyone (``take_place``).

    Without the shared cap a burst got 429s from outside APIs. Taken inside the
    stream so a client that leaves gives it back. Over your own cap is refused
    at once; a shared waiter is told, and told "busy" past the limit. Waits on
    the event loop: blocking threads starved every sync endpoint.
    """
    mine_key = f"answers:user:{user_id}"
    mine = await asyncio.to_thread(
        take_place, mine_key, settings.chat_max_concurrent_per_person, settings
    )
    if mine is None:
        yield _sse_event(
            "error", {"message": _PERSON_BUSY.format(n=settings.chat_max_concurrent_per_person)}
        )
        return
    shared = None
    try:
        shared = await asyncio.to_thread(
            take_place, "answers:all", settings.chat_max_concurrent, settings
        )
        if shared is None:
            yield _sse_event("status", "Many people are asking right now, waiting for a free slot…")
            loop = asyncio.get_running_loop()
            deadline = loop.time() + settings.chat_queue_wait_seconds
            while shared is None:
                if loop.time() >= deadline:
                    yield _sse_event(
                        "error",
                        {"message": "Many people are asking right now. Please try again in a moment."},
                    )
                    return
                await asyncio.sleep(_PLACE_POLL_SECONDS)
                shared = await asyncio.to_thread(
                    take_place, "answers:all", settings.chat_max_concurrent, settings,
                    log_refusal=False,
                )
        abandoned = watch_abandon()
        start_call_cap(RequestBudgetSettings.from_env().max_model_calls)
        while True:
            # One step at a time in a worker thread. On a disconnect the await is
            # cancelled but the thread is not: that step's work goes on. So the
            # budget is emptied (optional stages skip) and the places are held
            # until the step really ends, or the cap undercounted live work.
            # In a copy of this context, as asyncio.to_thread does.
            in_flight = asyncio.get_running_loop().run_in_executor(
                _answer_pool(),
                functools.partial(contextvars.copy_context().run, next, stream, _STREAM_END),
            )
            try:
                while True:
                    try:
                        event = await asyncio.wait_for(
                            asyncio.shield(in_flight), timeout=KEEPALIVE_SECONDS)
                        break
                    except asyncio.TimeoutError:
                        # A silent step (one long model call) still shows the line
                        # is alive, so the browser's idle timeout and any proxy
                        # tell a slow answer from a dead connection.
                        yield _KEEPALIVE
            except (asyncio.CancelledError, GeneratorExit):
                # Cancelled at an await, or closed at a keepalive's yield.
                abandoned.set()
                held = (shared, mine)
                shared = mine = None  # the finally below must not free them now

                def _free(_done, held=held):
                    give_back_place("answers:all", held[0], settings)
                    give_back_place(mine_key, held[1], settings)

                in_flight.add_done_callback(_free)
                raise
            if event is _STREAM_END:
                break
            yield event
    finally:
        # Given back without awaiting: this also runs when the client leaves
        # and the task is cancelled. Each is one quick call (or a no-op). A step
        # still running after a disconnect frees them itself (above).
        give_back_place("answers:all", shared, settings)
        give_back_place(mine_key, mine, settings)


def _shown_live(result) -> list[dict]:
    """The live reads the answer cites, once per provider (an uncited one earns no chip)."""
    cited = {c.get("document_id") for c in (getattr(result, "cited", None) or [])}
    shown: list[dict] = []
    seen: set[str] = set()
    for read in getattr(result, "live_sources", None) or []:
        doc = read.get("document_id")
        provider = read.get("provider")
        if (doc is not None and doc not in cited) or provider in seen:
            continue
        seen.add(provider)
        shown.append({"provider": provider, "fetched_at": read.get("fetched_at")})
    return shown


def _choices(question: str, result) -> list[dict]:
    """Each value offered, as the question re-asked with it: a chart refusal's
    value in place of the asker's word, an answer's ask-back (Mode Q, no word)
    added after the question. The re-ask is their own words but that one
    value, so it runs the whole path again (nothing reused). A chart word not
    found in the question as typed offers nothing: no guessed rewrite."""
    choices = getattr(result, "choices", None) or ()
    typed = (getattr(result, "choice_typed", None) or "").strip()
    if choices and not typed:
        return [{"label": value, "ask": f"{question.rstrip(' ?')}: {value}"} for value in choices]
    at = question.lower().find(typed.lower()) if typed else -1
    if at < 0:
        return []
    return [{"label": value, "ask": f"{question[:at]}{value}{question[at + len(typed):]}"}
            for value in getattr(result, "choices", None) or ()]


def _done_event(conversation_id: str | None, question: str, payload: dict) -> str:
    """The ``done`` event, and who answered saved on the turn it closes.

    So a reopened chat keeps its provenance. Never raises: losing the label
    must not lose the answer.
    """
    cited = payload.get("cited") or []
    if payload.get("grounded") and cited and all(
            isinstance(c, dict) and c.get("provider") == "handbook" for c in cited):
        # Answered from saved colleague answers only: credit them, not the routed tool.
        payload = {**payload, "source": "handbook", "agent": "handbook", "connected_providers": None}
    if payload.get("source") == "chat":   # small talk: Handbook itself, no tool
        payload = {**payload, "agent": "chat"}
    if conversation_id:
        try:
            turn_index = conversation_store.set_last_turn_meta(
                conversation_id, question, conversation_store.meta_for_storage(payload)
            )
            if turn_index is not None:
                payload = {**payload, "turn_index": turn_index}
        except Exception:  # noqa: BLE001 - see docstring
            logger.warning("could not label the turn", exc_info=True)
    return _sse_event("done", payload)


def _answering_model() -> str | None:
    """The model that produced this answer.

    The endpoint's ``response.model`` when given (true under fallback), else the
    selection. ``None`` on the default path: nothing to disclose.
    """
    return answering_model() or selected_model()


def _upload_scope(conversation_id: str | None, session: SessionClaims | None):
    """Whose uploads Chart mode may chart: this person, this chat. The
    conversation was already checked as theirs by the route."""
    if conversation_id is None or session is None or not session.user_id:
        return None
    from ..doctables.store import UploadScope

    return UploadScope(conversation_id=conversation_id, user_id=session.user_id)


def _conversation_attachments(
    org_id: str, conversation_id: str | None, session: SessionClaims | None
) -> list[tuple[str, str, bool]]:
    """``(filename, text, truncated)`` for this chat's files, oldest first.

    Never raises: a failed read degrades to answering from the corpus.
    """
    if conversation_id is None or session is None:
        return []
    try:
        from ..attachments import load_attachment_texts

        # A flagged file (enforce mode) leads with a warning, so every path
        # that quotes it -- inline, paged, head-only -- carries it too.
        return [
            (a.filename, (ATTACHMENT_WARNING if is_flagged(a.injection_score) else "")
             + (a.content or ""), a.truncated)
            for a in load_attachment_texts(
                org_id=org_id,
                conversation_id=conversation_id,
                user_id=session.user_id,
            )
        ]
    except Exception:  # noqa: BLE001
        logger.warning("Chat: could not load attachments", exc_info=True)
        return []


def _stream_attachment_answer(
    question: str,
    attached: list[tuple[str, str, bool]],
    org_id: str,
    conversation_id: str | None,
    workspace_id: str | None,
    decision,
    session: SessionClaims | None = None,
    deep_mode: bool = False,
) -> Iterator[str]:
    """Answer from the attached files AND the routed source's corpus.

    The routed pipeline runs unchanged (gate, strict prompt, audit); each file
    is in the prompt behind its own "Attached file:" line. Files live on the
    conversation, so they must not replace retrieval for later questions. An
    agent with no corpus (GitHub, Insights) answers from the files alone.
    """
    names = ", ".join(name for name, _, _ in attached)
    agent = _agent_getters().get(decision.agent_key, lambda: None)()
    pipeline = getattr(agent, "pipeline", None)

    try:
        if pipeline is None:
            # GitHub/Insights: live reads and SQL, no chunks to retrieve. The
            # attachment is still the thing in front of the asker.
            result = _agent_getters()[AGENT_POLICY]().pipeline.answer_from_attachments(
                question, attached, org_id=org_id, conversation_id=conversation_id
            )
            reason = f"answered from attached file(s): {names}"
            agent_key = "attachment"
        else:
            result = pipeline.answer(
                question,
                org_id,
                conversation_id=conversation_id,
                workspace_id=workspace_id,
                attachments=attached,
                viewer=viewer_for(session),
            )
            reason = f"{decision.reason} · with attached file(s): {names}"
            agent_key = decision.agent_key
    except ProviderError as exc:
        logger.warning("Chat attachment failure: %s", exc, exc_info=True)
        yield _sse_event("error", {"message": _user_facing_llm_error(exc)})
        return

    response = RagPipelineAgent._to_response(result)
    deep_hint = not deep_mode and _deep_would_help(response, attached)
    shown = _shown_answer(response, deep_hint)
    yield _sse_event("token", shown)

    # Ask a friend is offered exactly where a gap is recorded: a missing document,
    # never a withheld one or a chart refusal.
    ask_friend = False
    if not response.grounded and not response.access_restricted and not getattr(response, "live_withheld", False):
        ask_friend = True
        record_gap(
            org_id=org_id,
            question=question,
            resolved_question=response.resolved_question,
            answer=response.answer,
            workspace_id=workspace_id,
            user_id=session.user_id if session else None,
            conversation_id=conversation_id,
            agent=agent_key,
            gate_score=response.top_score,
        )

    yield _done_event(
        conversation_id,
        question,
        {
            "answer": shown,
            "grounded": response.grounded,
            "source": response.source,
            "citations": [
                {"content": c.content, "reference": c.reference, "score": c.score}
                for c in response.citations
            ],
            "resolved_question": response.resolved_question,
            "latency_ms": response.latency_ms,
            "agent": agent_key,
            # Names the routed source AND the files, because with both in one
            # prompt "where did this come from?" has two answers.
            "routing_reason": reason,
            # The files in this prompt, so the pill does not credit only the routed agent.
            "attachments": [name for name, _, _ in attached],
            "model": _answering_model(),
            "chart": None,
            "chart_period": None,
            "live_sources": _shown_live(response),
            # The documents behind the answer's [n] markers; the UI draws a
            # chip only for a number listed here and strips the rest.
            "cited": list(getattr(response, "cited", None) or []),
            "choices": _choices(question, response),
            "deep_hint": deep_hint,
            "ask_friend": ask_friend,
            # A private GitHub repository was hidden: offer the Account page.
            "github_link_hint": bool(getattr(response, "github_link_hint", False)),
        },
    )


def _last_turn(
    org_id: str,
    conversation_id: str | None,
    workspace_id: str | None,
    session: SessionClaims | None,
):
    """The last turn of this person's conversation, or None; never raises."""
    if not conversation_id or session is None:
        return None
    try:
        turns = conversation_store.get_conversation_turns(
            conversation_id=conversation_id,
            org_id=org_id,
            user_id=session.user_id,
            workspace_id=workspace_id,
        )
    except Exception:  # noqa: BLE001
        logger.warning("could not read the previous turn for routing", exc_info=True)
        return None
    return turns[-1] if turns else None


def _stream_reshape(question, last, rewritten, org_id, conversation_id, decision,
                    memory_turn, started) -> Iterator[str]:
    """Stream and save a reshaped last answer (``rag/reshape.py``): no search ran."""
    answer, cited = rewritten
    if conversation_id:
        try:
            from ..memory import build_conversation_store

            build_conversation_store().append_turn(conversation_id, question, answer, cited)
        except Exception:  # noqa: BLE001 - the answer exists; losing the save is the old bug
            logger.warning("could not save the reshaped turn", exc_info=True)
    yield _sse_event("token", answer)
    yield _done_event(conversation_id, question, {
        "answer": answer,
        "grounded": True,
        "source": (last.meta or {}).get("source") or "policy",
        "citations": [],
        "resolved_question": question,
        "latency_ms": int((time.perf_counter() - started) * 1000),
        "agent": decision.agent_key,
        "routing_reason": decision.reason,
        "connected_providers": None,
        "model": _answering_model(),
        "chart": None,
        "chart_period": None,
        "live_sources": [],
        "cited": cited,
        "ask_hint": False,
        "chart_hint": False,
        "deep_hint": False,
        "github_link_hint": False,
        "remembered": _remembered(memory_turn),
    })


def _start_graph_plan(org_id, workspace_id, question, session, viewer=None):
    """Start this question's graph walk on the routing pool, or return None.

    Needs a real viewer: no session, no graph.
    """
    if session is None:
        return None
    try:
        settings = GraphSettings.from_env()
        if not settings.retrieval_enabled:
            return None
        viewer = viewer if viewer is not None else viewer_for(session)
        return _ROUTING_POOL.submit(
            contextvars.copy_context().run,
            graph_plan.build_plan,
            org_id,
            workspace_id,
            question,
            viewer,
            settings=settings,
        )
    except Exception:  # noqa: BLE001 - the graph may only ever add
        logger.warning("graph plan not started", exc_info=True)
        return None


#: How long the chat edge waits for a plan still being built after routing.
#: Past it, retrieval simply walks on its own, exactly as it did before plans.
_GRAPH_PLAN_WAIT_SECONDS = 1.5


def _graph_plan_result(future):
    if future is None:
        return None
    try:
        return future.result(timeout=_GRAPH_PLAN_WAIT_SECONDS)
    except Exception:  # noqa: BLE001 - slow or failed: the answer goes on without it
        logger.info("graph plan not ready; continuing without it")
        return None


def _named_connected_tools(question: str, org_id: str, workspace_id: str | None) -> set[str]:
    """Every indexed tool the question NAMES that is connected in this scope.

    Not limited to what the graph reached; only connected tools, so the pill
    never claims one that contributed nothing.
    """
    named = named_providers(question, EMBEDDED_PROVIDERS)
    if not named:
        return set()
    try:
        return named & _connected_providers(org_id, workspace_id)
    except Exception:  # noqa: BLE001 - a named tool may only ever add
        logger.warning("could not read connections for a named tool", exc_info=True)
        return set()


def _graph_connected_enabled() -> bool:
    try:
        return GraphSettings.from_env().connected_enabled
    except Exception:  # noqa: BLE001
        return False


#: Values written under a counted answer; the chart beside it has the rest.
_COUNTED_LINES = 12


def _counted_answer(result) -> str:
    """A count asked in Ask, answered by SQL as a chart with its numbers written out.

    Every value is the chart's own (``describe.format_value``).
    """
    from ..chartrender.matplotlib_renderer import format_bucket
    from ..insights.describe import format_value

    chart = getattr(result, "chart", None)
    points = (chart or {}).get("points") if isinstance(chart, dict) else None
    if not points:
        return result.answer
    period = getattr(result, "chart_period", None) or "month"
    lines = []
    for point in points[:_COUNTED_LINES]:
        when = format_bucket(point["bucket"], period) if point.get("bucket") else ""
        label = " · ".join(str(p) for p in (point.get("group"), point.get("series"), when) if p)
        if label and point.get("value") is not None:
            lines.append(f"- {label}: {format_value(point['value'], chart.get('unit') or '')}")
    more = [f"- …and {len(points) - _COUNTED_LINES} more in the chart"] \
        if len(points) > _COUNTED_LINES else []
    if lines and len(points) > 1 and chart.get("measure") in ("count", "sum"):
        # "How many interviews?" asked for ONE number: a small model read the
        # three months off the list and never added them up.
        total = sum(float(p["value"]) for p in points if p.get("value") is not None)
        more.append(f"- Total: {format_value(total, chart.get('unit') or '')}")
    return "\n".join([result.answer, "", *lines, *more]) if lines else result.answer


def _refusal_retry(decision, plan, org_id: str, workspace_id: str | None):
    """``(decision, plan, tools)`` for asking a refusal once more, elsewhere
    (``routing.refusal_retry``), or ``None``. The retried tools' own searches
    join, so no graph is needed. One retry, never a loop; Slack runs it too."""
    retry = refusal_retry(decision) if _graph_connected_enabled() else None
    if retry is None:
        return None
    agent, also = retry
    base = plan if plan is not None else graph_plan.GraphPlan(org_id, workspace_id)
    return (dataclasses.replace(decision, agent_key=agent),
            base.connected({agent} | also, search=also), {agent} | also)


def _invoke_with_plan(graph_input: dict, plan, worked: tuple = ()):
    """Run the agent graph with ``plan`` as this request's graph plan, and
    ``worked`` (``insights.table_answers``) as its worked-out figures."""
    from ..insights.table_answers import reset_answers, use_answers

    token = graph_plan.use_plan(plan)
    figures = use_answers(worked)
    try:
        return _agent_graph().invoke(graph_input)["response"]
    finally:
        reset_answers(figures)
        graph_plan.reset_plan(token)


def _keep_standalone_turn(
    agent_key: str,
    conversation_id: str | None,
    question: str,
    answer: str,
    cited: list | None = None,
    chart: dict | None = None,
) -> None:
    """Save a turn for an agent outside ``RagPipeline`` (GitHub, charts).

    Otherwise the chat vanishes from history on reload. Never drops the answer.
    """
    if agent_key not in ("github", "insights") or not conversation_id or not (answer or "").strip():
        return
    try:
        from ..memory import build_conversation_store

        store = build_conversation_store()
        params = store.append_turn.__code__.co_varnames
        if "chart" in params:
            # The chart is saved with the turn, so a reopened chat shows it
            # again instead of the text alone.
            store.append_turn(conversation_id, question, answer, cited or None, chart)
        elif "cited" in params:
            store.append_turn(conversation_id, question, answer, cited or None)
        else:
            store.append_turn(conversation_id, question, answer)
    except Exception:  # noqa: BLE001 - the answer already exists; losing the save is the old bug
        logger.warning("could not save %s turn", agent_key, exc_info=True)


def _drop_refusal_turn(org_id, conversation_id, question, answer) -> None:
    if not conversation_id:
        return
    try:
        conversation_store.delete_last_turn_if(
            conversation_id=conversation_id, org_id=org_id, question=question, answer=answer
        )
    except Exception:  # noqa: BLE001 - a duplicate turn beats a failed answer
        logger.warning("could not drop the refused turn", exc_info=True)


def _stream_answer(
    question: str,
    org_id: str,
    conversation_id: str | None,
    workspace_id: str | None = None,
    requested_agent: str | None = None,
    model: str | None = None,
    session: SessionClaims | None = None,
    chart_mode: bool = False,
    deep_mode: bool = False,
    extra_effort: bool = False,
) -> Iterator[str]:
    # Who is asking, for live reads (app/livetools). Set inside the generator,
    # like `use_model`.
    live_token = use_live_request(
        LiveRequest(
            org_id=org_id,
            workspace_id=workspace_id,
            user_id=session.user_id if session else None,
            conversation_id=conversation_id,
        )
    )
    # Personal memory shapes how the question is read; only the question is read
    # for new facts.
    # Ask's question check also answers the pipeline's small questions for this
    # request ("about the whole space?", the rewrite, the split, new facts).
    scope_token = open_check_memo()
    facts, memory_turn = _start_personal_memory(question, org_id, conversation_id, session)
    facts_token = personal_memory.use_asker_facts(tuple((f.kind, f.text) for f in facts))
    _note_follow_up(question, conversation_id)
    deep_token = use_deep_read(deep_mode, extra=extra_effort)
    try:
        yield from _with_progress(lambda: _stream_answer_body(
            question, org_id, conversation_id, workspace_id, requested_agent,
            model, session, memory_turn, chart_mode=chart_mode, deep_mode=deep_mode,
        ))
    finally:
        # Starlette may close the generator from another copied context, where
        # the token is not valid; there the copy dies with the call anyway.
        for reset, token in ((reset_live_request, live_token),
                             (personal_memory.reset_asker_facts, facts_token),
                             (reset_deep_read, deep_token),
                             (close_check_memo, scope_token)):
            try:
                reset(token)
            except ValueError:
                pass


#: Extraction runs beside the answer; the answer waits at most this long
#: for it before `done`, so "Remembered: ..." can be shown in the moment.
_MEMORY_GRACE_SECONDS = 1.5


_MEMORY_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="personal-memory")


@dataclass
class _MemoryTurn:
    org_id: str
    user_id: str
    #: Facts saved earlier but never shown (their extraction outlived the
    #: grace period): announced on THIS answer, so saving is never silent.
    pending: list
    future: object | None = None
    #: ``(question, conversation_id, known facts)`` when the question is read.
    read: tuple | None = None


def _start_personal_memory(question, org_id, conversation_id, session):
    """``(facts, turn|None)``. Never raises; off => ``([], None)``."""
    user_id = session.user_id if session else None
    try:
        if not personal_memory.is_active(org_id, user_id):
            return [], None
        facts = personal_memory.list_facts(org_id, user_id)
    except Exception:  # noqa: BLE001 - memory may only ever add
        logger.warning("personal memory unavailable", exc_info=True)
        return [], None
    turn = _MemoryTurn(org_id, user_id, pending=[f for f in facts if not f.announced])
    if conversation_id and personal_memory.worth_reading(question):
        # Read by Ask's question check when it runs (`_read_facts`, after routing).
        turn.read = (question, conversation_id, tuple(f.text for f in facts))
        check_memo.note(check_memo.FACTS_WANTED, question, turn.read[2])
    return facts, turn


def _read_facts(turn) -> None:
    """Save the facts Ask's question check found in the question, or read the
    question with its own call when the check did not run. Never raises."""
    if turn is None or turn.read is None or turn.future is not None:
        return
    question, conversation_id, known = turn.read
    raw = check_memo.recall(check_memo.FACTS, question)
    try:
        if raw is not None:
            turn.future = _MEMORY_POOL.submit(
                personal_memory.remember_checked, raw, org_id=turn.org_id,
                user_id=turn.user_id, conversation_id=conversation_id, known=known)
        else:
            turn.future = _MEMORY_POOL.submit(
                personal_memory.remember_from_question, question, org_id=turn.org_id,
                user_id=turn.user_id, conversation_id=conversation_id, known=known)
    except Exception:  # noqa: BLE001 - memory may only ever add
        logger.warning("personal memory: could not start", exc_info=True)


def _note_follow_up(question: str, conversation_id: str | None) -> None:
    """What the pipeline's follow-up rewrite would read, so Ask's question check
    writes the rewrite in its own call. Turns not yet folded into the summary are
    read verbatim (``get_context``), so nothing is missing. Never raises."""
    if not conversation_id:
        return
    try:
        from ..memory import build_conversation_store

        context = build_conversation_store().get_context(
            conversation_id, MemorySettings.from_env().recent_turns)
    except Exception:  # noqa: BLE001 - the pipeline rewrites with its own call
        logger.warning("could not read the conversation for the question check", exc_info=True)
        return
    asker = personal_memory.current_asker_context()
    if context.is_empty() and not asker:
        return  # the pipeline would not rewrite either
    check_memo.note(check_memo.CONVERSATION, question, check_memo.FollowUp(
        context.summary, [(t.question, t.answer) for t in context.recent_turns], asker))


def _remembered(turn) -> list[dict]:
    """Facts to show as "Remembered: ... · Undo": any saved earlier but never
    shown, plus this question's if extraction finished within the grace. A
    slower one stays unannounced and appears on the NEXT answer."""
    if turn is None:
        return []
    _read_facts(turn)  # a path that never routed still reads the question
    facts = list(turn.pending)
    if turn.future is not None:
        try:
            facts += list(turn.future.result(timeout=_MEMORY_GRACE_SECONDS))
        except Exception:  # noqa: BLE001 - includes the timeout
            pass
    try:
        personal_memory.mark_announced(turn.org_id, turn.user_id, [f.id for f in facts])
    except Exception:  # noqa: BLE001 - shown twice beats not shown
        logger.warning("could not mark memory announced", exc_info=True)
    return [{"id": f.id, "text": f.text} for f in facts]


def _stream_answer_body(
    question: str,
    org_id: str,
    conversation_id: str | None,
    workspace_id: str | None,
    requested_agent: str | None,
    model: str | None,
    session: SessionClaims | None,
    memory_turn=None,
    chart_mode: bool = False,
    deep_mode: bool = False,
) -> Iterator[str]:
    # Set inside the generator: Starlette runs it in a threadpool, so a ContextVar
    # set in the route may not reach it, and a pooled thread must not leak it.
    use_model(model, org_id=org_id)
    # Who pays for this answer's model calls, for the same reason.
    charge_to(session.user_id if session else None, org_id)
    # Logged, never refused (see guard/live.py for the measured reason).
    watch_question(question)


    # Attachments ride along with the routed source (`_stream_attachment_answer`);
    # they no longer replace routing.
    attached = _conversation_attachments(org_id, conversation_id, session)

    # Decide which agent answers before the graph runs (`choose_agent` honours an
    # explicit `requested_agent`). The knowledge graph is walked ONCE beside
    # routing (app/graph/plan.py); None when GRAPH_RETRIEVAL_ENABLED is off.
    progress.report("Choosing where to look")
    started = time.perf_counter()
    # Once per question: each build reads the user, their aliases and Google groups.
    viewer = viewer_for(session)
    plan_future = _start_graph_plan(org_id, workspace_id, question, session, viewer)
    last = _last_turn(org_id, conversation_id, workspace_id, session)
    # "Shorter", "as a table": offered only while the last answer's sources are
    # still this asker's to read, unchanged (`rag/reshape.py`).
    can_reshape = (not attached and not chart_mode and reshape_answers.reshapeable(
        last, org_id=org_id, workspace_id=workspace_id, viewer=viewer))

    def route(allow_reshape: bool):
        return choose_agent(
            question,
            org_id,
            workspace_id=workspace_id,
            requested_agent=requested_agent,
            context=last.question if last else None,
            graph_plan=plan_future,
            viewer=viewer,
            chart_mode=chart_mode,
            uploads=_upload_scope(conversation_id, session),
            user_id=session.user_id if session is not None else None,
            allow_reshape=allow_reshape,
        )

    decision = route(can_reshape)
    _read_facts(memory_turn)  # after the check, which may have read them already
    if decision.reason == "reshape":
        progress.report("Rewriting the last answer")
        rewritten = reshape_answers.reshape(question, last, org_id=org_id)
        if rewritten is not None:
            yield from _stream_reshape(question, last, rewritten, org_id, conversation_id,
                                       decision, memory_turn, started)
            return
        decision = route(False)  # the rewrite failed its checks: answer as usual
    plan = _graph_plan_result(plan_future)
    # The live-data verdict rides the request note, reset when the stream ends.
    current = current_live_request()
    if current is not None:
        use_live_request(dataclasses.replace(current, needs_live=getattr(decision, "needs_live", None)))
    connected: set[str] | None = None
    if plan is not None and _graph_connected_enabled():
        connected = graph_plan.connected_tools(
            plan, decision.agent_key, _named_connected_tools(question, org_id, workspace_id)
        )
        if connected:
            plan = plan.connected(connected, search=connected - {decision.agent_key})
    progress.searching(decision.agent_key, connected)
    logger.info(
        "Chat routing: agent=%s reason=%s scores=%s",
        decision.agent_key,
        decision.reason,
        decision.scores,
    )

    # Routed FIRST, then blended: the router picks which corpus supports the
    # question, and the attached files join whatever it retrieves.
    if attached and not chart_mode:
        yield from _stream_attachment_answer(
            question, attached, org_id, conversation_id, workspace_id, decision, session,
            deep_mode=deep_mode,
        )
        return

    spec = getattr(decision, "chart_spec", None)
    chart_spec = spec_to_dict(spec) if spec is not None else None

    graph_input = {
        "question": question,
        "org_id": org_id,
        "conversation_id": conversation_id,
        "workspace_id": workspace_id,
        "requested_agent": decision.agent_key,
        "stream": True,
        "chart_spec": chart_spec,
        "chart_refusal": getattr(decision, "chart_refusal", None),
        "user_id": session.user_id if session else None,
        "role": session.role if session else None,
        "viewer": viewer,
    }
    try:
        result = _invoke_with_plan(graph_input, plan, decision.table_answers)
        # Escalation: the routed tool refused and the graph shows readable documents
        # in OTHER tools. One retry, never on a withheld document. The refusal turn
        # is removed first so the chat keeps one turn per question.
        retry_tools = (
            graph_plan.escalation_tools(plan, decision.agent_key)
            if plan is not None and _graph_connected_enabled()
            and not result.grounded and not result.access_restricted
            else None
        )
        retry_plan = plan.connected(retry_tools) if retry_tools else None
        if retry_plan is None and not result.grounded and not result.access_restricted:
            elsewhere = _refusal_retry(decision, plan, org_id, workspace_id)
            if elsewhere is not None:
                decision, retry_plan, retry_tools = elsewhere
                graph_input = {**graph_input, "requested_agent": decision.agent_key}
        if retry_plan is not None:
            _drop_refusal_turn(org_id, conversation_id, question, result.answer)
            connected = retry_tools
            progress.searching(decision.agent_key, retry_tools)
            result = _invoke_with_plan(graph_input, retry_plan)
    except LLMProviderError as exc:
        logger.warning("Chat LLM failure: %s", exc, exc_info=True)
        yield _sse_event("error", {"message": _user_facing_llm_error(exc)})
        return
    except ProviderError as exc:
        logger.warning("Chat provider failure: %s", exc, exc_info=True)
        yield _sse_event("error", {"message": _user_facing_llm_error(exc)})
        return

    if decision.reason == "count-chart":
        result = dataclasses.replace(result, answer=_counted_answer(result))
    small_talk = _small_talk(result, decision, org_id, workspace_id, question, chart_mode)
    if small_talk is not None:
        _save_small_talk(org_id, conversation_id, question, result.answer, small_talk.answer)
        result = small_talk
    # A connected retry was answered by the pipeline, which already saved its
    # own turn. Saving again would put the question in the history twice.
    if not retry_tools and small_talk is None:
        _keep_standalone_turn(
            decision.agent_key, conversation_id, question, result.answer,
            getattr(result, "cited", None),
            conversation_store.chart_for_storage(
                getattr(result, "chart", None), getattr(result, "chart_period", None)),
        )

    # An ungrounded answer is a documentation gap, recorded here: the one place
    # that sees every way to be ungrounded and the `user_id`. Not gaps: a withheld
    # document (access, not missing docs), a live read withheld as not found or
    # inaccessible, and a Chart-mode reply that is not a missing chart.
    ask_friend = False  # offered exactly where a gap is recorded
    if (small_talk is None and not result.grounded and not result.access_restricted
            and not getattr(result, "live_withheld", False)
            and decision.reason not in NOT_CHART_GAPS):
        ask_friend = True
        record_gap(
            org_id=org_id,
            question=question,
            resolved_question=result.resolved_question,
            answer=result.answer,
            workspace_id=workspace_id,
            user_id=session.user_id if session else None,
            conversation_id=conversation_id,
            agent=decision.agent_key,
            gate_score=result.top_score,
        )

    deep_hint = small_talk is None and not deep_mode and not chart_mode and _deep_would_help(result)
    shown = _shown_answer(result, deep_hint)
    # The whole checked answer in one event: the browser types it out (lib/sse.ts).
    # Dripping it here slept ~15 s per answer while holding one of the shared places.
    yield _sse_event("token", shown)
    yield _done_event(
        conversation_id,
        question,
        {
            "answer": shown,
            "grounded": result.grounded,
            "source": result.source,
            "citations": [
                {"content": c.content, "reference": c.reference, "score": c.score}
                for c in result.citations
            ],
            "resolved_question": result.resolved_question,
            "latency_ms": result.latency_ms,
            # Which agent answered, and why, so the answer is attributable and a misroute visible.
            "agent": decision.agent_key,
            "routing_reason": "graph-connected" if connected else decision.reason,
            # Every tool a connected answer read, for the pill.
            "connected_providers": sorted(connected) if connected else None,
            # The model that actually answered, never "auto".
            "model": _answering_model(),
            "chart": getattr(result, "chart", None),
            "chart_period": getattr(result, "chart_period", None),
            # "Which one?": the values the refusal named, each a one-click re-ask.
            "choices": _choices(question, result),
            # Which connectors answered LIVE, and when. Empty when nothing was
            # refreshed -- the indexed copy answered.
            "live_sources": _shown_live(result),
            "cited": list(getattr(result, "cited", None) or []),
            # A text question asked in Chart mode: offer to turn it off.
            "ask_hint": decision.reason == "chart-mode-text-question",
            # A chart ask with Chart mode off, or a count answered in words: offer Chart
            # mode (decided by the question check, not word lists).
            "chart_hint": (
                not chart_mode and (
                    decision.reason == "chart-mode-off"
                    or (decision.agent_key != INSIGHTS_KEY
                        and getattr(decision, "chart_ask", None) == "count")
                )
            ),
            "deep_hint": deep_hint,
            "ask_friend": ask_friend,
            # A private GitHub repository was hidden: offer the Account page.
            "github_link_hint": bool(getattr(result, "github_link_hint", False)),
            # Personal memory saved from this question, announced so saving is
            # never silent; the pill offers Undo.
            "remembered": _remembered(memory_turn),
        },
    )
