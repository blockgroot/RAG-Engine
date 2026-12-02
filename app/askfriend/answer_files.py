"""Files in a colleague's Ask a friend reply: shared, reviewed and indexed with
the answer, under the same two yeses.

A file is only NAMED until the colleague presses Share; then it is downloaded
with the asker's Slack sign-in (``files:read``) and read by the in-chat upload
readers (``attachments.extract``), so the approver reviews the text that would
be indexed. Bounded: ``MAX_FILES`` files, the upload byte cap, ``MAX_FILE_CHARS``
each, and a cut is said. A file that cannot be read keeps its reason, shown to
the approver and never indexed.
"""

from __future__ import annotations

import logging

from ..attachments.extract import AttachmentError, extract_text, kind_for
from ..config.settings import AttachmentSettings
from ..core.exceptions import SourceError
from ..sources.slack_utils import download_file

logger = logging.getLogger(__name__)

MAX_FILES = 3
#: Per file: the answer is a few lines, the file is context for it.
MAX_FILE_CHARS = 100_000


def refs_from(messages: list[dict]) -> list[dict]:
    """The files attached to the colleague's messages: what is named before they decide."""
    refs = []
    for message in messages:
        for f in message.get("files") or []:
            url = str(f.get("url_private_download") or f.get("url_private") or "")
            if f.get("id") and url.startswith("https://files.slack.com/"):
                refs.append({"id": f["id"], "name": str(f.get("name") or f.get("title") or "file"),
                             "url": url, "size": int(f.get("size") or 0)})
    return refs[:MAX_FILES]


def read(token: str, refs: list[dict]) -> list[dict]:
    """Each file with its ``text`` (and ``truncated``), or an ``error`` in words.
    Never raises: one unreadable file never blocks the answer."""
    settings = AttachmentSettings.from_env()
    out = []
    for ref in refs[:MAX_FILES]:
        item = {"id": ref["id"], "name": ref["name"]}
        try:
            if kind_for(ref["name"]) is None:
                raise AttachmentError("Handbook can't read this kind of file")
            if ref.get("size", 0) > settings.max_bytes:
                raise AttachmentError("The file is too large to read")
            data = download_file(token, ref["url"], max_bytes=settings.max_bytes)
            text, truncated = extract_text(ref["name"], data, max_chars=MAX_FILE_CHARS,
                                           max_pdf_pages=settings.max_pdf_pages,
                                           max_csv_rows=settings.max_csv_rows)
            item.update(text=text, truncated=truncated)
        except AttachmentError as exc:
            item["error"] = str(exc)
        except SourceError as exc:
            logger.warning("askfriend: could not download a reply's file: %s", exc)
            item["error"] = ("Handbook couldn't download it from Slack. The asker may need to "
                             "connect Slack again.")
        out.append(item)
    return out


def indexed_text(files: list[dict] | None) -> str:
    """What the files add to the indexed answer: each readable one, named."""
    parts = []
    for f in files or []:
        if f.get("text"):
            cut = " (only the first part was read)" if f.get("truncated") else ""
            parts.append(f"Attached file: {f['name']}{cut}\n\n{f['text']}")
    return "\n\n".join(parts)


def for_review(files: list[dict] | None) -> list[dict]:
    """The approver's and colleague's view: names, size read, the text read (bounded at
    read time, ``MAX_FILE_CHARS``), or why not."""
    return [{
        "name": f.get("name"),
        "chars": len(f.get("text") or ""),
        "truncated": bool(f.get("truncated")),
        "preview": f.get("text") or "",
        "error": f.get("error"),
        "read": "text" in f or "error" in f,
    } for f in files or []]
