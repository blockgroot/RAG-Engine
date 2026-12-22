# Cleanup same-subject check Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Cleanup conflict line survives only when both lines are about the same subject.

**Architecture:** `detect.find_pairs` filters `number_conflicts` lines: stored chunk cosine decides clear
cases, one batched Jina call decides the rest. The weekly run stores kept lines in
`duplicate_pairs.conflict_lines`; review and owner notices read them, re-checked against current text.

**Tech Stack:** Python, psycopg, pgvector, numpy, `app.embeddings.factory.build_embedding_provider`.

**Spec:** `docs/superpowers/specs/2026-12-15-cleanup-same-subject-check-design.md`

## Global Constraints

- `SAME_SUBJECT_CHUNK = 0.90`, `OTHER_SUBJECT_CHUNK = 0.60`, `SAME_SUBJECT_LINE = 0.88`.
- Embedded text is `"<doc title>: <line>"`; one `embed()` call per scope per run, only if a line is unclear.
- Embedding failure drops the unclear lines (logged), never raises out of `find_pairs`.
- No embedding call on a page view. Tests use a fake embedder; DB tests run on staging.
- Commit only when the user says so.

## Review Focus

- A chunk whose embedding is missing (chunk not found for a line) → treated as unclear, embedded.
- A pair whose only lines are all dropped → `related`, not `conflict` (owner ask not created).
- Stored lines after a document was edited mid-week → a line no longer in the text is not shown.
- Stored lines read for a pair where the viewer's file is `doc_b` → shown from their side (owners flip).
- A scope with no unclear lines → embedder never built.

---

### Task 1: same-subject filter in detect.py

**Files:** Modify `app/organise/detect.py`; Test `tests/test_organise_detect.py`

**Interfaces — Produces:**
- `load_text(conn, org_id, doc_ids) -> tuple[dict[str, dict[str, str]], dict[str, dict[str, int]]]` (sentences, sentence→chunk_index); `load_sentences` returns `load_text(...)[0]`.
- `same_subject(checks: list[tuple[float | None, str, str]], embed) -> list[bool]` — each check is (chunk cosine or None, "title: line a", "title: line b"); `embed` is `Callable[[list[str]], list[list[float]]]`, called at most once, only for unclear checks.
- `find_pairs(conn, org_id, workspace_id, *, embedder=None)`; builds the provider lazily when needed.

- [ ] Tests: `test_template_line_on_different_subjects_is_dropped_free` (cos 0.54 → False, embed not called);
  `test_same_chunk_subject_kept_free` (0.999 → True, not called); `test_unclear_line_is_embedded` (0.65 + fake vectors cos 0.92 → True, one call; 0.83 → False);
  `test_missing_chunk_is_unclear` (None → embedded); `test_embedding_failure_drops_unclear` (raises → False, clear ones kept).
- [ ] Implement; run `pytest tests/test_organise_detect.py -q`.

### Task 2: store and read kept lines

**Files:** Modify `app/db/schema.sql` (after `duplicate_pairs` constraints), `app/organise/weekly.py` `save_scope`,
`app/organise/review.py`, `app/organise/owners.py`; Test `tests/test_organise_review.py`, `tests/test_organise_weekly.py`

**Interfaces — Produces:** `review.conflict_lines(conn, org_id, a, b, texts) -> list[tuple[str, str]]`
(a, b as stored, `doc_a < doc_b`): stored lines whose both sides are still in `texts`; NULL column → `number_conflicts`.

- [ ] DDL `ALTER TABLE duplicate_pairs ADD COLUMN IF NOT EXISTS conflict_lines JSONB;` applied on staging via `apply_schema()`.
- [ ] `save_scope` writes lines oriented to sorted ids (NULL for non-conflicts).
- [ ] Test: a stored template-free line list is what review shows; a stored line no longer in the text is hidden.
- [ ] Run the affected organise tests (review, owners, weekly, detect).
