"""Local .fseq header reading. Fixtures under tests/fixtures/show/Sequences are
small files written to the layout in FPP's FSEQFile.cpp: Small.fseq is v2 with two
sparse ranges and mf/sp variable headers; Legacy.fseq is v1."""

import json
import shutil
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from fpp_mcp.fseq import FseqError, read_fseq_header
from fpp_mcp.tools import read

SHOW = Path(__file__).parent / "fixtures" / "show"
SAME_FIELDS = {"name", "version", "channels", "max_channel", "frames", "step_ms", "fps", "length", "length_s",
               "sparse_ranges", "compression", "media_file", "media_header"}


@pytest.fixture(autouse=True)
def show(monkeypatch):
    monkeypatch.setenv("FPP_SHOW_DIR", str(SHOW))


async def test_local_v2_gives_the_same_fields_as_a_sequence_on_the_player(fake_fpp):
    local = json.loads(await read.fpp_fseq_info(path="Sequences/Small.fseq"))
    remote = json.loads(await read.fpp_fseq_info("Carol of the Bells.fseq", host=fake_fpp.address))
    assert set(local) == set(remote) == SAME_FIELDS
    assert local == {
        "name": "Small.fseq", "version": "2.0", "channels": 100, "max_channel": 120, "frames": 20, "step_ms": 50,
        "fps": 20.0, "length": "0:01", "length_s": 1.0, "sparse_ranges": [[0, 40], [60, 60]],
        "compression": "none", "media_file": "Small Song.mp3", "media_header": "/Users/kyle/Music/Small Song.mp3",
    }


async def test_local_v1_header_and_windows_media_path():
    out = json.loads(await read.fpp_fseq_info(path="Sequences/Legacy.fseq"))
    assert (out["version"], out["channels"], out["frames"], out["step_ms"]) == ("1.0", 64, 10, 100)
    assert out["media_file"] == "Old Song.mp3" and out["sparse_ranges"] == []


async def test_only_the_header_is_read(tmp_path, monkeypatch):
    # A file cut off right after its header (data offset 0x80) still answers, so the data is never needed.
    src = (SHOW / "Sequences" / "Small.fseq").read_bytes()
    offset = int.from_bytes(src[4:6], "little")
    (tmp_path / "Cut.fseq").write_bytes(src[:offset])
    monkeypatch.setenv("FPP_SHOW_DIR", str(tmp_path))
    out = json.loads(await read.fpp_fseq_info(path="Cut.fseq"))
    assert out["frames"] == 20 and out["media_file"] == "Small Song.mp3"


async def test_absolute_path_and_verbose():
    raw = json.loads(await read.fpp_fseq_info(path=str(SHOW / "Sequences" / "Small.fseq"), verbose=True))
    assert raw["variableHeaders"]["mf"].endswith("Small Song.mp3") and raw["Ranges"][1] == {"Start": 60, "Length": 60}


async def test_binary_media_header_is_unknown_media(tmp_path, monkeypatch):
    data = bytearray((SHOW / "Sequences" / "Small.fseq").read_bytes())
    at = data.index(b"/Users/kyle/Music")
    data[at : at + 4] = b"\xff\xfe\xfd\xfc"
    (tmp_path / "Bin.fseq").write_bytes(bytes(data))
    monkeypatch.setenv("FPP_SHOW_DIR", str(tmp_path))
    out = json.loads(await read.fpp_fseq_info(path="Bin.fseq"))
    assert out["media_file"] is None and "binary" in out["note"]


async def test_errors_are_one_sentence(tmp_path, monkeypatch):
    monkeypatch.setenv("FPP_SHOW_DIR", str(tmp_path))
    (tmp_path / "bad.fseq").write_bytes(b"not an fseq at all, just text" * 3)
    (tmp_path / "short.fseq").write_bytes(b"PSEQ")
    with pytest.raises(ToolError, match="not an .fseq"):
        await read.fpp_fseq_info(path="bad.fseq")
    with pytest.raises(ToolError, match="not an .fseq"):
        await read.fpp_fseq_info(path="short.fseq")
    with pytest.raises(ToolError, match="does not exist"):
        await read.fpp_fseq_info(path="missing.fseq")
    with pytest.raises(ToolError, match="outside the show folder"):
        await read.fpp_fseq_info(path="/etc/hosts")
    with pytest.raises(ToolError, match="either name"):
        await read.fpp_fseq_info()
    with pytest.raises(ToolError, match="either name"):
        await read.fpp_fseq_info("a.fseq", path="b.fseq")


def test_unsupported_version(tmp_path):
    data = bytearray((SHOW / "Sequences" / "Small.fseq").read_bytes())
    data[7] = 9
    (tmp_path / "v9.fseq").write_bytes(bytes(data))
    with pytest.raises(FseqError, match="version 9.0"):
        read_fseq_header(tmp_path / "v9.fseq")
