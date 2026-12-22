"""Report duplicate documents in one company: measurement only, nothing written.

Answers the two questions that decide whether "Organise duplicates" is worth
building: how many look-alike pairs are really copies (by their words, not
their embeddings), and how many of those the same people can open.

Run against STAGING:
    python scripts/find_duplicates.py <org-id>            # every scope
    python scripts/find_duplicates.py <org-id> --verbose  # each pair, with changed sentences
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv


def _short(text: str, width: int = 90) -> str:
    return text if len(text) <= width else text[: width - 1] + "…"


def report(org_id: str, verbose: bool) -> None:
    from app.db.connection import close_pool, get_connection
    from app.organise import detect

    try:
        with get_connection(org_id=org_id) as conn:
            scope_ids = detect.scopes(conn, org_id)
            total: Counter[str] = Counter()
            for ws in scope_ids:
                pairs, read, truncated = detect.find_pairs(conn, org_id, ws)
                counts = Counter(p.verdict for p in pairs)
                copies = [p for p in pairs if p.verdict != "related"]
                same = sum(detect.same_sharing(p.a, p.b) for p in copies)
                series = sum(detect.looks_like_series(p.a, p.b) for p in copies)
                total.update(counts)
                total.update(same_sharing=same, series=series)

                name = "company-wide" if ws is None else f"space {ws}"
                print(f"\n== {name}: {read} documents read{' (STOPPED EARLY at the cap)' if truncated else ''}")
                print(f"   look-alike pairs (embeddings): {len(pairs)}")
                print(f"   duplicate by words: {counts['duplicate']}   contained: {counts['contained']}"
                      f"   only related: {counts['related']}")
                print(f"   of duplicate+contained: same sharing {same}, title looks like a series {series}")
                if verbose:
                    for p in pairs:
                        flags = ["same sharing" if detect.same_sharing(p.a, p.b) else "DIFFERENT sharing"]
                        if detect.looks_like_series(p.a, p.b):
                            flags.append("series?")
                        print(f"\n   [{p.verdict}] cosine {p.cosine:.3f}  words {p.a_in_b:.0%} / {p.b_in_a:.0%}"
                              f"  ({', '.join(flags)})")
                        print(f"     A: {p.a.title}  ({p.a.provider}, {p.a.last_modified})")
                        print(f"     B: {p.b.title}  ({p.b.provider}, {p.b.last_modified})")
                        for x, y in p.changed:
                            print(f"     ~ A: {_short(x)}\n       B: {_short(y)}")

            print(f"\n== total: duplicate {total['duplicate']}, contained {total['contained']}, "
                  f"related {total['related']}; same sharing {total['same_sharing']}, "
                  f"series-looking {total['series']}")
    finally:
        close_pool()


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("org_id")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    report(args.org_id, args.verbose)


if __name__ == "__main__":
    main()
