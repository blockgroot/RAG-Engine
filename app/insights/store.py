"""Execute a registry metric as one scoped, parameterized aggregate.

SQL is built only from registry fragments, identifiers looked up in
``registry.DIMENSIONS`` and bound parameters; nothing a caller typed is
spliced (``period`` and ``group_by`` are identifiers and cannot be %s).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from typing import TYPE_CHECKING

from ..core.exceptions import ProviderError
from ..db.connection import get_connection
from ..security.visibility import visibility_predicate
from ..sources.factory import ACL_CAPABLE
from . import query, registry

if TYPE_CHECKING:
    from ..vectorstore.base import Viewer


@dataclass(frozen=True)
class Point:
    """One bar, one dot: ``bucket`` is the time bucket, ``group`` the series
    within it (None when ungrouped)."""

    bucket: str
    group: str | None
    value: float
    #: The second dimension, when the metric declares one (``series_by``).
    #: A diverging bar is topic BY label, and one grouping cannot say that.
    series: str | None = None


def _scoped(sql_where: str, workspace_id: str | None) -> str:
    """The Workspace-within-a-Workspace predicate.

    ``workspace_id=None`` is org-wide, NOT "any workspace". A WHERE clause, so
    isolation never depends on a caller filtering afterwards.
    """
    return sql_where + (
        " AND workspace_id IS NULL" if workspace_id is None
        else " AND workspace_id = %(workspace_id)s"
    )


def _viewer_filter(
    viewer: "Viewer | None", org_id: str | None = None, workspace_id: str | None = None
) -> tuple[str, dict]:
    """Drop facts about documents this viewer may not open. ``("", {})`` = no filter.

    Without it a count and its hover included documents the asker cannot open.
    An ACL-capable provider's fact is kept only when its DOCUMENT is visible
    (the retrieval predicate, matched by external id or, for Linear, the issue
    URL); no visible document fails closed. A GitHub fact is kept only when its
    repo (``subject``) is one the viewer may read (`githublive.access`: a private
    repo needs a linked login that opens it; in a channel, every member's). Forms
    facts (never indexed) are untouched.

    ponytail: the `OR` on url cannot use the unique index; fine at hundreds of
    facts per chart. Store the document key on the fact if charts get slow.
    """
    if viewer is None or viewer.is_unrestricted:
        return "", {}
    clause = f"""
           AND (activity_facts.provider <> ALL(%(acl_providers)s::text[]) OR EXISTS (
                SELECT 1 FROM documents d
                 WHERE d.org_id = activity_facts.org_id
                   AND d.workspace_id IS NOT DISTINCT FROM activity_facts.workspace_id
                   AND d.source_provider = activity_facts.provider
                   AND (d.source_external_id = activity_facts.external_id
                        OR d.source_uri = activity_facts.url)
                   AND {visibility_predicate("d", param="acl")}))
           AND (activity_facts.provider <> 'github'
                OR lower(activity_facts.subject) = ANY(%(github_repos)s::text[]))
    """
    from ..githublive.access import visible_repo_names

    repos = visible_repo_names(org_id, workspace_id, viewer) if org_id else []
    return clause, {"acl_providers": sorted(ACL_CAPABLE), "acl": viewer.acl(),
                    "github_repos": repos or []}


def _floored(inner: str, metric, *, has_series: bool) -> str:
    """Wrap a grouped query in the suppression floor, when the metric has one.

    In SQL so a small bucket never leaves the database. The floor is per
    TOPIC, summed across the series with a window function (a per-row HAVING
    would hide a 20-response topic split five ways), hence the subquery.
    """
    if metric.min_group_count <= 0:
        return inner

    floor = int(metric.min_group_count)
    if not has_series:
        return f"SELECT * FROM ({inner}) f WHERE f.value >= {floor}"

    # `value` here is a per-(topic, label) count; the partition re-totals it
    # per topic so the floor applies to the whole bar.
    return f"""
        SELECT bucket, "group", series, value FROM (
            SELECT bucket, "group", series, value,
                   sum(value) OVER (PARTITION BY bucket, "group") AS group_total
              FROM ({inner}) f
        ) g
        WHERE g.group_total >= {floor}
    """


def _needs_attrs(group_by, split_by, measure, filters, dim=None) -> bool:
    """Does this request name anything beyond the built-in columns?"""
    named = [group_by, split_by, dim] + [d for d, _ in filters]
    return any(n and n not in registry.DIMENSIONS and n not in registry.DERIVED_DIMENSIONS
               for n in named) or bool(
        measure and (measure.startswith("total_") or measure.startswith("average_"))
    )


def _attrs_for(metric, attrs, *, org_id, workspace_id, viewer, **request):
    """The discovered fields, read only when the request names one. Discovered
    here from THIS scope's rows, so no call site compiles SQL over a field
    that is not there."""
    if attrs is not None or not _needs_attrs(**request):
        return attrs
    from .attr_catalog import for_metric

    return for_metric(metric, org_id=org_id, workspace_id=workspace_id, viewer=viewer)


def _filter_clause(metric, filters: tuple[tuple[str, str], ...], attrs=None) -> tuple[str, dict]:
    """One `` AND ...`` per filter, from `query.filter_sql`. The column or JSON
    key and the parameter NAME both come from declarations, so the only
    caller text is the bound value."""
    sql, params = "", {}
    for dim, value in filters:
        if dim not in query.filter_dims(metric, attrs):
            raise ValueError(f"unknown filter {dim!r}")
        many = isinstance(value, query.AnyOf)
        sql += query.filter_sql(metric, dim, f"f_{dim}", attrs, many=many)
        params[f"f_{dim}"] = list(value.values) if many else value
    return sql, params


def run_metric(
    key: str,
    *,
    org_id: str,
    workspace_id: str | None,
    period: str,
    days: int = 90,
    group_by: str | None = None,
    focus: str | None = None,
    viewer: "Viewer | None" = None,
    split_by: str | None = None,
    measure: str | None = None,
    filters: tuple[tuple[str, str], ...] = (),
    attrs=None,
) -> list[Point]:
    """Count one registry metric in one scope over one window.

    ``viewer`` narrows to documents that person may open (`_viewer_filter`).
    ``split_by`` / ``measure`` / ``filters`` are re-validated against the
    grammar (`query.py`); filter values are already resolved and are bound.
    Raises ``KeyError`` / ``ValueError`` for anything unknown, never a quiet
    fallback: a corrected request is a chart nobody asked for.
    """
    metric = registry.get(key)

    if period not in registry.PERIODS:
        raise ValueError(
            f"unknown period {period!r}; expected one of {registry.PERIODS}"
        )
    attrs = _attrs_for(
        metric, attrs, org_id=org_id, workspace_id=workspace_id, viewer=viewer,
        group_by=group_by, split_by=split_by, measure=measure, filters=filters,
    )
    query.validate(
        metric, group_by=group_by, split_by=split_by, measure=measure,
        filters=filters, attrs=attrs,
    )
    chosen = query.measures_for(metric, attrs)[measure or query.default_measure(metric)]
    select = chosen.select or metric.select

    # Every expression below comes from `query.dim_sql`: a whitelisted column,
    # or a JSON key DECLARED in `registry.ATTRS` -- never caller text. A tag
    # attribute also brings a lateral join (one row per tag).
    joins = ""
    column = None
    if group_by:
        column, join = query.dim_sql(metric, group_by, attrs)
        joins += join
    # Aliased because the suppression floor wraps this query and has to name
    # the columns. "group" is quoted -- it is a reserved word.
    selected = (
        f', {column}::text AS "group"' if column
        else ', NULL::text AS "group"'
    )
    grouped = f", {column}" if column else ""

    # The second dimension: the metric's own (fixed in the registry) or a
    # requested split. Never both -- a metric with `series_by` is protected
    # and admits no split (`query.is_protected`).
    second = metric.series_by or split_by
    series_column = None
    if second:
        if metric.series_by:
            series_column = registry.DIMENSIONS.get(second)
            if series_column is None:
                raise ValueError(f"{key} has unknown second dimension {second!r}")
        else:
            series_column, join = query.dim_sql(metric, second, attrs)
            joins += join
    selected += (
        f", {series_column}::text AS series" if series_column
        else ", NULL::text AS series"
    )
    grouped += f", {series_column}" if series_column else ""

    where = _scoped(
        """
         WHERE org_id = %(org_id)s
           AND provider = %(provider)s
           AND kind = %(kind)s
           AND occurred_at >= now() - make_interval(days => %(days)s)
        """,
        workspace_id,
    )
    # A focus is a FILTER, not a grouping, else "commits in the DAO repo"
    # charts every repo. `subject` is a VALUE, so it is bound, never spliced.
    if focus is not None:
        where += " AND subject = %(focus)s"
    filter_sql, filter_params = _filter_clause(metric, filters, attrs)
    where += filter_sql
    access, access_params = _viewer_filter(viewer, org_id, workspace_id)
    where += access

    inner = f"""
        SELECT date_trunc('{period}', occurred_at) AS bucket{selected},
               {select} AS value
          FROM activity_facts{joins}
          {where}
         GROUP BY bucket{grouped}
    """

    sql = _floored(inner, metric, has_series=series_column is not None) + " ORDER BY bucket"

    params = {
        "org_id": org_id,
        "provider": metric.provider,
        "kind": metric.kind,
        "days": days,
        "workspace_id": workspace_id,
        "focus": focus,
        **filter_params,
        **access_params,
    }

    try:
        with get_connection() as conn:
            rows = conn.execute(sql, params).fetchall()
    except Exception as exc:  # noqa: BLE001 - re-raised as our own type
        raise ProviderError(f"insights: metric {key} failed", cause=exc) from exc

    return [
        Point(
            bucket=row[0].isoformat(),
            group=row[1],
            series=row[2],
            value=float(row[3] or 0),
        )
        for row in rows
    ]


@dataclass(frozen=True)
class Fact:
    """One row behind a chart: what it was, who, when, and where to open it."""

    subject: str | None
    actor: str | None
    state: str | None
    occurred_at: str
    url: str | None
    #: Declared attributes (labels, priority, ...), so a hover over "bug" can
    #: list the rows that carry that label.
    attrs: dict = field(default_factory=dict)


#: How many rows travel with a chart. Enough to see what the bars are made of,
#: few enough that the payload stays a chart's companion rather than a table
#: someone has to scroll -- and the chart is still the answer.
MAX_DETAILS = 12


def list_facts(
    key: str,
    *,
    org_id: str,
    workspace_id: str | None,
    days: int,
    focus: str | None = None,
    limit: int = MAX_DETAILS,
    viewer: "Viewer | None" = None,
    filters: tuple[tuple[str, str], ...] = (),
    attrs=None,
) -> list[Fact]:
    """The newest rows this chart counted, returned with it: a number nobody
    can trace is a number nobody trusts."""
    metric = registry.get(key)
    where = _scoped(
        """
         WHERE org_id = %(org_id)s
           AND provider = %(provider)s
           AND kind = %(kind)s
           AND occurred_at >= now() - make_interval(days => %(days)s)
        """,
        workspace_id,
    )
    if focus is not None:
        where += " AND subject = %(focus)s"
    # The hover lists what the bars counted, so it narrows exactly as they do:
    # Sana's PRs must not be shown behind a chart filtered to someone else.
    attrs = _attrs_for(
        metric, attrs, org_id=org_id, workspace_id=workspace_id, viewer=viewer,
        group_by=None, split_by=None, measure=None, filters=filters,
    )
    filter_sql, filter_params = _filter_clause(metric, filters, attrs)
    where += filter_sql
    access, access_params = _viewer_filter(viewer, org_id, workspace_id)
    where += access

    try:
        with get_connection() as conn:
            rows = conn.execute(
                f"""
                SELECT subject, actor, state, occurred_at, url, attrs
                  FROM activity_facts {where}
                 ORDER BY occurred_at DESC
                 LIMIT %(limit)s
                """,
                {"org_id": org_id, "provider": metric.provider, "kind": metric.kind,
                 "days": days, "workspace_id": workspace_id, "focus": focus,
                 "limit": max(1, min(int(limit), MAX_DETAILS)),
                 **filter_params, **access_params},
            ).fetchall()
    except Exception as exc:  # noqa: BLE001
        raise ProviderError(f"insights: details of {key} failed", cause=exc) from exc

    # Only DECLARED attributes travel with the hover: `attrs` may hold keys a
    # chart never reads, and the payload is not the place to find out.
    declared = {a.key for a in query.readable_attrs(metric, attrs)}
    return [
        Fact(
            subject=r[0], actor=r[1], state=r[2],
            occurred_at=r[3].isoformat() if r[3] else "",
            url=r[4],
            attrs=_with_progress(metric, {k: v for k, v in (r[5] or {}).items()
                                          if k in declared}, r[5] or {}),
        )
        for r in rows
    ]


def _with_progress(metric, shown: dict, stored: dict) -> dict:
    """Put the row's Open/Closed on the hover row when the metric can be
    grouped by it, decided exactly as the SQL decides (`DIMENSIONS`)."""
    if "progress" not in metric.dims:
        return shown
    kind = (stored.get("state_type") or "").strip().lower()
    if kind:
        shown = {**shown, "progress": "Closed" if kind in FINISHED_STATE_TYPES else "Open"}
    return shown


def list_subjects(
    key: str, *, org_id: str, workspace_id: str | None, days: int,
    viewer: "Viewer | None" = None,
) -> list[str]:
    """Every ``subject`` this metric has rows for, in this scope.

    Typed names are matched against THIS, never used as a filter directly: an
    unmatched filter draws an empty chart that reads as "no activity".
    """
    return list_values(
        key, "subject", org_id=org_id, workspace_id=workspace_id, days=days,
        viewer=viewer,
    )


#: The state types a source reports for "the work is over". Linear's own
#: workflow categories -- an API contract, not words anyone typed.
FINISHED_STATE_TYPES = frozenset({"completed", "canceled"})


def state_types(
    key: str, *, org_id: str, workspace_id: str | None, days: int,
    viewer: "Viewer | None" = None,
) -> dict[str, str | None]:
    """Each state this metric has rows for, with the type its SOURCE gave it
    (``attrs.state_type``), or None where the source reports none. Same
    scope, window and viewer filter as ``list_values``."""
    metric = registry.get(key)
    where = _scoped(
        """
         WHERE org_id = %(org_id)s
           AND provider = %(provider)s
           AND kind = %(kind)s
           AND occurred_at >= now() - make_interval(days => %(days)s)
           AND state IS NOT NULL
        """,
        workspace_id,
    )
    access, access_params = _viewer_filter(viewer, org_id, workspace_id)
    where += access
    try:
        with get_connection() as conn:
            rows = conn.execute(
                "SELECT state, MAX(attrs->>'state_type') FROM activity_facts "
                f"{where} GROUP BY state ORDER BY state",
                {"org_id": org_id, "provider": metric.provider, "kind": metric.kind,
                 "days": days, "workspace_id": workspace_id, **access_params},
            ).fetchall()
    except Exception as exc:  # noqa: BLE001
        raise ProviderError(f"insights: state types of {key} failed", cause=exc) from exc
    return {r[0]: r[1] for r in rows if r[0]}


def list_values(
    key: str, dim: str, *, org_id: str, workspace_id: str | None, days: int,
    viewer: "Viewer | None" = None,
    attrs=None,
) -> list[str]:
    """Every value of ``dim`` this metric has rows for, in this scope, so an
    unmatched name is refused by name. Viewer-filtered: the refusal lists them."""
    metric = registry.get(key)
    attrs = _attrs_for(
        metric, attrs, org_id=org_id, workspace_id=workspace_id, viewer=viewer,
        group_by=None, split_by=None, measure=None, filters=(), dim=dim,
    )
    if dim not in registry.DIMENSIONS and dim not in query.filter_dims(metric, attrs):
        raise ValueError(f"unknown dimension {dim!r}")
    column, joins = query.dim_sql(metric, dim, attrs)
    where = _scoped(
        f"""
         WHERE org_id = %(org_id)s
           AND provider = %(provider)s
           AND kind = %(kind)s
           AND occurred_at >= now() - make_interval(days => %(days)s)
           AND {column} IS NOT NULL
        """,
        workspace_id,
    )
    # A Drive subject is a FILE TITLE, and the refusal repeats the list back
    # ("What I do have: ..."), so an unfiltered list names withheld files.
    access, access_params = _viewer_filter(viewer, org_id, workspace_id)
    where += access
    try:
        with get_connection() as conn:
            rows = conn.execute(
                f"SELECT DISTINCT {column} FROM activity_facts{joins} {where} ORDER BY 1",
                {"org_id": org_id, "provider": metric.provider, "kind": metric.kind,
                 "days": days, "workspace_id": workspace_id, **access_params},
            ).fetchall()
    except Exception as exc:  # noqa: BLE001
        raise ProviderError(f"insights: {dim} values of {key} failed", cause=exc) from exc
    return [r[0] for r in rows if r[0]]


#: Names per field shown to the chart classifier. A bound, not a feature:
#: the most active ones, so a tool with hundreds of channels still fits.
MAX_NAMES_SHOWN = 15


def scope_names(
    *, org_id: str, workspace_id: str | None, days: int, viewer: "Viewer | None" = None,
    limit: int = MAX_NAMES_SHOWN,
) -> dict[tuple[str, str], dict[str, list[str]]]:
    """The real ``subject``, ``actor`` and ``state`` values per (provider,
    kind), most active first: what the classifier may pick a focus, person or
    state from ("our team" names nothing; "Backlog" is a state, not a team).
    Viewer-filtered: they reach a prompt and a refusal.
    """
    access, access_params = _viewer_filter(viewer, org_id, workspace_id)
    where = _scoped(
        """
         WHERE org_id = %(org_id)s
           AND occurred_at >= now() - make_interval(days => %(days)s)
        """,
        workspace_id,
    ) + access
    sql = f"""
        WITH v AS (
            SELECT provider, kind, 'subject' AS dim, subject AS name, count(*) AS n
              FROM activity_facts {where} AND subject IS NOT NULL
             GROUP BY provider, kind, subject
            UNION ALL
            SELECT provider, kind, 'actor', actor, count(*)
              FROM activity_facts {where} AND actor IS NOT NULL
             GROUP BY provider, kind, actor
            UNION ALL
            SELECT provider, kind, 'state', state, count(*)
              FROM activity_facts {where} AND state IS NOT NULL
             GROUP BY provider, kind, state
        )
        SELECT provider, kind, dim, name FROM (
            SELECT v.*, row_number() OVER (PARTITION BY provider, kind, dim
                                           ORDER BY n DESC, name) AS rk
              FROM v
        ) ranked
         WHERE rk <= %(limit)s
         ORDER BY provider, kind, dim, rk
    """
    try:
        with get_connection() as conn:
            rows = conn.execute(
                sql, {"org_id": org_id, "workspace_id": workspace_id, "days": days,
                      "limit": limit, **access_params},
            ).fetchall()
    except Exception as exc:  # noqa: BLE001
        raise ProviderError("insights: could not list names in scope", cause=exc) from exc
    out: dict[tuple[str, str], dict[str, list[str]]] = {}
    for provider, kind, dim, name in rows:
        out.setdefault((provider, kind), {}).setdefault(dim, []).append(name)
    return out


def recorded_kinds(
    *, org_id: str, workspace_id: str | None, viewer: "Viewer | None" = None,
) -> set[tuple[str, str]]:
    """``(provider, kind)`` pairs this viewer has at least one fact for here,
    so a starter is never offered for a metric with nothing to draw."""
    where = _scoped(" WHERE org_id = %(org_id)s", workspace_id)
    access, access_params = _viewer_filter(viewer, org_id, workspace_id)
    try:
        with get_connection() as conn:
            rows = conn.execute(
                f"SELECT DISTINCT provider, kind FROM activity_facts {where}{access}",
                {"org_id": org_id, "workspace_id": workspace_id, **access_params},
            ).fetchall()
    except Exception as exc:  # noqa: BLE001
        raise ProviderError("insights: recorded_kinds failed", cause=exc) from exc
    return {(r[0], r[1]) for r in rows}


def first_fact_at(
    provider: str, *, org_id: str, workspace_id: str | None,
    viewer: "Viewer | None" = None,
) -> datetime | None:
    """When measurement began for this provider in this scope.

    Facts start at the first sync, so the UI says "measured since <this>"
    instead of implying nobody worked before. ``None`` = nothing recorded yet,
    which is not zero.
    """
    where = _scoped(
        " WHERE org_id = %(org_id)s AND provider = %(provider)s", workspace_id
    )
    access, access_params = _viewer_filter(viewer, org_id, workspace_id)
    where += access
    try:
        with get_connection() as conn:
            row = conn.execute(
                f"SELECT min(occurred_at) FROM activity_facts {where}",
                {"org_id": org_id, "provider": provider,
                 "workspace_id": workspace_id, **access_params},
            ).fetchone()
    except Exception as exc:  # noqa: BLE001
        raise ProviderError(
            f"insights: first_fact_at({provider}) failed", cause=exc
        ) from exc

    return row[0] if row else None
