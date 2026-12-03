"""What the chat offers before a question: starter prompts (Ask and Chart mode)
and the scope's titles they are drawn from."""

from __future__ import annotations

import json
import logging
import re

from ..db.connection import get_connection
from ..insights import query
from ..security.visibility import visibility_predicate
from .deps import (
    SessionClaims,
    viewer_for,
)
from .suggestions import (
    build_combined_suggestions,
    build_forms_suggestions,
    build_github_suggestions,
    build_linear_suggestions,
    build_policy_suggestions,
    build_slack_suggestions,
)

logger = logging.getLogger(__name__)


def _may_chart_sentiment(
    org_id: str, workspace_id: str | None, session: SessionClaims
) -> bool:
    """Whether to offer survey-sentiment chips.

    Needs Forms reading on, surveys selected in this scope (an allow-list), and
    `may_see_metric`, so a chip never leads to a revealing refusal.
    """
    try:
        from ..auth import get_connection_config
        from ..config.settings import GoogleSettings
        from ..insights import registry
        from ..insights.scopes import may_see_metric

        if not GoogleSettings.from_env().forms_enabled:
            return False
        config = get_connection_config(org_id, "google", workspace_id=workspace_id) or {}
        if not (config.get("form_ids") or []):
            return False
        return may_see_metric(
            registry.get("sentiment_by_theme"),
            role=session.role,
            workspace_id=workspace_id,
            org_id=org_id,
            user_id=session.user_id,
        )
    except Exception:  # noqa: BLE001 - chips are a convenience, never a 500
        logger.debug("Suggestions: sentiment gate check failed", exc_info=True)
        return False


def _combined_suggestions(
    org_id: str, workspace_id: str | None, session: SessionClaims
) -> dict:
    """Chips from every source connected in this scope, via each provider's builder.

    Each lookup is wrapped: one unreachable source costs only its own chips.
    """
    acl = viewer_for(session).acl()
    per_provider: dict[str, list[str]] = {}
    # Deep mode's starters, built by the same builders from the same lookup
    # (each source is read once), worded for reading whole documents.
    per_provider_deep: dict[str, list[str]] = {}

    def _try(key: str, fetch, build) -> None:
        try:
            found = fetch()
            questions = build(found, False)
            deep = build(found, True)
        except Exception:  # noqa: BLE001 - chips are a convenience
            logger.debug("Suggestions: %s lookup failed", key, exc_info=True)
            return
        if questions:
            per_provider[key] = questions
        if deep:
            per_provider_deep[key] = deep

    in_space = workspace_id is not None

    def _docs(titles, deep):
        return build_policy_suggestions(titles, workspace=in_space, deep=deep)

    _try("notion", lambda: _titles_for_scope_by_provider(org_id, workspace_id, "notion", acl), _docs)
    _try("google", lambda: _titles_for_scope_by_provider(org_id, workspace_id, "google", acl), _docs)
    _try(
        "slack",
        lambda: _slack_channel_names_for_scope(org_id, workspace_id),
        lambda names, deep: build_slack_suggestions(names, deep=deep),
    )
    _try(
        "linear",
        lambda: _linear_titles_for_scope(org_id, workspace_id, acl),
        lambda titles, deep: build_linear_suggestions(titles, deep=deep),
    )
    _try(
        "github",
        lambda: _github_repos_for_scope(org_id, workspace_id),
        lambda repos, deep: build_github_suggestions(repos, deep=deep),
    )

    if not per_provider.keys() & {"notion", "google"}:
        # Provider-agnostic titles only when no document provider resolved (rows with
        # no source_provider); otherwise they would duplicate the per-provider chips.
        _try("policy", lambda: _document_titles_for_scope(org_id, workspace_id, acl), _docs)

    # Survey sentiment only for someone allowed to see it. Not a Deep starter: it is a chart.
    if _may_chart_sentiment(org_id, workspace_id, session):
        _try("forms", lambda: None, lambda _, deep: [] if deep else build_forms_suggestions())

    questions = build_combined_suggestions(per_provider, workspace=in_space)
    deep_questions = build_combined_suggestions(per_provider_deep, workspace=in_space)
    # Which connector each chip came from, so the empty state can show its logo.
    # Decoration only: a chip with no entry simply shows no logo.
    source_of = {
        q: key
        for built_by in (per_provider, per_provider_deep)
        for key, built in built_by.items()
        for q in built
    }

    # No single agent produced these, and saying "policy" would be a lie the
    # client might act on.
    return {
        "agent": None,
        "sources": sorted(per_provider),
        "questions": questions,
        "deep_questions": deep_questions,
        "question_sources": {
            q: source_of[q] for q in [*questions, *deep_questions] if q in source_of
        },
    }


#: Chart-mode starters shown at once: two columns of three on a wide screen.
MAX_CHART_STARTERS = 6


#: Fewest starters shown when the scope has anything to chart.
MIN_CHART_STARTERS = 3


#: Order sources take turns in, documents first: their tables are the data a
#: person is least likely to know can be charted.
_STARTER_SOURCES = ("notion", "google", "slack", "linear", "github", "forms")


def _starter_label(label: str) -> str:
    """A metric label mid-sentence: "Where the work sits" -> "where the work
    sits", while "PRs" or "GitHub" keep their capitals."""
    return label[:1].lower() + label[1:] if label[1:2].islower() else label


#: How each shape is asked for. Every starter names its chart type, so the
#: list shows what Chart mode can draw; "donut" is never offered (a pie).
_SHAPE_WORDS = {
    "line": "Line chart", "area": "Area chart", "bar": "Bar chart",
    "horizontal_bar": "Horizontal bar chart", "stacked_bar": "Stacked bar chart",
    "stacked_area": "Stacked area chart", "heatmap": "Heatmap", "pie": "Pie chart",
}


#: Which chart types the list shows first, so six starters cover the common
#: ones before the rarer stacked area and heatmap.
_SHOWCASE = ("bar", "line", "pie", "stacked_bar", "area", "horizontal_bar",
             "heatmap", "stacked_area")


def _metric_forms(metric, attrs) -> list[tuple[str, str]]:
    """Every ``(shape, question)`` this metric can be drawn as, natural shape first.

    Built from its label, dimensions and discovered fields; shapes come from
    ``registry.shapes_for``. A median is never summed: no pie or stack.
    """
    from ..rag.prompts import _TOOL_NAMES

    tool = _TOOL_NAMES.get(metric.provider, metric.provider.title())
    label = _starter_label(metric.label)
    if metric.chart not in _SHAPE_WORDS:
        return [(metric.chart, f"Chart {label} in {tool}")]
    dims = [query.dim_label(metric, d) for d in metric.dims]
    by = attrs[0].label if attrs else (dims[0] if dims else None)
    adds = metric.select.lower().startswith("count")
    trend = [
        ("line", f"per week in {tool} over the last 3 months"),
        ("area", f"per month in {tool}"),
    ]
    split = [
        ("stacked_bar", f"per month in {tool}, split by {by}"),
        ("stacked_area", f"per week in {tool}, split by {by}"),
        ("heatmap", f"per month by {by} in {tool}"),
    ] if by and adds else []
    breakdown = [
        ("bar", f"by {by} in {tool}"),
        ("horizontal_bar", f"by {by} in {tool}"),
    ] + ([("pie", f"by {by} in {tool}")] if adds else []) if by else []
    if metric.chart in ("line", "area"):
        forms = trend + split + breakdown
    elif metric.chart == "stacked_bar":
        forms = split + breakdown + trend
    else:
        forms = breakdown + trend + split
    if metric.dims and metric.dims[0] == "state":
        # Where work sits NOW: a breakdown, never a trend; its stack is by a
        # second real column, split by state.
        from ..insights import registry

        forms = [f for f in breakdown]
        other = next((query.dim_label(metric, d) for d in metric.dims[1:]
                      if d in registry.DIMENSIONS), None)
        if other and adds:
            forms.append(("stacked_bar", f"by {other} in {tool}, split by {dims[0]}"))
    return [(shape, f"{_SHAPE_WORDS[shape]} of {label} {rest}") for shape, rest in forms]


def _table_forms(table) -> list[tuple[str, str]]:
    """A document table asked for by its column names and page title.

    Empty with nothing to plot; a pie only for a few rows of a summable measure.
    """
    if table.row_count < 2 or not table.columns:
        return []
    axis = table.columns[0]
    number = next((c for c in table.columns[1:] if c.get("type") == "number"), None)
    if not number or not axis.get("name"):
        return []
    measure = _starter_label(
        re.sub(r"\s*\([^)]*\)\s*$", "", number["name"])[:_STARTER_NAME_CHARS])
    axis_name = _starter_label(axis["name"][:_STARTER_NAME_CHARS])
    title = table.document_title
    if len(title) > 50:
        title = title[:50].rsplit(" ", 1)[0] + "…"
    source = f"from \u201c{title}\u201d"
    if axis.get("type") == "date":
        forms = [("line", f"over time {source}"), ("area", f"over time {source}"),
                 ("bar", f"over time {source}")]
    else:
        forms = [("bar", f"by {axis_name} {source}"),
                 ("horizontal_bar", f"by {axis_name} {source}")]
        if table.row_count >= 3:
            forms.append(("line", f"by {axis_name} {source}"))
        if table.row_count <= 8 and "%" not in number["name"] and number.get("unit") != "%":
            forms.append(("pie", f"by {axis_name} {source}"))
        second = next((c for c in table.columns[1:] if c.get("type") == "category"
                       and c.get("name")), None)
        if second:
            split = _starter_label(second["name"][:_STARTER_NAME_CHARS])
            forms.insert(1, ("stacked_bar", f"by {axis_name}, split by {split} {source}"))
    return [(shape, f"{_SHAPE_WORDS[shape]} of {measure} {rest}") for shape, rest in forms]


def chart_starters(metrics, fields: dict | None, tables=(), recorded=None) -> list[str]:
    """Starter questions built from what THIS scope can chart.

    Metrics with recorded facts (``None`` = keep all) and document tables,
    phrased from their own labels and columns, never copy. Sources take turns,
    and each starter uses a chart type no earlier one did.
    """
    by_provider: dict[str, list] = {}
    for table in tables:
        forms = _table_forms(table)
        items = by_provider.setdefault(table.provider, [])
        if forms and forms not in items and len(items) < 2:
            items.append(forms)
    for metric in metrics:
        if recorded is not None and (metric.provider, metric.kind) not in recorded:
            continue
        attrs = [a for a in ((fields or {}).get(metric.key) or ())
                 if a.type in ("category", "tags")]
        by_provider.setdefault(metric.provider, []).append(_metric_forms(metric, attrs))
    order = sorted(by_provider, key=lambda p: (
        _STARTER_SOURCES.index(p) if p in _STARTER_SOURCES else len(_STARTER_SOURCES), p))
    out: list[str] = []
    used: set[str] = set()
    taken: list = []
    while len(out) < MAX_CHART_STARTERS and any(by_provider.values()):
        for provider in order:
            items = by_provider[provider]
            if items and len(out) < MAX_CHART_STARTERS:
                forms = items.pop(0)
                fresh = [f for f in forms if f[0] not in used]
                shape, text = min(fresh, key=lambda f: _SHOWCASE.index(f[0])
                                  if f[0] in _SHOWCASE else len(_SHOWCASE)) if fresh else forms[0]
                used.add(shape)
                out.append(text)
                taken.append(forms)
    # At least MIN_CHART_STARTERS when anything is chartable: a small scope is
    # asked again in a chart type not yet shown.
    for forms in taken * MIN_CHART_STARTERS:
        if len(out) >= MIN_CHART_STARTERS:
            break
        extra = next(((sh, t) for sh, t in forms if sh not in used and t not in out), None)
        if extra:
            used.add(extra[0])
            out.append(extra[1])
    return out


#: Longest column name a starter repeats; a header can be a sentence.
_STARTER_NAME_CHARS = 40


def upload_starters(tables) -> list[str]:
    """Starters from the files uploaded to this chat: each table's first
    number column, by its first category (or per month over its first date).
    Read from the file's own headers, so each one can be drawn."""
    out: list[str] = []
    for table in tables:
        def first(kind):
            return next((c["name"][:_STARTER_NAME_CHARS] for c in table.columns
                         if c.get("type") == kind and c.get("name")), None)
        number, category, when = first("number"), first("category"), first("date")
        if number and category:
            text = f"Total {number} by {category}"
        elif number and when:
            text = f"Total {number} per month"
        elif category:
            text = f"Rows by {category}"
        else:
            continue
        if text not in out:
            out.append(text)
    return out


def _github_repos_for_scope(org_id: str, workspace_id: str | None = None) -> list[dict]:
    """Repo list from this scope's GitHub connection's ``source_config``.

    Scoped with ``IS NOT DISTINCT FROM``: a space with no GitHub connection gets
    ``[]``, never the org's repos.
    """
    with get_connection() as conn:
        row = conn.execute(
            "SELECT source_config FROM oauth_connections "
            "WHERE org_id = %s AND provider = 'github' "
            "AND workspace_id IS NOT DISTINCT FROM %s",
            (org_id, workspace_id),
        ).fetchone()
    if not row or row[0] is None:
        return []
    config = row[0]
    if isinstance(config, str):
        try:
            config = json.loads(config)
        except json.JSONDecodeError:
            return []
    if not isinstance(config, dict):
        return []
    repos = config.get("repos") or []
    return [r for r in repos if isinstance(r, dict)]


def _slack_channel_names_for_scope(
    org_id: str, workspace_id: str | None = None
) -> list[str]:
    """Connected Slack channel names from this scope's ``source_config``; ``[]`` if none picked."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT source_config FROM oauth_connections "
            "WHERE org_id = %s AND provider = 'slack' "
            "AND workspace_id IS NOT DISTINCT FROM %s",
            (org_id, workspace_id),
        ).fetchone()
    if not row or row[0] is None:
        return []
    config = row[0]
    if isinstance(config, str):
        try:
            config = json.loads(config)
        except json.JSONDecodeError:
            return []
    if not isinstance(config, dict):
        return []
    names = config.get("channel_names") or {}
    channel_ids = config.get("channel_ids") or []
    if isinstance(names, dict):
        # Preserve the admin's picked order, and fall back to the id when a
        # name is missing so a chip is never rendered as an empty "#".
        return [str(names.get(cid) or cid) for cid in channel_ids] or [
            str(v) for v in names.values()
        ]
    return [str(cid) for cid in channel_ids]


# Chips are built from document titles, so they carry retrieval's access
# filter. `acl` is required; an empty list means scope-public only, never everything.
_TITLE_ACCESS_SQL = "AND " + visibility_predicate(alias=None) + " "


def _document_titles_for_scope(
    org_id: str, workspace_id: str | None, acl: list[str]
) -> list[str]:
    """Newest legacy-doc titles for this org or workspace, as ``acl`` may read."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT title FROM documents "
            "WHERE org_id = %s AND workspace_id IS NOT DISTINCT FROM %s "
            "AND source_provider IS DISTINCT FROM 'slack' "
            "AND source_provider IS DISTINCT FROM 'linear' "
            "AND source_provider IS DISTINCT FROM 'notion' "
            "AND source_provider IS DISTINCT FROM 'google' "
            + _TITLE_ACCESS_SQL +
            "ORDER BY created_at DESC NULLS LAST "
            "LIMIT 12",
            (org_id, workspace_id, acl),
        ).fetchall()
    return [str(r[0]) for r in rows if r and r[0]]


def _titles_for_scope_by_provider(
    org_id: str, workspace_id: str | None, provider: str, acl: list[str]
) -> list[str]:
    """Newest titles for one provider in this scope, as ``acl`` may read."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT title FROM documents "
            "WHERE org_id = %s AND workspace_id IS NOT DISTINCT FROM %s "
            "AND source_provider = %s "
            + _TITLE_ACCESS_SQL +
            "ORDER BY created_at DESC NULLS LAST "
            "LIMIT 12",
            (org_id, workspace_id, provider, acl),
        ).fetchall()
    return [str(r[0]) for r in rows if r and r[0]]


def _linear_titles_for_scope(
    org_id: str, workspace_id: str | None, acl: list[str]
) -> list[str]:
    """Ingested Linear issue titles for this org (or one workspace), newest first."""
    return _titles_for_scope_by_provider(org_id, workspace_id, "linear", acl)
