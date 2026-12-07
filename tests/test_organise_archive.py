"""Archiving in Drive: mark, rename, move beside; never delete; Restore undoes it.

Against a fake Drive (no network): the calls `archive.py` makes, answered from
one in-memory file.
"""

from __future__ import annotations

import json
import re

import httpx
import pytest

from app.organise import archive


class FakeDrive:
    def __init__(self, *, can_edit=True, mime="application/vnd.google-apps.document"):
        self.file = {"id": "F1", "name": "Copy of Leave Policy", "description": None,
                     "mimeType": mime, "parents": ["P"], "capabilities": {"canEdit": can_edit}}
        self.text = "Employees get 18 days.\n"
        self.folders: dict[str, str] = {}
        self.calls: list[str] = []

    def __call__(self, method, url, params=None, json=None, **_):
        params = params or {}
        self.calls.append(f"{method} {url.split('googleapis.com')[1]}")
        if "docs.googleapis.com" in url:
            assert "supportsAllDrives" not in params  # Docs refuses unknown parameters
            if method == "GET":
                return self._ok({"body": {"content": [{"paragraph": {"elements": [
                    {"textRun": {"content": self.text}}]}}]}})
            for req in json["requests"]:
                if "insertText" in req:
                    self.text = req["insertText"]["text"] + self.text
                else:
                    r = req["deleteContentRange"]["range"]
                    self.text = self.text[r["endIndex"] - 1:]
            return self._ok({})
        if url.endswith("/files") and method == "GET":
            name = re.search(r"name = '([^']+)'", params["q"]).group(1)
            hit = self.folders.get(name)
            return self._ok({"files": [{"id": hit}] if hit else []})
        if url.endswith("/files") and method == "POST":
            self.folders[json["name"]] = "A"
            return self._ok({"id": "A"})
        if method == "DELETE" or "trash" in str(json):
            raise AssertionError("archiving never deletes or trashes")
        if method == "GET":
            return self._ok(self.file)
        if json:
            self.file.update(json)
        if "addParents" in params:
            self.file["parents"] = [params["addParents"]]
        return self._ok({"id": "F1"})

    @staticmethod
    def _ok(body):
        return httpx.Response(200, content=json.dumps(body).encode())


@pytest.fixture
def drive(monkeypatch):
    fake = FakeDrive()
    monkeypatch.setattr(archive.httpx, "request", fake)
    return fake


def test_archive_marks_renames_and_moves_beside_then_restore_undoes(drive):
    undo = archive.archive_file("tok", "F1", "Leave Policy", "https://docs.google.com/d/K", "rev@acme.com")

    assert drive.text.startswith("Replaced by “Leave Policy”: https://docs.google.com/d/K\n")
    assert drive.file["name"] == "Old – Copy of Leave Policy"
    assert drive.file["parents"] == ["A"] and drive.folders == {"Archive": "A"}  # beside: same parent P
    assert "stopped" not in undo

    archive.restore_file("tok", undo)
    assert drive.text == "Employees get 18 days.\n"
    assert drive.file["name"] == "Copy of Leave Policy"
    assert drive.file["parents"] == ["P"]


def test_a_file_you_cannot_edit_is_not_touched(monkeypatch):
    fake = FakeDrive(can_edit=False)
    monkeypatch.setattr(archive.httpx, "request", fake)
    with pytest.raises(archive.DriveRefused, match="Its owner can archive it"):
        archive.archive_file("tok", "F1", "Leave Policy", None, "rev@acme.com")
    assert all(c.startswith("GET") for c in fake.calls)


def test_a_pdf_is_renamed_and_moved_without_a_banner(monkeypatch):
    fake = FakeDrive(mime="application/pdf")
    monkeypatch.setattr(archive.httpx, "request", fake)
    undo = archive.archive_file("tok", "F1", "Leave Policy", None, "rev@acme.com")
    assert "banner" not in undo and not any("docs" in c for c in fake.calls)
    assert fake.file["name"].startswith("Old – ") and fake.file["parents"] == ["A"]


def test_restore_leaves_a_name_the_owner_changed_since(drive):
    undo = archive.archive_file("tok", "F1", "Leave Policy", None, "rev@acme.com")
    drive.file["name"] = "Leave Policy 2024 (do not use)"
    archive.restore_file("tok", undo)
    assert drive.file["name"] == "Leave Policy 2024 (do not use)"
    assert drive.file["parents"] == ["P"]
