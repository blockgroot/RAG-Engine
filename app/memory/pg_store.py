"""Postgres implementation of ``ConversationStore``.

Uses the same pooled ``get_connection`` and org-scoping conventions as the vector
store. Conversations and their turns cascade-delete with their organization.
"""

from __future__ import annotations

import json

from ..config.settings import DatabaseSettings
from ..core.exceptions import ProviderError
from ..db.connection import get_connection
from .base import (
    FOLD_EVERY,
    ConversationContext,
    ConversationStore,
    RetrievedChunkRecord,
    Turn,
)


class PgConversationStore(ConversationStore):
    """Conversation history backed by Postgres, org-scoped."""

    def __init__(self, settings: DatabaseSettings | None = None) -> None:
        self._settings = settings or DatabaseSettings.from_env()

    def create_conversation(
        self,
        org_id: str,
        workspace_id: str | None = None,
        user_id: str | None = None,
    ) -> str:
        with get_connection(self._settings) as conn:
            row = conn.execute(
                "INSERT INTO conversations (org_id, workspace_id, user_id) "
                "VALUES (%s::uuid, %s::uuid, %s::uuid) RETURNING id",
                (org_id, workspace_id, user_id),
            ).fetchone()
        return str(row[0])

    def append_turn(
        self, conversation_id: str, question: str, answer: str, cited: list | None = None,
        chart: dict | None = None,
    ) -> int:
        with get_connection(self._settings) as conn:
            org_row = conn.execute(
                "SELECT org_id FROM conversations WHERE id = %s::uuid",
                (conversation_id,),
            ).fetchone()
            if org_row is None:
                raise ProviderError(f"Unknown conversation_id: {conversation_id}")
            org_id = org_row[0]

            next_index = conn.execute(
                """
                SELECT COALESCE(MAX(turn_index), -1) + 1
                FROM conversation_turns WHERE conversation_id = %s::uuid
                """,
                (conversation_id,),
            ).fetchone()[0]

            conn.execute(
                """
                INSERT INTO conversation_turns
                    (conversation_id, org_id, turn_index, question, answer, cited, chart)
                VALUES (%s::uuid, %s, %s, %s, %s, %s::jsonb, %s::jsonb)
                """,
                (
                    conversation_id,
                    org_id,
                    next_index,
                    question,
                    answer,
                    json.dumps(cited) if cited else None,
                    json.dumps(chart) if chart else None,
                ),
            )
        return int(next_index)

    def get_turns(self, conversation_id: str) -> list[Turn]:
        with get_connection(self._settings) as conn:
            rows = conn.execute(
                """
                SELECT turn_index, question, answer
                FROM conversation_turns
                WHERE conversation_id = %s::uuid
                ORDER BY turn_index
                """,
                (conversation_id,),
            ).fetchall()
        return [Turn(turn_index=r[0], question=r[1], answer=r[2]) for r in rows]

    def get_summary(self, conversation_id: str) -> str | None:
        with get_connection(self._settings) as conn:
            row = conn.execute(
                "SELECT summary FROM conversations WHERE id = %s::uuid",
                (conversation_id,),
            ).fetchone()
        return row[0] if row else None

    def get_context(self, conversation_id: str, recent_turns: int) -> ConversationContext:
        with get_connection(self._settings) as conn:
            summary_row = conn.execute(
                "SELECT summary, folded_through FROM conversations WHERE id = %s::uuid",
                (conversation_id,),
            ).fetchone()
            rows = conn.execute(
                """
                SELECT turn_index, question, answer, cited, created_at
                FROM conversation_turns
                WHERE conversation_id = %s::uuid
                ORDER BY turn_index DESC
                LIMIT %s
                """,
                (conversation_id, recent_turns + FOLD_EVERY - 1),
            ).fetchall()

        summary = summary_row[0] if summary_row else None
        folded = summary_row[1] if summary_row and summary_row[1] is not None else -1
        rows = [r for i, r in enumerate(rows) if i < recent_turns or r[0] > folded]
        from .conversations import cited_for_history

        recent = [
            Turn(turn_index=r[0], question=r[1], answer=r[2],
                 cited=cited_for_history(r[3]), created_at=r[4])
            for r in reversed(rows)
        ]
        return ConversationContext(summary=summary, recent_turns=recent)

    def get_folded_through(self, conversation_id: str) -> int | None:
        with get_connection(self._settings) as conn:
            row = conn.execute(
                "SELECT folded_through FROM conversations WHERE id = %s::uuid",
                (conversation_id,),
            ).fetchone()
        return row[0] if row else None

    def set_summary_folded_through(
        self, conversation_id: str, summary: str, folded_through: int
    ) -> None:
        """One UPDATE: the summary and how far it reaches are one fact.
        `folded_through` only moves forward, or a retried fold duplicates turns.
        """
        with get_connection(self._settings) as conn:
            conn.execute(
                "UPDATE conversations SET summary = %s, "
                "folded_through = GREATEST(coalesce(folded_through, -1), %s) "
                "WHERE id = %s::uuid",
                (summary, folded_through, conversation_id),
            )

    # -- last-turn retrieval, for the cheap retrieval-reuse check ----

    def set_last_retrieval(
        self, conversation_id: str, org_id: str, chunks: list[RetrievedChunkRecord]
    ) -> None:
        # One row per conversation (upsert): only the latest turn's chunks matter.
        # Stored as JSON text — no vector columns; embeddings are recomputed on read.
        payload = json.dumps(
            [
                {
                    "content": c.content,
                    "document_id": c.document_id,
                    "chunk_index": c.chunk_index,
                    "org_id": c.org_id,
                    "document_title": c.document_title,
                }
                for c in chunks
            ]
        )
        with get_connection(self._settings) as conn:
            conn.execute(
                """
                INSERT INTO conversation_last_retrieval (conversation_id, org_id, chunks)
                VALUES (%s::uuid, %s::uuid, %s)
                ON CONFLICT (conversation_id)
                DO UPDATE SET chunks = EXCLUDED.chunks, updated_at = now()
                """,
                (conversation_id, org_id, payload),
            )

    def get_last_retrieval(self, conversation_id: str) -> list[RetrievedChunkRecord]:
        with get_connection(self._settings) as conn:
            row = conn.execute(
                "SELECT chunks, updated_at FROM conversation_last_retrieval "
                "WHERE conversation_id = %s::uuid",
                (conversation_id,),
            ).fetchone()
        if not row or not row[0]:
            return []
        # The column is TEXT holding a JSON array; be tolerant if a driver hands
        # back an already-decoded list.
        raw = row[0]
        items = json.loads(raw) if isinstance(raw, str) else raw
        return [
            RetrievedChunkRecord(
                content=item["content"],
                document_id=item["document_id"],
                chunk_index=item["chunk_index"],
                org_id=item["org_id"],
                document_title=item.get("document_title"),
                stored_at=row[1],
            )
            for item in items
        ]
