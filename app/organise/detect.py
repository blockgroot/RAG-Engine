"""Find documents that are copies of each other, disagree, or were replaced, within one scope.

Three findings, one per pair (the strongest wins): ``duplicate``/``contained``
(copies), ``outdated`` (titles equal but for a year or version, "Holiday List
2024" / "Holiday List 2026"; or, with no year, `edited_version`: similar titles,
most of the text shared both ways, edited on different days) and ``conflict`` (two different documents whose
nearly identical sentences state different numbers, "21 days" / "18 days").

A conflict line must also be about the SAME SUBJECT (`same_subject`): two
policies sharing a template sentence ("This policy is effective from <date>")
differ in a number without disagreeing.

Embeddings only pick CANDIDATES: they place related text close together, not
identical text ("18 days" and "21 days" embed alike; two regions' leave
policies too). Whether two documents are copies is decided on their words,
sentence by sentence, after the text ingest ADDED to each chunk is removed
(the model's context line and questions, the keyword line): stored chunks are
not the document.

Scope rules (CLAUDE.md §3): a pair is only ever two documents of the same org
AND the same `workspace_id` (NULL = company-wide), and is grouped only when
exactly the same people can open both. A document only one person can open is
never considered.
"""

from __future__ import annotations

import difflib
import logging
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

#: Providers whose documents are files a person would merge. Slack threads,
#: Linear issues and GitHub are not.
PROVIDERS: tuple[str, ...] = ("google", "notion")

#: Documents read per scope per run; past it the report says it stopped early.
MAX_DOCS = 5000
#: Nearest documents looked at per document.
NEIGHBOURS = 10
#: Cosine between document vectors (mean of chunk vectors) to be a candidate.
#: Deliberately loose: the words decide, this only limits what is compared. Looser
#: than a copy needs, so a policy and the handbook that restates it are compared.
CANDIDATE_COSINE = 0.75
#: Share of one document's sentences found in the other.
SAME_TEXT = 0.9
#: Similarity for two differing sentences to be shown as one changed sentence.
CHANGED_SENTENCE = 0.8
#: Share of EACH document's sentences found in the other for two documents with
#: similar titles to be versions of one ("Leave Policy" / "Leave Policy (new)").
#: Both ways, so a summary (all of it in the policy, little of the policy in it)
#: is never taken for an old version.
SAME_MOSTLY = 0.75
#: Title similarity (difflib ratio) when neither title's words hold the other's.
SIMILAR_TITLE = 0.8
#: Sentences shorter than this (in words) are headings and noise, not content.
MIN_WORDS = 3
#: Bound on the sentence-by-sentence diff (it is quadratic).
MAX_DIFF_SENTENCES = 300

_BLOCK = 500
_QUESTIONS_MARKER = "Possible questions this answers:"
_KEYWORDS_PREFIX = "Keywords: "
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")
_EDGE_PUNCT = re.compile(r"^[\W_]+|[\W_]+$")
_DIGITS = re.compile(r"\d+")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
#: A title's year or version: "2024", "v2", "v2.1".
_TITLE_VERSION = re.compile(r"\b(?:19|20)\d{2}\b|\bv\d+(?:\.\d+)*\b", re.IGNORECASE)


def raw_chunk_text(stored: str) -> str:
    """The document's own words in a stored chunk.

    Ingest stores ``[context]\\n\\nPossible questions...\\n\\n<chunk>\\n\\nKeywords: ...``
    (`ingestion.contextualize`, `ingestion.keywords`). The questions block is
    marked; the context line before it is dropped with it. A chunk stored
    without questions keeps a context line if it had one: a known ceiling.
    """
    # ponytail: a context line without a questions block is indistinguishable
    # from a first paragraph; store a raw-text fingerprint at ingest if it matters.
    text = stored
    _, sep, tail = text.partition(_QUESTIONS_MARKER)
    if sep:
        _, _, text = tail.partition("\n\n")
    body, sep, last = text.rpartition("\n\n")
    if sep and last.startswith(_KEYWORDS_PREFIX):
        text = body
    return text.strip()


def sentences(text: str) -> dict[str, str]:
    """``{normalised: as written}``, in order, without duplicates (chunks overlap).
    Compared by the keys; a reviewer is shown the document's own wording."""
    seen: dict[str, str] = {}
    for part in _SENTENCE_SPLIT.split(text):
        written = " ".join(part.split())
        norm = _norm(written)
        if len(norm.split()) >= MIN_WORDS:
            seen.setdefault(norm, written)
    return seen


def _norm(written: str) -> str:
    return _EDGE_PUNCT.sub("", written.lower())


def containment(a: dict[str, str], b: dict[str, str]) -> float:
    """Share of ``a``'s sentences that ``b`` also has (0 when ``a`` is empty)."""
    if not a:
        return 0.0
    other = set(b)
    return sum(1 for s in a if s in other) / len(a)


def changed_sentences(a: dict[str, str], b: dict[str, str], limit: int = 3) -> list[tuple[str, str]]:
    """Sentences that differ only slightly: the "18 days" vs "21 days" a
    reviewer must decide, as written. Exact matches and unrelated sentences are left out."""
    in_a, in_b = set(a), set(b)
    only_b = [s for s in b if s not in in_a][:MAX_DIFF_SENTENCES]
    pairs: list[tuple[str, str]] = []
    for s in [s for s in a if s not in in_b][:MAX_DIFF_SENTENCES]:
        best = difflib.get_close_matches(s, only_b, n=1, cutoff=CHANGED_SENTENCE)
        if best:
            pairs.append((a[s], b[best[0]]))
            if len(pairs) >= limit:
                break
    return pairs


#: Similarity of two sentences, numbers masked, to state the same thing.
SAME_CLAIM = 0.9
#: Cosine of the stored chunks holding two flagged lines (Jina v3, measured):
#: at or above, the same subject without a call (a copy 0.999, a restated section
#: 0.96); at or below, different subjects (Referral vs Bonus template 0.54).
SAME_SUBJECT_CHUNK = 0.90
OTHER_SUBJECT_CHUNK = 0.60
#: Between those, "<title>: <line>" is embedded for both sides: a rule buried in a
#: mixed handbook chunk 0.915, a shared "questions go to hr@" template 0.83.
SAME_SUBJECT_LINE = 0.88


def _mask(sentence: str) -> str:
    return _NUMBER.sub("#", sentence)


def number_conflicts(a: dict[str, str], b: dict[str, str], limit: int = 3) -> list[tuple[str, str]]:
    """Sentences that say the same thing with different numbers, as written:
    "Employees get 21 days…" / "All employees get 18 days…". Only numbers:
    wording alone differing is style, not a disagreement."""
    in_a, in_b = set(a), set(b)
    masked_b: dict[str, list[str]] = {}
    for s in b:
        if s not in in_a and _NUMBER.search(s):
            masked_b.setdefault(_mask(s), []).append(s)
    keys = list(masked_b)[:MAX_DIFF_SENTENCES]
    out: list[tuple[str, str]] = []
    for s in [s for s in a if s not in in_b and _NUMBER.search(s)][:MAX_DIFF_SENTENCES]:
        for key in difflib.get_close_matches(_mask(s), keys, n=1, cutoff=SAME_CLAIM):
            other = next((o for o in masked_b[key] if _NUMBER.findall(o) != _NUMBER.findall(s)), None)
            if other:
                out.append((a[s], b[other]))
        if len(out) >= limit:
            break
    return out[:limit]


def _cosine(u, v) -> float:
    dot = sum(x * y for x, y in zip(u, v))
    norm = math.sqrt(sum(x * x for x in u)) * math.sqrt(sum(y * y for y in v))
    return dot / norm if norm else 0.0


def same_subject(checks: list[tuple[float | None, str, str]],
                 embed: Callable[[list[str]], list[list[float]]]) -> list[bool]:
    """For each flagged line pair ``(chunk cosine or None, "title: line", "title: line")``,
    whether both lines are about the same subject. The stored chunks decide the
    clear cases for free; the rest are embedded in ONE call. A failed call keeps
    none of them: a missed conflict is found next week, a false one is shown now."""
    out = [c is not None and c >= SAME_SUBJECT_CHUNK for c, _, _ in checks]
    unclear = [i for i, (c, _, _) in enumerate(checks) if c is None or OTHER_SUBJECT_CHUNK < c < SAME_SUBJECT_CHUNK]
    if not unclear:
        return out
    texts = list(dict.fromkeys(t for i in unclear for t in checks[i][1:]))
    try:
        vectors = dict(zip(texts, embed(texts), strict=True))
    except Exception:  # noqa: BLE001 - any embedder failure: keep none of the unclear lines
        logger.warning("Organise: same-subject embedding failed; %d line(s) not kept", len(unclear), exc_info=True)
        return out
    for i in unclear:
        out[i] = _cosine(vectors[checks[i][1]], vectors[checks[i][2]]) >= SAME_SUBJECT_LINE
    return out


def title_version(title: str) -> tuple[str, tuple[int, ...]] | None:
    """``(title with its year/version masked, the numbers)``, or None when the
    title has none. "Holiday List 2024" -> ("holiday list #", (2024,))."""
    found = _TITLE_VERSION.findall(title)
    if not found:
        return None
    nums = tuple(int(n) for f in found for n in re.findall(r"\d+", f))
    return _TITLE_VERSION.sub("#", title.lower()).strip(), nums


def _title_words(title: str) -> list[str]:
    return re.findall(r"\w+", title.lower())


def similar_titles(a: str, b: str) -> bool:
    """One title's words all in the other ("Leave Policy" / "Copy of Leave Policy",
    "Leave Policy (new)"), or the two nearly the same ("Leave Policy" / "Leave Polcy")."""
    wa, wb = _title_words(a), _title_words(b)
    if not wa or not wb:
        return False
    if set(wa) <= set(wb) or set(wb) <= set(wa):
        return True
    return difflib.SequenceMatcher(None, " ".join(wa), " ".join(wb)).ratio() >= SIMILAR_TITLE


def edited_version(a: "Doc", b: "Doc", a_in_b: float, b_in_a: float) -> bool:
    """An old version with no year in its title: similar titles, most of the text
    shared BOTH ways, and edited on different days (the older edit is the old
    one, `review.findings`). A series ("Status 12 Nov") is records, not versions.
    The reviewer decides ("Still current" when both are live)."""
    return (min(a_in_b, b_in_a) >= SAME_MOSTLY and similar_titles(a.title, b.title)
            and not looks_like_series(a, b)
            and bool(a.last_modified and b.last_modified) and a.last_modified[:10] != b.last_modified[:10])


def verdict(a_in_b: float, b_in_a: float) -> str:
    """``duplicate`` (each holds the other), ``contained`` (one is part of the
    other, e.g. a policy that is also a section of the handbook) or ``related``."""
    if a_in_b >= SAME_TEXT and b_in_a >= SAME_TEXT:
        return "duplicate"
    if a_in_b >= SAME_TEXT or b_in_a >= SAME_TEXT:
        return "contained"
    return "related"


@dataclass(frozen=True)
class Doc:
    id: str
    title: str
    provider: str
    is_public: bool
    viewers: tuple[str, ...]
    last_modified: str | None = None
    uri: str | None = None

    @property
    def personal(self) -> bool:
        """Only one person can open it (or nobody we know of)."""
        return not self.is_public and len(self.viewers) <= 1

    @property
    def audience(self) -> tuple[bool, tuple[str, ...]]:
        """Who can open it, comparable across documents."""
        return (True, ()) if self.is_public else (False, self.viewers)


def same_sharing(a: Doc, b: Doc) -> bool:
    return a.audience == b.audience


def looks_like_series(a: Doc, b: Doc) -> bool:
    """Titles equal but for their numbers ("Status – 12 Nov" / "Status – 19 Nov",
    "Policy 2024" / "Policy 2025"): a series of records OR an old and a new
    version. Words alone cannot tell which; the report counts how often."""
    return a.title != b.title and _DIGITS.sub("#", a.title.lower()) == _DIGITS.sub("#", b.title.lower())


@dataclass
class Pair:
    a: Doc
    b: Doc
    cosine: float
    a_in_b: float = 0.0
    b_in_a: float = 0.0
    changed: list[tuple[str, str]] = field(default_factory=list)
    conflicts: list[tuple[str, str]] = field(default_factory=list)
    #: Set for a pair found by its titles, not its words (``outdated``).
    found_as: str | None = None

    @property
    def verdict(self) -> str:
        """What the weekly run keeps: a copy needs the same tool and the same
        people able to open both (CLAUDE.md §3); anything else is ``related``.

        A ``contained`` document with a differing figure (a summary saying 18
        days where the policy says 21) is a conflict, not a copy: keeping the
        larger one does not replace the smaller (`review.replaced_by`), so it
        would go on answering with the wrong figure. Once it is fixed, the next
        run finds it contained."""
        copies = verdict(self.a_in_b, self.b_in_a)
        same = self.a.provider == self.b.provider and same_sharing(self.a, self.b)
        if same and (copies == "duplicate" or (copies == "contained" and not self.conflicts)):
            return copies
        if self.found_as:
            return self.found_as
        if same and edited_version(self.a, self.b, self.a_in_b, self.b_in_a):
            return "outdated"
        if self.conflicts and not looks_like_series(self.a, self.b):
            return "conflict"
        return "related"


def outdated_pairs(docs: list[Doc]) -> list[tuple[Doc, Doc]]:
    """``(older, newest)`` for titles equal but for a year or version, within ONE
    tool (a Drive file never replaces a Notion page). Only the newest of a series
    replaces; "Status 12 Nov" has no year and is a record."""
    series: dict[tuple[str, str], list[tuple[tuple[int, ...], Doc]]] = {}
    for d in docs:
        tv = title_version(d.title)
        if tv:
            series.setdefault((d.provider, tv[0]), []).append((tv[1], d))
    out = []
    for members in series.values():
        newest_v, newest = max(members, key=lambda m: m[0])
        out += [(d, newest) for v, d in members if v < newest_v]
    return out


def candidate_pairs(ids: list[str], vectors, *, neighbours: int = NEIGHBOURS,
                    min_cosine: float = CANDIDATE_COSINE) -> list[tuple[str, str, float]]:
    """``(id_a, id_b, cosine)`` for each document's nearest others, each pair once.

    ``vectors`` is an ``(n, d)`` array of document vectors in ``ids`` order.
    """
    import numpy as np

    if len(ids) < 2:
        return []
    m = np.asarray(vectors, dtype=np.float32)
    m = m / np.clip(np.linalg.norm(m, axis=1, keepdims=True), 1e-12, None)
    k = min(neighbours, len(ids) - 1)
    out: dict[tuple[str, str], float] = {}
    # Blocks of rows: 500 x 5000 floats is 10 MB, where the whole matrix is 100 MB
    # (this runs inside the API's worker too).
    # ponytail: exact O(n^2) scan, fine to MAX_DOCS; the HNSW index if scopes grow past it.
    for start in range(0, len(ids), _BLOCK):
        sims = m[start:start + _BLOCK] @ m.T
        for r, row in enumerate(sims):
            i = start + r
            row[i] = -1.0
            for j in np.argpartition(-row, k - 1)[:k]:
                score = float(row[j])
                if score >= min_cosine:
                    key = (ids[i], ids[j]) if ids[i] < ids[j] else (ids[j], ids[i])
                    out[key] = score
    return [(a, b, s) for (a, b), s in sorted(out.items(), key=lambda kv: -kv[1])]


# --- database (read-only) ---------------------------------------------------


def scopes(conn, org_id: str) -> list[str | None]:
    """The org's scopes that hold documents: ``None`` (company-wide) and space ids."""
    rows = conn.execute(
        "SELECT DISTINCT workspace_id FROM documents WHERE org_id = %s AND source_provider = ANY(%s)",
        (org_id, list(PROVIDERS)),
    ).fetchall()
    return [None if r[0] is None else str(r[0]) for r in rows]


def load_docs(conn, org_id: str, workspace_id: str | None) -> tuple[list[Doc], list, bool]:
    """Documents of one scope with their mean chunk vector; ``truncated`` when
    the scope holds more than `MAX_DOCS`. ``conn`` must be
    ``get_connection(org_id=org_id)`` (chunks are row-level secured)."""
    rows = conn.execute(
        """
        SELECT d.id, d.title, d.source_provider, d.doc_is_public, d.doc_viewers,
               d.source_last_modified, d.source_uri, avg(c.embedding::vector)
          FROM documents d
          JOIN chunks c ON c.document_id = d.id AND c.org_id = d.org_id
         WHERE d.org_id = %s
           AND d.workspace_id IS NOT DISTINCT FROM %s
           AND d.source_provider = ANY(%s)
         GROUP BY d.id
         ORDER BY d.source_last_modified DESC NULLS LAST, d.id
         LIMIT %s
        """,
        (org_id, workspace_id, list(PROVIDERS), MAX_DOCS + 1),
    ).fetchall()
    truncated = len(rows) > MAX_DOCS
    docs, vectors = [], []
    for r in rows[:MAX_DOCS]:
        docs.append(Doc(
            id=str(r[0]), title=r[1], provider=r[2], is_public=bool(r[3]),
            viewers=tuple(sorted({v.lower() for v in (r[4] or [])})),
            last_modified=r[5].isoformat() if r[5] else None, uri=r[6],
        ))
        vectors.append(r[7].to_numpy() if hasattr(r[7], "to_numpy") else r[7])
    return docs, vectors, truncated


def load_sentences(conn, org_id: str, doc_ids: list[str]) -> dict[str, dict[str, str]]:
    """Each document's own sentences, from its chunks in order."""
    return load_text(conn, org_id, doc_ids)[0]


def load_text(conn, org_id: str, doc_ids: list[str]) -> tuple[dict[str, dict[str, str]], dict[str, dict[str, int]]]:
    """`load_sentences` plus, per document, the chunk each sentence was first found in."""
    rows = conn.execute(
        """
        SELECT document_id, chunk_index, content FROM chunks
         WHERE org_id = %s AND document_id = ANY(%s::uuid[])
         ORDER BY document_id, chunk_index
        """,
        (org_id, doc_ids),
    ).fetchall()
    texts: dict[str, dict[str, str]] = {}
    where: dict[str, dict[str, int]] = {}
    for doc_id, index, content in rows:
        d = str(doc_id)
        for norm, written in sentences(raw_chunk_text(content)).items():
            texts.setdefault(d, {}).setdefault(norm, written)
            where.setdefault(d, {}).setdefault(norm, index)
    return texts, where


def chunk_cosines(conn, org_id: str, lines: list[tuple[str, int, str, int]]) -> list[float | None]:
    """Cosine of the stored chunks ``(doc_a, chunk_a, doc_b, chunk_b)``, worked out in
    SQL (no vectors leave the database); None where a chunk is gone."""
    if not lines:
        return []
    cols = list(zip(*lines))
    rows = conn.execute(
        """
        SELECT w.n, 1 - (ca.embedding <=> cb.embedding)
          FROM unnest(%s::uuid[], %s::int[], %s::uuid[], %s::int[]) WITH ORDINALITY AS w(da, ia, db, ib, n)
          JOIN chunks ca ON ca.org_id = %s AND ca.document_id = w.da AND ca.chunk_index = w.ia
          JOIN chunks cb ON cb.org_id = %s AND cb.document_id = w.db AND cb.chunk_index = w.ib
        """,
        (*map(list, cols), org_id, org_id),
    ).fetchall()
    found = {int(n): float(c) for n, c in rows}
    return [found.get(i + 1) for i in range(len(lines))]


def find_pairs(conn, org_id: str, workspace_id: str | None, *,
               embedder=None) -> tuple[list[Pair], int, bool]:
    """Every candidate pair of one scope, measured, one per two documents.
    Returns ``(pairs, docs_read, truncated)``. Personal documents are skipped.
    ``embedder``: ``embed(texts)``; the configured provider is built only when a
    line needs it (`same_subject`)."""
    docs, vectors, truncated = load_docs(conn, org_id, workspace_id)
    by_id = {d.id: d for d in docs}
    kept = [i for i, d in enumerate(docs) if not d.personal]
    raw = candidate_pairs([docs[i].id for i in kept], [vectors[i] for i in kept])
    texts, where = load_text(conn, org_id, sorted({x for a, b, _ in raw for x in (a, b)}))
    pairs: dict[tuple[str, str], Pair] = {}
    for a, b, score in raw:
        sa, sb = texts.get(a, {}), texts.get(b, {})
        pairs[(a, b)] = Pair(by_id[a], by_id[b], score, containment(sa, sb), containment(sb, sa),
                             changed_sentences(sa, sb), number_conflicts(sa, sb))
    _keep_same_subject(conn, org_id, list(pairs.values()), where, embedder)
    for old, new in outdated_pairs([docs[i] for i in kept]):
        key = (old.id, new.id) if old.id < new.id else (new.id, old.id)
        if key in pairs:
            pairs[key].found_as = "outdated"  # still a copy if the words say so
        else:
            pairs[key] = Pair(by_id[key[0]], by_id[key[1]], 0.0, found_as="outdated")
    return list(pairs.values()), len(docs), truncated


def _keep_same_subject(conn, org_id: str, pairs: list[Pair], where: dict[str, dict[str, int]],
                       embedder) -> None:
    """Drop each pair's conflict lines that are not about the same subject."""
    flagged = [(p, la, lb) for p in pairs for la, lb in p.conflicts]
    if not flagged:
        return
    cosines = chunk_cosines(conn, org_id, [
        (p.a.id, where.get(p.a.id, {}).get(_norm(la), -1), p.b.id, where.get(p.b.id, {}).get(_norm(lb), -1))
        for p, la, lb in flagged])

    def embed(texts: list[str]) -> list[list[float]]:
        if embedder is not None:
            return embedder(texts)
        from app.embeddings.factory import build_embedding_provider
        return build_embedding_provider().embed(texts)

    keep = same_subject([(c, f"{p.a.title}: {la}", f"{p.b.title}: {lb}")
                         for c, (p, la, lb) in zip(cosines, flagged)], embed)
    for p in pairs:
        p.conflicts = []
    for ok, (p, la, lb) in zip(keep, flagged):
        if ok:
            p.conflicts.append((la, lb))
