"""fpp_compare against the fake FPP and a temporary show folder.

The fake player's file list is FPP 10.4's GET /api/files/{dir} shape
(GetFilesHelper, www/api/controllers/files.php): mtime is PHP
date('m/d/y  h:i A') in the player's zone (America/New_York in the fixtures).
"""

import json
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from fpp_mcp.tools import local
from fpp_mcp.tools.registry import _registry, load_all

NY = ZoneInfo("America/New_York")


def stamp(year, month, day, hour, minute) -> float:
    return datetime(year, month, day, hour, minute, tzinfo=NY).timestamp()


@pytest.fixture
def show(tmp_path, monkeypatch):
    monkeypatch.setenv("FPP_SHOW_DIR", str(tmp_path))
    seq = tmp_path / "Sequences"
    seq.mkdir()
    for name, size in (("A.fseq", 100), ("B.fseq", 200), ("C.fseq", 300)):
        f = seq / name
        f.write_bytes(b"x" * size)
        os.utime(f, (stamp(2026, 12, 9, 10, 0),) * 2)
    return seq


def fpp_lists(fake, files):
    fake.set_reply("GET", "/api/files/Sequences", {"status": "ok", "files": [
        {"name": n, "sizeBytes": size, "mtime": when} for n, size, when in files]})


def test_compare_is_a_read_only_local_tool():
    load_all()
    ann = {fn.__name__: o["annotations"] for fn, o in _registry["local"]}
    assert ann["fpp_compare"].read_only_hint is True and ann["fpp_outputs"].read_only_hint is True


async def test_one_touched_file_differs_and_the_rest_are_same_in_one_call(fake_fpp, show):
    fpp_lists(fake_fpp, [("A.fseq", 100, "12/09/26  07:00 PM"), ("B.fseq", 200, "12/09/26  07:00 PM"),
                         ("C.fseq", 300, "12/09/26  07:00 PM")])
    out = json.loads(await local.fpp_compare("Sequences", "Sequences", host=fake_fpp.address))
    assert out["up_to_date"] is True and sorted(out["same"]) == ["A.fseq", "B.fseq", "C.fseq"] and out["differs"] == []
    calls_before = len(fake_fpp.requests)

    os.utime(show / "B.fseq", (stamp(2026, 12, 11, 9, 30),) * 2)  # touched: newer than FPP's copy
    out = json.loads(await local.fpp_compare("Sequences", "Sequences", host=fake_fpp.address))
    assert out["differs"] == [["B.fseq", "newer on disk", 200, 200]]
    assert out["same"] == ["A.fseq", "C.fseq"] and out["same_count"] == 2
    assert out["up_to_date"] is False and out["missing_on_fpp"] == [] and out["only_on_fpp"] == []
    assert len(fake_fpp.requests) - calls_before <= 4  # one comparison needs no second tool call


async def test_size_missing_and_extra_files(fake_fpp, show):
    (show / "D.fseq").write_bytes(b"y" * 10)
    fpp_lists(fake_fpp, [("A.fseq", 100, "12/09/26  07:00 PM"), ("B.fseq", 999, "12/09/26  07:00 PM"),
                         ("C.fseq", 300, "12/09/26  07:00 PM"), ("Old.fseq", 5, "12/01/26  07:00 PM")])
    out = json.loads(await local.fpp_compare("Sequences", "Sequences", host=fake_fpp.address))
    assert out["differs"] == [["B.fseq", "size", 200, 999]]
    assert out["missing_on_fpp"] == ["D.fseq"] and out["only_on_fpp"] == ["Old.fseq"]
    assert out["same"] == ["A.fseq", "C.fseq"]


async def test_same_minute_is_same_and_a_newer_player_copy_is_same(fake_fpp, show):
    # FPP prints minutes only: a file saved at 10:00:40 and uploaded at 10:00:55 is up to date.
    os.utime(show / "A.fseq", (stamp(2026, 12, 9, 19, 0) + 40,) * 2)
    fpp_lists(fake_fpp, [("A.fseq", 100, "12/09/26  07:00 PM"), ("B.fseq", 200, "12/10/26  07:00 PM"),
                         ("C.fseq", 300, "12/10/26  07:00 PM")])
    out = json.loads(await local.fpp_compare("Sequences", "Sequences", host=fake_fpp.address))
    assert out["up_to_date"] is True and out["same_count"] == 3


async def test_pattern_applies_to_both_sides_and_hidden_files_are_skipped(fake_fpp, show):
    (show / ".DS_Store").write_bytes(b"z")
    (show / "notes.txt").write_bytes(b"z")
    fpp_lists(fake_fpp, [("A.fseq", 100, "12/09/26  07:00 PM"), ("other.mp3", 5, "12/09/26  07:00 PM")])
    out = json.loads(await local.fpp_compare("Sequences", "Sequences", pattern="*.FSEQ", host=fake_fpp.address))
    assert out["missing_on_fpp"] == ["B.fseq", "C.fseq"] and out["only_on_fpp"] == []


async def test_compare_with_ui_password(fake_fpp, show, monkeypatch):
    fake_fpp.password = "secret-pw-123"
    monkeypatch.setenv("FPP_PASSWORD", "secret-pw-123")
    monkeypatch.setenv("FPP_HOST", fake_fpp.address)
    fpp_lists(fake_fpp, [("A.fseq", 100, "12/09/26  07:00 PM")])
    out = json.loads(await local.fpp_compare("Sequences", "Sequences", host=fake_fpp.address))
    assert out["missing_on_fpp"] == ["B.fseq", "C.fseq"]


async def test_compare_stays_inside_the_show_folder(fake_fpp, show, tmp_path):
    with pytest.raises(ToolError, match="outside the show folder"):
        await local.fpp_compare("..", "Sequences", host=fake_fpp.address)
    with pytest.raises(ToolError, match="does not exist"):
        await local.fpp_compare("Nope", "Sequences", host=fake_fpp.address)
    with pytest.raises(ToolError, match="plain FPP folder"):
        await local.fpp_compare("Sequences", "../x", host=fake_fpp.address)


async def test_reply_stays_under_2kb_for_many_files(fake_fpp, show):
    for i in range(120):
        (show / f"Song number {i:03d}.fseq").write_bytes(b"x")
    fpp_lists(fake_fpp, [])
    text = await local.fpp_compare("Sequences", "Sequences", host=fake_fpp.address)
    assert len(text.encode()) <= 2000 and json.loads(text)["omitted"] > 0
