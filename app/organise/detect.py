"""Find documents that are copies of each other, within one scope.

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
import re
from dataclasses import dataclass, field

#: Providers whose documents are files a person would merge. Slack threads,
#: Linear issues and GitHub are not.
PROVIDERS: tuple[str, ...] = ("google", "notion")

#: Documents read per scope per run; past it the report says it stopped early.
MAX_DOCS = 5000
#: Nearest documents looked at per document.
NEIGHBOURS = 10
#: Cosine between document vectors (mean of chunk vectors) to be a candidate.
#: Deliberately loose: the words decide, this only limits what is compared.
CANDIDATE_COSINE = 0.85
#: Share of one document's sentences found in the other.
SAME_TEXT = 0.9
#: Similarity for two differing sentences to be shown as one changed sentence.
CHANGED_SENTENCE = 0.8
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
        norm = _EDGE_PUNCT.sub("", written.lower())
        if len(norm.split()) >= MIN_WORDS:
            seen.setdefault(norm, written)
    return seen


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

    @property
    def verdict(self) -> str:
        return verdict(self.a_in_b, self.b_in_a)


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
    rows = conn.execute(
        """
        SELECT document_id, content FROM chunks
         WHERE org_id = %s AND document_id = ANY(%s::uuid[])
         ORDER BY document_id, chunk_index
        """,
        (org_id, doc_ids),
    ).fetchall()
    texts: dict[str, list[str]] = {}
    for doc_id, content in rows:
        texts.setdefault(str(doc_id), []).append(raw_chunk_text(content))
    return {d: sentences("\n".join(parts)) for d, parts in texts.items()}


def find_pairs(conn, org_id: str, workspace_id: str | None) -> tuple[list[Pair], int, bool]:
    """Every candidate pair of one scope, measured. Returns ``(pairs, docs_read,
    truncated)``. Personal documents and pairs of different providers are skipped."""
    docs, vectors, truncated = load_docs(conn, org_id, workspace_id)
    by_id = {d.id: d for d in docs}
    kept = [i for i, d in enumerate(docs) if not d.personal]
    raw = candidate_pairs([docs[i].id for i in kept], [vectors[i] for i in kept])
    raw = [(a, b, s) for a, b, s in raw if by_id[a].provider == by_id[b].provider]
    texts = load_sentences(conn, org_id, sorted({x for a, b, _ in raw for x in (a, b)}))
    pairs = []
    for a, b, score in raw:
        sa, sb = texts.get(a, {}), texts.get(b, {})
        pairs.append(Pair(by_id[a], by_id[b], score, containment(sa, sb), containment(sb, sa),
                          changed_sentences(sa, sb)))
    return pairs, len(docs), truncated
