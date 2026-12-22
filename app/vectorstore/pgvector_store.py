"""Postgres/pgvector implementation of the ``VectorStore`` interface."""

from __future__ import annotations

import json

import numpy as np
from pgvector import HalfVector

from ..config.settings import DatabaseSettings
from ..core.exceptions import EmbeddingProviderError, ProviderError
from ..db.connection import get_connection
from ..security.visibility import normalize_viewers, viewer_clause, visibility_predicate
from datetime import datetime

from .base import (
    DateRange,
    OrganizationRef,
    RestrictedMatch,
    RetrievedChunk,
    StoredSourceDocument,
    VectorStore,
    Viewer,
)
from .bm25_ranking import bm25_rank

def _jsonb(value: dict | None) -> str | None:
    """A JSONB parameter (bound as text and cast), or SQL NULL."""
    return json.dumps(value) if value is not None else None


def _to_db_vector(embedding: list[float] | np.ndarray) -> HalfVector:
    """Bind an embedding as ``halfvec``, the type of every embedding column.

    A full ``vector`` compared against a ``halfvec`` column cannot use the HNSW
    index, so the query side must be halfvec too.
    """
    arr = np.asarray(embedding, dtype=np.float32).reshape(-1)
    if arr.size == 0:
        raise EmbeddingProviderError("embedding is empty")
    return HalfVector(arr.tolist())


# The access predicate lives in `security/visibility.py`; these names keep
# existing callers working.
_normalize_viewers = normalize_viewers
_viewer_clause = viewer_clause

#: The keyword leg matches chunks with ANY of the question's words, ranked by
#: match (then BM25). Requiring EVERY word left it empty for most real questions.
_ANY_WORD = "to_tsquery('english', replace(plainto_tsquery('english', %s)::text, '&', '|'))"


class PgVectorStore(VectorStore):
    """Tenant-scoped chunk store backed by Postgres/pgvector."""

    def __init__(self, settings: DatabaseSettings | None = None) -> None:
        self._settings = settings or DatabaseSettings.from_env()

    def create_organization(self, name: str) -> str:
        with get_connection(self._settings) as conn:
            row = conn.execute(
                "INSERT INTO organizations (name) VALUES (%s) RETURNING id",
                (name,),
            ).fetchone()
        return str(row[0])

    def list_organizations(self) -> list[OrganizationRef]:
        with get_connection(self._settings) as conn:
            rows = conn.execute(
                """
                SELECT o.id::text, o.name, count(DISTINCT d.id) AS docs
                FROM organizations o
                LEFT JOIN documents d ON d.org_id = o.id
                GROUP BY o.id, o.name, o.created_at
                ORDER BY o.created_at DESC
                """
            ).fetchall()
        return [OrganizationRef(id=r[0], name=r[1], document_count=int(r[2])) for r in rows]

    def add_document(
        self,
        org_id: str,
        title: str,
        chunks: list[str],
        embeddings: list[list[float]],
        source_uri: str | None = None,
        workspace_id: str | None = None,
        tags: list[str] | None = None,
    ) -> str:
        if len(chunks) != len(embeddings):
            raise ProviderError(
                f"chunks ({len(chunks)}) and embeddings ({len(embeddings)}) "
                "must be the same length"
            )
        if not chunks:
            raise ProviderError("Cannot add a document with no chunks")

        with get_connection(self._settings, org_id=org_id) as conn:
            doc_row = conn.execute(
                """
                INSERT INTO documents (org_id, title, source_uri, workspace_id, tags)
                VALUES (%s::uuid, %s, %s, %s::uuid, %s)
                RETURNING id
                """,
                (org_id, title, source_uri, workspace_id, tags),
            ).fetchone()
            document_id = doc_row[0]

            rows = [
                (
                    org_id,
                    document_id,
                    index,
                    content,
                    _to_db_vector(embedding),
                    workspace_id,
                )
                for index, (content, embedding) in enumerate(zip(chunks, embeddings))
            ]
            conn.cursor().executemany(
                """
                INSERT INTO chunks (org_id, document_id, chunk_index, content, embedding, workspace_id)
                VALUES (%s::uuid, %s, %s, %s, %s, %s::uuid)
                """,
                rows,
            )

        return str(document_id)

    def query(
        self,
        org_id: str,
        query_embedding: list[float],
        top_k: int = 5,
        workspace_id: str | None = None,
        source_provider: str | None = None,
        date_range: DateRange | None = None,
        tags: list[str] | None = None,
        viewer: Viewer | None = None,
        document_ids: list[str] | None = None,
    ) -> list[RetrievedChunk]:
        if not query_embedding:
            raise EmbeddingProviderError("query_embedding is empty")

        vector = _to_db_vector(query_embedding)
        after = date_range.after if date_range else None
        before = date_range.before if date_range else None
        viewer_sql, viewer_params = _viewer_clause(viewer)
        with get_connection(self._settings, org_id=org_id) as conn:
            rows = conn.execute(
                f"""
                SELECT c.content,
                       1 - (c.embedding <=> %s) AS score,
                       c.document_id::text,
                       c.chunk_index,
                       c.org_id::text,
                       d.title,
                       d.source_provider,
                       d.source_last_editor,
                       d.source_last_modified,
                       coalesce(d.doc_is_public, TRUE),
                       c.injection_score,
                       d.source_uri
                FROM chunks c
                LEFT JOIN documents d ON d.id = c.document_id
                WHERE c.org_id = %s::uuid
                  AND c.workspace_id IS NOT DISTINCT FROM %s::uuid
                  AND (%s::text IS NULL OR d.source_provider IN (%s::text, 'handbook'))
                  AND (%s::timestamptz IS NULL OR d.source_last_modified >= %s::timestamptz)
                  AND (%s::timestamptz IS NULL OR d.source_last_modified <= %s::timestamptz)
                  AND (%s::text[] IS NULL OR d.tags && %s::text[])
                  AND (%s::uuid[] IS NULL OR c.document_id = ANY(%s::uuid[]))
                  {viewer_sql.lstrip()}
                ORDER BY c.embedding <=> %s
                LIMIT %s
                """,
                (
                    vector,
                    org_id,
                    workspace_id,
                    source_provider,
                    source_provider,
                    after,
                    after,
                    before,
                    before,
                    tags,
                    tags,
                    document_ids,
                    document_ids,
                    *viewer_params,
                    vector,
                    top_k,
                ),
            ).fetchall()

        return [
            RetrievedChunk(
                content=row[0],
                score=float(row[1]),
                document_id=row[2],
                chunk_index=row[3],
                org_id=row[4],
                document_title=(str(row[5]).strip() if row[5] else None),
                source_provider=row[6],
                last_editor=(str(row[7]).strip() if row[7] else None),
                last_modified=row[8],
                doc_is_public=bool(row[9]),
                injection_score=row[10],
                source_uri=row[11],
            )
            for row in rows
        ]

    def list_chunk_texts(self, org_id: str) -> list[str]:
        """All chunk texts for ``org_id`` — corpus vocabulary for query spelling."""
        with get_connection(self._settings, org_id=org_id) as conn:
            rows = conn.execute(
                "SELECT content FROM chunks WHERE org_id = %s::uuid",
                (org_id,),
            ).fetchall()
        return [row[0] for row in rows if row[0]]

    def keyword_search(
        self,
        org_id: str,
        query_text: str,
        query_embedding: list[float],
        top_k: int = 30,
        workspace_id: str | None = None,
        source_provider: str | None = None,
        date_range: DateRange | None = None,
        tags: list[str] | None = None,
        viewer: Viewer | None = None,
    ) -> list[RetrievedChunk]:
        """Full-text keyword search within one org."""
        if not query_embedding:
            raise EmbeddingProviderError("query_embedding is empty")
        if not query_text.strip():
            return []

        vector = _to_db_vector(query_embedding)
        after = date_range.after if date_range else None
        before = date_range.before if date_range else None
        # The access filter is INSIDE the candidate CTE, before BM25 re-ranks: an
        # unreadable document never reaches ranking.
        viewer_sql, viewer_params = _viewer_clause(viewer, alias="fd")
        params: list = [
            source_provider, source_provider, after, after, before, before, tags, tags,
            *viewer_params,
        ]
        with get_connection(self._settings, org_id=org_id) as conn:
            rows = conn.execute(
                f"""
                WITH matched AS (
                    SELECT c.content,
                           c.document_id,
                           c.chunk_index,
                           c.org_id,
                           c.embedding,
                           c.injection_score
                    FROM chunks c
                    LEFT JOIN documents fd ON fd.id = c.document_id
                    WHERE c.org_id = %s::uuid
                      AND c.workspace_id IS NOT DISTINCT FROM %s::uuid
                      AND c.content_tsv @@ {_ANY_WORD}
                      AND (%s::text IS NULL OR fd.source_provider IN (%s::text, 'handbook'))
                      AND (%s::timestamptz IS NULL OR fd.source_last_modified >= %s::timestamptz)
                      AND (%s::timestamptz IS NULL OR fd.source_last_modified <= %s::timestamptz)
                      AND (%s::text[] IS NULL OR fd.tags && %s::text[])
                      {viewer_sql.lstrip()}
                    ORDER BY ts_rank(c.content_tsv, {_ANY_WORD}) DESC
                    LIMIT %s
                )
                SELECT m.content,
                       m.document_id::text,
                       m.chunk_index,
                       m.org_id::text,
                       1 - (m.embedding <=> %s) AS score,
                       d.title,
                       d.source_provider,
                       d.source_last_editor,
                       d.source_last_modified,
                       coalesce(d.doc_is_public, TRUE),
                       m.injection_score,
                       d.source_uri
                FROM matched m
                LEFT JOIN documents d ON d.id = m.document_id
                """,
                (
                    org_id,
                    workspace_id,
                    query_text,
                    *params,
                    query_text,
                    self._settings.keyword_candidate_limit,
                    vector,
                ),
            ).fetchall()

        if not rows:
            return []

        contents = [r[0] for r in rows]
        bm25_hits = bm25_rank(query_text, contents, top_k=min(top_k, len(contents)))
        if not bm25_hits:
            return []

        out: list[RetrievedChunk] = []
        for doc_idx, _bm25_score in bm25_hits:
            row = rows[doc_idx]
            out.append(
                RetrievedChunk(
                    content=row[0],
                    score=float(row[4]),
                    document_id=row[1],
                    chunk_index=row[2],
                    org_id=row[3],
                    document_title=(str(row[5]).strip() if row[5] else None),
                    source_provider=row[6],
                    last_editor=(str(row[7]).strip() if row[7] else None),
                    last_modified=row[8],
                    doc_is_public=bool(row[9]),
                    injection_score=row[10],
                    source_uri=row[11],
                )
            )
        return out

    def chunks_at(
        self,
        org_id: str,
        positions: list[tuple[str, int]],
        *,
        workspace_id: str | None = None,
        viewer: Viewer | None = None,
        unchanged_since: datetime | None = None,
    ) -> list[RetrievedChunk]:
        if not positions:
            return []
        viewer_sql, viewer_params = _viewer_clause(viewer)
        since_sql = "AND c.created_at <= %s" if unchanged_since is not None else ""
        since_params = [unchanged_since] if unchanged_since is not None else []
        with get_connection(self._settings, org_id=org_id) as conn:
            rows = conn.execute(
                f"""
                SELECT c.content, c.document_id::text, c.chunk_index,
                       c.org_id::text, c.injection_score
                FROM chunks c
                JOIN documents d ON d.id = c.document_id
                WHERE c.org_id = %s::uuid
                  AND c.workspace_id IS NOT DISTINCT FROM %s::uuid
                  AND (c.document_id, c.chunk_index) IN (
                      SELECT * FROM unnest(%s::uuid[], %s::int[]))
                  {since_sql}
                  {viewer_sql.lstrip()}
                """,
                (
                    org_id,
                    workspace_id,
                    [doc for doc, _ in positions],
                    [idx for _, idx in positions],
                    *since_params,
                    *viewer_params,
                ),
            ).fetchall()
        return [
            RetrievedChunk(
                content=r[0], score=0.0, document_id=r[1], chunk_index=r[2],
                org_id=r[3], injection_score=r[4],
            )
            for r in rows
        ]

    def recent_chunks(
        self,
        org_id: str,
        provider: str,
        *,
        workspace_id: str | None = None,
        limit: int = 40,
        viewer: Viewer | None = None,
    ) -> list[RetrievedChunk]:
        """Newest chunks first, by the document's own source timestamp.

        Same ``viewer`` filter as ``query``. Orders on ``source_last_modified``,
        not ingest time (a backfill ingests months at once); ``created_at`` breaks
        ties. ``chunk_index`` keeps a thread in reading order.
        """
        viewer_sql, viewer_params = _viewer_clause(viewer)
        with get_connection(self._settings, org_id=org_id) as conn:
            rows = conn.execute(
                f"""
                SELECT c.content, c.document_id::text, c.chunk_index,
                       c.org_id::text, d.title, d.source_external_id,
                       c.injection_score, d.source_provider, d.source_uri
                FROM chunks c
                JOIN documents d ON d.id = c.document_id
                WHERE c.org_id = %s::uuid
                  AND c.workspace_id IS NOT DISTINCT FROM %s::uuid
                  AND d.source_provider = %s
                  {viewer_sql.lstrip()}
                ORDER BY d.source_last_modified DESC NULLS LAST,
                         d.created_at DESC,
                         c.chunk_index ASC
                LIMIT %s
                """,
                (org_id, workspace_id, provider, *viewer_params, limit),
            ).fetchall()
        return [
            RetrievedChunk(
                content=r[0],
                score=0.0,
                document_id=r[1],
                chunk_index=r[2],
                org_id=r[3],
                document_title=(str(r[4]).strip() if r[4] else None),
                source_external_id=(str(r[5]).strip() if r[5] else None),
                injection_score=r[6],
                source_provider=r[7],
                source_uri=r[8],
            )
            for r in rows
        ]

    def restricted_match(
        self,
        org_id: str,
        query_embedding: list[float],
        *,
        workspace_id: str | None = None,
        source_provider: str | None = None,
        viewer: Viewer | None = None,
        min_score: float = 0.0,
        tags: list[str] | None = None,
    ) -> RestrictedMatch | None:
        """Best-scoring chunk in scope that ``viewer`` may NOT read, if any.

        The exact NEGATION of `visibility_predicate`, so "withheld" means only what
        retrieval removed. Returns provider and score only, never content, title
        or id.
        """
        if viewer is None or viewer.is_unrestricted:
            return None
        if not query_embedding:
            return None

        vector = _to_db_vector(query_embedding)
        acl = viewer.acl()
        with get_connection(self._settings, org_id=org_id) as conn:
            row = conn.execute(
                f"""
                SELECT 1 - (c.embedding <=> %s) AS score, d.source_provider
                FROM chunks c
                JOIN documents d ON d.id = c.document_id
                WHERE c.org_id = %s::uuid
                  AND c.workspace_id IS NOT DISTINCT FROM %s::uuid
                  AND (%s::text IS NULL OR d.source_provider IN (%s::text, 'handbook'))
                  AND (%s::text[] IS NULL OR d.tags && %s::text[])
                  AND NOT {visibility_predicate("d")}
                  AND 1 - (c.embedding <=> %s) >= %s
                ORDER BY c.embedding <=> %s
                LIMIT 1
                """,
                (
                    vector,
                    org_id,
                    workspace_id,
                    source_provider,
                    source_provider,
                    tags,
                    tags,
                    acl,
                    vector,
                    min_score,
                    vector,
                ),
            ).fetchone()
        if row is None:
            return None
        return RestrictedMatch(score=float(row[0]), source_provider=row[1])

    def list_source_documents(
        self, org_id: str, provider: str, workspace_id: str | None = None
    ) -> list[StoredSourceDocument]:
        with get_connection(self._settings) as conn:
            rows = conn.execute(
                """
                SELECT id::text, source_provider, source_external_id, title,
                       source_uri, source_last_modified
                FROM documents
                WHERE org_id = %s::uuid
                  AND source_provider = %s
                  AND workspace_id IS NOT DISTINCT FROM %s::uuid
                  AND source_external_id IS NOT NULL
                """,
                (org_id, provider, workspace_id),
            ).fetchall()
        return [
            StoredSourceDocument(
                document_id=r[0],
                provider=r[1],
                external_id=r[2],
                title=r[3],
                source_uri=r[4],
                last_modified=r[5],
            )
            for r in rows
        ]

    def upsert_source_document(
        self,
        org_id: str,
        *,
        provider: str,
        external_id: str,
        title: str,
        chunks: list[str],
        embeddings: list[list[float]],
        source_uri: str | None = None,
        last_modified: datetime | None = None,
        workspace_id: str | None = None,
        tags: list[str] | None = None,
        last_editor: str | None = None,
        is_public: bool = True,
        viewers: list[str] | None = None,
        source_meta: dict | None = None,
        editor_key: str | None = None,
    ) -> str:
        if len(chunks) != len(embeddings):
            raise ProviderError(
                f"chunks ({len(chunks)}) and embeddings ({len(embeddings)}) "
                "must be the same length"
            )
        if not chunks:
            raise ProviderError("Cannot add a document with no chunks")
        if not external_id:
            raise ProviderError("external_id is required for upsert_source_document")

        with get_connection(self._settings, org_id=org_id) as conn:
            if source_uri:
                conn.execute(
                    """
                    DELETE FROM documents
                    WHERE org_id = %s::uuid
                      AND source_provider = %s
                      AND workspace_id IS NOT DISTINCT FROM %s::uuid
                      AND (
                        source_external_id = %s
                        OR (source_uri = %s AND source_external_id IS NULL)
                      )
                    """,
                    (org_id, provider, workspace_id, external_id, source_uri),
                )
            else:
                conn.execute(
                    """
                    DELETE FROM documents
                    WHERE org_id = %s::uuid
                      AND source_provider = %s
                      AND workspace_id IS NOT DISTINCT FROM %s::uuid
                      AND source_external_id = %s
                    """,
                    (org_id, provider, workspace_id, external_id),
                )

            doc_row = conn.execute(
                """
                INSERT INTO documents (
                    org_id, title, source_uri, source_provider, source_external_id,
                    source_last_modified, workspace_id, tags, source_last_editor,
                    doc_is_public, doc_viewers, source_meta, source_editor_key
                )
                VALUES (%s::uuid, %s, %s, %s, %s, %s, %s::uuid, %s, %s, %s, %s, %s::jsonb, %s)
                RETURNING id
                """,
                (
                    org_id,
                    title,
                    source_uri,
                    provider,
                    external_id,
                    last_modified,
                    workspace_id,
                    tags,
                    last_editor,
                    is_public,
                    _normalize_viewers(viewers),
                    _jsonb(source_meta),
                    editor_key,
                ),
            ).fetchone()
            document_id = doc_row[0]

            rows = [
                (
                    org_id,
                    document_id,
                    index,
                    content,
                    _to_db_vector(embedding),
                    workspace_id,
                )
                for index, (content, embedding) in enumerate(zip(chunks, embeddings))
            ]
            conn.cursor().executemany(
                """
                INSERT INTO chunks (org_id, document_id, chunk_index, content, embedding, workspace_id)
                VALUES (%s::uuid, %s, %s, %s, %s, %s::uuid)
                """,
                rows,
            )

        return str(document_id)

    def set_injection_scores(
        self, document_id: str, scores: dict[int, float | None], model: str
    ) -> None:
        rows = [(score, model, document_id, i) for i, score in scores.items() if score is not None]
        if not rows:
            return
        with get_connection(self._settings, all_orgs=True) as conn:
            conn.cursor().executemany(
                """
                UPDATE chunks SET injection_score = %s, injection_model = %s
                WHERE document_id = %s::uuid AND chunk_index = %s
                """,
                rows,
            )

    def list_unscored_chunks(self, model: str, limit: int) -> list[tuple[str, int, str]]:
        # Random, not oldest-first: a chunk that fails every time (a dead
        # window) would otherwise sit at the head and starve the rest.
        # ponytail: full scan + sort of chunks per tick; add a partial index
        # WHERE injection_score IS NULL if the table gets large.
        with get_connection(self._settings, all_orgs=True) as conn:
            rows = conn.execute(
                """
                SELECT document_id, chunk_index, content FROM chunks
                WHERE injection_model IS DISTINCT FROM %s
                ORDER BY random()
                LIMIT %s
                """,
                (model, limit),
            ).fetchall()
        return [(str(d), int(i), c) for d, i, c in rows]

    def acknowledge_source_document(
        self,
        org_id: str,
        *,
        provider: str,
        external_id: str,
        title: str,
        source_uri: str | None = None,
        last_modified: datetime | None = None,
        workspace_id: str | None = None,
        tags: list[str] | None = None,
        last_editor: str | None = None,
        is_public: bool = True,
        viewers: list[str] | None = None,
        source_meta: dict | None = None,
        editor_key: str | None = None,
    ) -> str:
        """Upsert metadata-only row so empty pages are not forever "new"."""
        if not external_id:
            raise ProviderError("external_id is required for acknowledge_source_document")
        with get_connection(self._settings) as conn:
            if source_uri:
                conn.execute(
                    """
                    DELETE FROM documents
                    WHERE org_id = %s::uuid
                      AND source_provider = %s
                      AND workspace_id IS NOT DISTINCT FROM %s::uuid
                      AND (
                        source_external_id = %s
                        OR (source_uri = %s AND source_external_id IS NULL)
                      )
                    """,
                    (org_id, provider, workspace_id, external_id, source_uri),
                )
            else:
                conn.execute(
                    """
                    DELETE FROM documents
                    WHERE org_id = %s::uuid
                      AND source_provider = %s
                      AND workspace_id IS NOT DISTINCT FROM %s::uuid
                      AND source_external_id = %s
                    """,
                    (org_id, provider, workspace_id, external_id),
                )
            row = conn.execute(
                """
                INSERT INTO documents (
                    org_id, title, source_uri, source_provider, source_external_id,
                    source_last_modified, workspace_id, tags, source_last_editor,
                    doc_is_public, doc_viewers, source_meta, source_editor_key
                )
                VALUES (%s::uuid, %s, %s, %s, %s, %s, %s::uuid, %s, %s, %s, %s, %s::jsonb, %s)
                RETURNING id
                """,
                (
                    org_id,
                    title,
                    source_uri,
                    provider,
                    external_id,
                    last_modified,
                    workspace_id,
                    tags,
                    last_editor,
                    is_public,
                    _normalize_viewers(viewers),
                    _jsonb(source_meta),
                    editor_key,
                ),
            ).fetchone()
        return str(row[0])

    def chunk_contexts(
        self, org_id: str, *, provider: str, external_id: str, workspace_id: str | None = None
    ) -> dict[str, str]:
        with get_connection(self._settings, org_id=org_id) as conn:
            rows = conn.execute(
                """
                SELECT c.chunk_hash, c.prefix
                FROM chunk_contexts c
                JOIN documents d ON d.id = c.document_id AND d.org_id = c.org_id
                WHERE c.org_id = %s::uuid
                  AND d.source_provider = %s
                  AND d.workspace_id IS NOT DISTINCT FROM %s::uuid
                  AND d.source_external_id = %s
                """,
                (org_id, provider, workspace_id, external_id),
            ).fetchall()
        return {h: p for h, p in rows}

    def stored_injection_scores(
        self, org_id: str, *, provider: str, external_id: str,
        workspace_id: str | None = None, model: str,
    ) -> dict[str, float]:
        with get_connection(self._settings, org_id=org_id) as conn:
            rows = conn.execute(
                """
                SELECT c.content, c.injection_score
                FROM chunks c
                JOIN documents d ON d.id = c.document_id AND d.org_id = c.org_id
                WHERE c.org_id = %s::uuid
                  AND d.source_provider = %s
                  AND d.workspace_id IS NOT DISTINCT FROM %s::uuid
                  AND d.source_external_id = %s
                  AND c.injection_model = %s
                  AND c.injection_score IS NOT NULL
                """,
                (org_id, provider, workspace_id, external_id, model),
            ).fetchall()
        return {content: float(score) for content, score in rows}

    def save_chunk_contexts(
        self, org_id: str, document_id: str, prefixes: dict[str, str], *, pending: bool = False
    ) -> None:
        with get_connection(self._settings, org_id=org_id) as conn:
            conn.execute(
                "UPDATE documents SET context_pending = %s WHERE org_id = %s::uuid AND id = %s",
                (pending, org_id, document_id),
            )
            conn.execute(
                "DELETE FROM chunk_contexts WHERE org_id = %s::uuid AND document_id = %s",
                (org_id, document_id),
            )
            if prefixes:
                conn.cursor().executemany(
                    "INSERT INTO chunk_contexts (org_id, document_id, chunk_hash, prefix) "
                    "VALUES (%s::uuid, %s, %s, %s) ON CONFLICT DO NOTHING",
                    [(org_id, document_id, h, p) for h, p in prefixes.items()],
                )

    def context_pending_ids(
        self, org_id: str, *, provider: str, workspace_id: str | None = None, limit: int = 100
    ) -> list[str]:
        # ponytail: a pending page the source no longer lets us fetch keeps its
        # slot until sync deletes it; add an attempt count if that ever crowds out the rest.
        with get_connection(self._settings, org_id=org_id) as conn:
            rows = conn.execute(
                """
                SELECT source_external_id FROM documents
                WHERE org_id = %s::uuid AND source_provider = %s
                  AND workspace_id IS NOT DISTINCT FROM %s::uuid
                  AND context_pending AND source_external_id IS NOT NULL
                ORDER BY created_at
                LIMIT %s
                """,
                (org_id, provider, workspace_id, limit),
            ).fetchall()
        return [r[0] for r in rows]

    def replace_source_document_chunks(
        self,
        org_id: str,
        *,
        provider: str,
        external_id: str,
        chunks: list[str],
        embeddings: list[list[float]],
        workspace_id: str | None = None,
    ) -> str | None:
        if len(chunks) != len(embeddings):
            raise ProviderError(
                f"chunks ({len(chunks)}) and embeddings ({len(embeddings)}) "
                "must be the same length"
            )
        if not chunks:
            raise ProviderError("Cannot replace a document's chunks with none")
        with get_connection(self._settings, org_id=org_id) as conn:
            row = conn.execute(
                """
                SELECT id FROM documents
                WHERE org_id = %s::uuid
                  AND source_provider = %s
                  AND workspace_id IS NOT DISTINCT FROM %s::uuid
                  AND source_external_id = %s
                FOR UPDATE
                """,
                (org_id, provider, workspace_id, external_id),
            ).fetchone()
            if row is None:
                return None
            document_id = row[0]
            conn.execute(
                "DELETE FROM chunks WHERE org_id = %s::uuid AND document_id = %s",
                (org_id, document_id),
            )
            conn.cursor().executemany(
                """
                INSERT INTO chunks (org_id, document_id, chunk_index, content, embedding, workspace_id)
                VALUES (%s::uuid, %s, %s, %s, %s, %s::uuid)
                """,
                [
                    (org_id, document_id, index, content, _to_db_vector(embedding), workspace_id)
                    for index, (content, embedding) in enumerate(zip(chunks, embeddings))
                ],
            )
        return str(document_id)

    def set_source_document_access(
        self,
        org_id: str,
        *,
        provider: str,
        entries: list[tuple[str, bool, list[str] | None]],
        workspace_id: str | None = None,
    ) -> int:
        """Replace the stored access set for documents already in the index."""
        if not entries:
            return 0
        rows = [
            (is_public, _normalize_viewers(viewers), org_id, provider, workspace_id, external_id)
            for external_id, is_public, viewers in entries
            if external_id
        ]
        if not rows:
            return 0
        with get_connection(self._settings) as conn:
            cursor = conn.cursor()
            cursor.executemany(
                """
                UPDATE documents
                SET doc_is_public = %s, doc_viewers = %s
                WHERE org_id = %s::uuid
                  AND source_provider = %s
                  AND workspace_id IS NOT DISTINCT FROM %s::uuid
                  AND source_external_id = %s
                """,
                rows,
            )
            return cursor.rowcount if cursor.rowcount and cursor.rowcount > 0 else len(rows)

    def list_source_documents_missing_meta(
        self,
        org_id: str,
        *,
        provider: str,
        workspace_id: str | None = None,
        limit: int = 25,
    ) -> list[str]:
        """External ids of stored documents whose ``source_meta`` was never captured."""
        if limit <= 0:
            return []
        with get_connection(self._settings) as conn:
            rows = conn.execute(
                """
                SELECT source_external_id FROM documents
                WHERE org_id = %s::uuid
                  AND source_provider = %s
                  AND workspace_id IS NOT DISTINCT FROM %s::uuid
                  AND source_external_id IS NOT NULL
                  AND source_meta IS NULL
                ORDER BY source_last_modified DESC NULLS LAST
                LIMIT %s
                """,
                (org_id, provider, workspace_id, limit),
            ).fetchall()
        return [r[0] for r in rows]

    def set_source_document_meta(
        self,
        org_id: str,
        *,
        provider: str,
        entries: list[tuple[str, dict | None, str | None]],
        workspace_id: str | None = None,
    ) -> int:
        """Write ``source_meta``/``source_editor_key`` only, chunks untouched.
        Nothing to capture is stored as ``{}`` so the refresh moves on."""
        rows = [
            (json.dumps(meta or {}), key, org_id, provider, workspace_id, external_id)
            for external_id, meta, key in entries
            if external_id
        ]
        if not rows:
            return 0
        with get_connection(self._settings) as conn:
            cursor = conn.cursor()
            cursor.executemany(
                """
                UPDATE documents
                SET source_meta = %s::jsonb, source_editor_key = %s
                WHERE org_id = %s::uuid
                  AND source_provider = %s
                  AND workspace_id IS NOT DISTINCT FROM %s::uuid
                  AND source_external_id = %s
                """,
                rows,
            )
        return len(rows)

    def delete_source_documents(
        self,
        org_id: str,
        provider: str,
        external_ids: list[str],
        workspace_id: str | None = None,
    ) -> int:
        if not external_ids:
            return 0
        with get_connection(self._settings) as conn:
            rows = conn.execute(
                """
                DELETE FROM documents
                WHERE org_id = %s::uuid
                  AND source_provider = %s
                  AND workspace_id IS NOT DISTINCT FROM %s::uuid
                  AND source_external_id = ANY(%s)
                RETURNING id
                """,
                (org_id, provider, workspace_id, list(external_ids)),
            ).fetchall()
        return len(rows)

    def delete_all_source_documents(
        self,
        org_id: str,
        provider: str,
        workspace_id: str | None = None,
    ) -> int:
        with get_connection(self._settings) as conn:
            rows = conn.execute(
                """
                DELETE FROM documents
                WHERE org_id = %s::uuid
                  AND source_provider = %s
                  AND workspace_id IS NOT DISTINCT FROM %s::uuid
                RETURNING id
                """,
                (org_id, provider, workspace_id),
            ).fetchall()
        return len(rows)

