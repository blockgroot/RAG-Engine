"""The thread walk holds only what it keeps, and stops on an endless cursor,
with the same output as reading the whole thread first."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.sources import slack


def _old(pages, keep):
    messages = [m for page in pages for m in page]
    truncated = len(messages) > keep
    if truncated:
        messages = [messages[0], *messages[1:][-(keep - 1):]]
    return messages, truncated


def _adapter(pages, keep):
    adapter = slack.SlackAdapter.__new__(slack.SlackAdapter)
    adapter._settings = SimpleNamespace(max_thread_messages=keep)
    calls = iter(range(len(pages)))

    def get(method, params):
        i = next(calls)
        more = {"next_cursor": f"c{i + 1}"} if i + 1 < len(pages) else {}
        return {"messages": pages[i], "response_metadata": more}

    adapter._get = get
    return adapter


@pytest.mark.parametrize("sizes", [[0], [1], [3], [50], [51], [200, 200, 7], [200, 1]])
@pytest.mark.parametrize("keep", [1, 2, 5, 50])
def test_same_output_as_reading_it_all(sizes, keep):
    n = 0
    pages = []
    for size in sizes:
        pages.append([{"ts": str(n + i)} for i in range(size)])
        n += size
    assert _adapter(pages, keep)._fetch_thread_messages("C", "1") == _old(pages, keep)


def test_an_endless_cursor_stops_and_says_truncated(monkeypatch):
    monkeypatch.setattr(slack, "_MAX_THREAD_PAGES", 3)
    adapter = slack.SlackAdapter.__new__(slack.SlackAdapter)
    adapter._settings = SimpleNamespace(max_thread_messages=50)
    adapter._get = lambda method, params: {"messages": [{"ts": "x"}],
                                           "response_metadata": {"next_cursor": "again"}}
    messages, truncated = adapter._fetch_thread_messages("C", "1")
    assert len(messages) == 3 and truncated
