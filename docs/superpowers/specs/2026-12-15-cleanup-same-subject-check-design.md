# Cleanup: a conflict line must be about the same subject

## Why

Cleanup flagged Employee Referral Policy vs Performance Bonus Policy as a conflict
because both carry the template sentence "This policy is effective from <date>".
`number_conflicts` matches sentences with numbers masked, so a shared template with
different dates reads as "same claim, different figure". A false conflict tells an
admin two correct documents disagree; enough of them and the tab is ignored.

## Goal / non-goals

- Goal: a pair is a conflict only when a flagged line pair is about the same subject.
- Keep the real cases: a copy with a changed figure, a handbook section restating a
  policy, a rule buried in a long mixed handbook chunk.
- Non-goal: finding more candidate pairs (chunk-level pairing, "Part 2"), deferred.
- Anti-goal: an embedding call on the answer path or on every page view.

## Approaches considered

| | Approach | Trade-off |
|---|---|---|
| **Picked** | Hybrid: stored chunk cosine first, embed "title: line" only for unclear lines | Few Jina calls; thresholds tuned on ~10 pairs |
| | Template filter (sentence seen in ≥3 docs) + background model as judge | Free in dollars; unmeasured; uses reserved model rate |
| | Compare doctables facts | Only figure-heavy pages |

The user picked the hybrid.

## Design

For each line pair `number_conflicts` returns (in `detect.find_pairs`, weekly):

1. Cosine of the stored embeddings of the chunk holding each line (free).
   - `>= 0.90` keep; `<= 0.60` drop; no call.
2. Otherwise embed `"<doc title>: <line>"` for both sides (one batched request per
   scope per run, through `build_embedding_provider`, so `privacy.redact` applies)
   and keep only when cosine `>= 0.88`.
3. An embedding failure drops the line (fail toward "no conflict"; logged).
4. `Pair.conflicts` holds only kept lines, so `Pair.verdict` is unchanged.

Measured (Jina v3): Referral/Bonus chunk 0.54 (dropped free); leave copy 0.999 and
restated leave section 0.96 (kept free); WFH buried in a mixed chunk 0.65 → title+line
0.915 (kept); template "Questions about this policy → hr@" title+line 0.83 (dropped).

**Stored lines.** The kept lines are written to `duplicate_pairs.conflict_lines jsonb`
by the weekly run; `review.py` and `owners.py` read them instead of re-running
`number_conflicts`, so a page view makes no embedding call and shows exactly what the
weekly run judged. A row from before the column (NULL) falls back to today's
recompute until the next run. DDL: `ALTER TABLE duplicate_pairs ADD COLUMN IF NOT
EXISTS conflict_lines jsonb` after its `CREATE TABLE` in `schema.sql`.

Constants live beside `SAME_CLAIM` in `detect.py`: `SAME_SUBJECT_CHUNK = 0.90`,
`OTHER_SUBJECT_CHUNK = 0.60`, `SAME_SUBJECT_LINE = 0.88`.

## Tests (fake embedder, no Jina)

- Referral/Bonus template → not a conflict.
- Leave copy with changed figure → conflict, no embed call.
- Buried WFH line (unclear chunk cosine) → embed called, conflict.
- Embedder raises → no conflict.
- Review/owners read stored lines; NULL falls back.

## Left to the builder

Mapping a sentence to its chunk (extend `load_sentences` to keep the chunk index),
batching shape, log wording.
